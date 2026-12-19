"""Run fixed read-only SolidCraft queries against a copy of a native assembly."""

import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

from ..parts.catalog import require
from ..review.records import regular
from .solidcraft import find_assembly_cli


def fingerprint(cli):
    with regular(cli).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _run(cli, args, cwd, timeout):
    try:
        result = subprocess.run(
            [str(cli), *args], cwd=cwd, timeout=timeout, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if args == ["--version"] else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, check=False,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("SolidCraft timed out. The assembly check is incomplete.") from None
    except OSError:
        raise ValueError("Could not start the SolidCraft assembly CLI.") from None
    require(result.returncode == 0, "SolidCraft failed. Check the native model and CLI version.")
    return result.stdout


def engine(cwd):
    path = find_assembly_cli()
    require(path is not None, "SolidCraft CLI missing. Run cad stack rollout status --probe.")
    cli = path.absolute()
    digest = fingerprint(cli)
    output = _run(cli, ["--version"], cwd, 10)
    version = re.fullmatch(rb"solidcraft-cli v?(\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.+-]+)?)", output.strip())
    require(version, "Expected a SolidCraft CLI version.")
    return cli, {"engine": "solidcraft", "engine_version": version[1].decode(), "engine_sha256": digest}


def create_example(cli, cwd, script):
    """Build only the bundled synthetic mechanism, never a project command file."""
    (cwd / "swing.json").write_bytes(script)
    _run(cli, ["run", "swing.json", "--param-check", "strict", "--validation",
               "each_step", "--save", "assembly.sc", "--quiet"], cwd, 60)
    regular(cwd / "assembly.sc")


def _query(cli, cwd, commands, *, export=False):
    script = cwd / "commands.json"
    output = cwd / "results.json"
    script.write_text(json.dumps({"commands": commands}), encoding="utf8")
    output.unlink(missing_ok=True)
    args = ["run", script.name, "--in", "assembly.sc", "--results", "--param-check",
            "strict", "--json-out", output.name, "--quiet"]
    if export:
        args.extend(["--out", "assembly.step"])
    _run(cli, args, cwd, 660)
    require(output.exists() and regular(output).stat().st_size <= 32 * 1024**2,
            "Missing or oversized SolidCraft response.")
    result = json.loads(output.read_bytes())
    require(isinstance(result, list) and len(result) == len(commands)
            and all(isinstance(r, dict) and "error" not in r for r in result),
            "Incomplete SolidCraft command results.")
    return result


def _command(name, **params):
    return {"command": name, "params": params}


def _positive(v):
    return type(v) in (float, int) and math.isfinite(v) and v > 0


def _complete(result):
    flags = ("budget_exceeded", "unchecked", "pairs_not_checked", "skipped_pairs",
             "pairs_below_threshold", "pairs_excluded", "unbuilt", "intended", "param_warnings")
    require(result["truncated"] is False and result.get("checked_to") is None
            and not any(result.get(k) for k in flags),
            "SolidCraft skipped or truncated interference checks.")


def _validate_static(joints, measure, static):
    require(all(joints[k] == [] for k in ("errors", "conflicts", "floating")),
            "Resolve errors, conflicting joints or floating occurrences before inspection.")
    bodies = measure["bodies"]
    require(isinstance(bodies, list) and bodies and len(bodies) == measure["body_count"]
            and measure["total"]["open_bodies_skipped"] == 0
            and all(b["closed"] is True and _positive(b["volume_mm3"]) for b in bodies),
            "SolidCraft could not measure all solids.")
    validate_static(static, len(bodies))


def validate_static(static, body_count):
    _complete(static)
    require(type(static["checked"]) is int and static["checked"] == body_count
            and static["budget_exceeded"] is False
            and static["unchecked"] == [] and static["pairs_not_checked"] == 0
            and static["skipped_pairs"] == static["pairs_excluded"] == static["pairs_below_threshold"] == 0
            and isinstance(static["interferences"], list)
            and type(static["count"]) is int and static["count"] == len(static["interferences"]),
            "Incomplete SolidCraft static interference check.")


def _motion(cli, cwd, name, steps, samples):
    count = samples if samples is not None else steps + 1
    require(type(count) is int and 2 <= count <= 1000, "Choose --samples between 2 and 1000.")
    command = _command("motion.interference", study=name, samples=count, budget_s=600)
    result, = _query(cli, cwd, [command])
    validate_motion(result, name, steps, count)
    return result


def validate_motion(result, name, steps, count):
    _complete(result)
    conflicts = result["collisions"]
    require(result["study"] == name and result["steps"] == steps and result["samples"] == count
            and type(result["samples"]) is int
            and result["stopped_at"] is None and result["stopped_by_loop"] is None
            and type(result["pairs"]) is int and result["pairs"] > 0
            and isinstance(conflicts, list) and result["clear"] is (not conflicts)
            and all(not c["not_measured"] and _positive(c["volume_mm3"]) and c["steps"]
                    and isinstance(c["a"], str) and isinstance(c["b"], str)
                    for c in conflicts), "Incomplete or inconsistent SolidCraft motion study.")


def check(cli: Path, cwd: Path, study, all_studies, samples):
    commands = [_command(name) for name in (
        "joint.list", "motion.list", "inspect.measure", "inspect.interference"
    )]
    try:
        joints, motion, measure, static = _query(cli, cwd, commands, export=True)
        _validate_static(joints, measure, static)
        studies = {s["name"]: s["steps"] for s in motion["studies"]}
        require(len(studies) == len(motion["studies"]) and all(
            isinstance(k, str) and k.isprintable() and type(v) is int and v > 0
            for k, v in studies.items()), "Invalid or ambiguous saved motion studies.")
        require(study is None or study in studies, "Unknown SolidCraft motion study.")
        require(not all_studies or studies, "The assembly has no saved motion studies.")
        selected = list(studies) if all_studies else ([] if study is None else [study])
        runs = [_motion(cli, cwd, name, studies[name], samples) for name in selected]
        return measure["bodies"], {
            "ok": static["count"] == 0 and all(r["clear"] for r in runs),
            "body_count": measure["body_count"], "joint_count": len(joints["joints"]),
            "joints": joints, "static": static, "studies": studies, "motion": runs,
        }
    except (KeyError, TypeError, IndexError, OverflowError, RecursionError) as exc:
        raise ValueError("Invalid SolidCraft assembly response.") from exc
