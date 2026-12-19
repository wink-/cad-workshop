"""Revision-bound SolidCraft inspection and independent STEP readback."""

import json
import math
import re
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from ..parts.catalog import require
from . import assembly, model, records
from .delta import step_solids


def selected(folder, args):
    moving = args.study is not None or args.all_studies
    require(args.samples is None or (moving and 2 <= args.samples <= 1000),
            "Use --samples 2 to 1000 with --study or --all-studies.")
    if args.engine == "build123d":
        require(not moving, "Motion studies require the SolidCraft assembly engine.")
        return False
    if args.engine == "solidcraft" or moving:
        return True
    src = folder / "src"
    native = src / "assembly.sc"
    if not (native.exists() or native.is_symlink() or native.is_junction()):
        return False
    require(not (src / "assembly.toml").exists(),
            "This project has two assembly sources. Choose --engine solidcraft or --engine build123d.")
    return True


def source(folder):
    path = records.regular(folder / "src", True) / "assembly.sc"
    require(path.exists(), "Save the native SolidCraft model as src/assembly.sc first.")
    records.regular(path)
    require(0 < path.stat().st_size <= 128 * 1024**2, "Empty or oversized native assembly.")
    return path.read_bytes()


def _items(step, bodies):
    """Match by measured geometry, independent of STEP entity order."""
    solids = step_solids(step)
    require(len(solids) == len(bodies), "STEP solid count differs from SolidCraft.")
    remaining = list(bodies)
    ambiguous = set()
    items = []
    for solid in solids:
        box, volume = solid.bounding_box(), solid.volume
        matches = [
            b for b in remaining
            if math.dist(tuple(box.min), b["bbox"]["min"]) <= 1e-4
            and math.dist(tuple(box.max), b["bbox"]["max"]) <= 1e-4
            and math.isclose(volume, b["volume_mm3"], abs_tol=1e-3, rel_tol=1e-8)
        ]
        require(matches, "STEP solid bounds or volume differ from SolidCraft.")
        body = matches[0]
        remaining.remove(body)
        if len(matches) > 1:
            ambiguous.update(id(match) for match in matches)
        name = f"Solid {len(items) + 1}" if id(body) in ambiguous else body["name"]
        items.append(assembly.Item(name, solid, "solidcraft"))
    return items


def inspect(folder, study=None, all_studies=False, samples=None):
    from ..adapters import native_assembly as backend

    rec = records.read(folder)
    raw = source(folder)
    out = records.regular(folder / "out", True)
    with TemporaryDirectory(dir=out) as tmp:
        cwd = Path(tmp)
        stage = cwd / "inspection"
        stage.mkdir()
        cli, engine = backend.engine(cwd)
        (cwd / "assembly.sc").write_bytes(raw)
        bodies, checks = backend.check(cli, cwd, study, all_studies, samples)
        step = records.regular(cwd / "assembly.step").read_bytes()
        try:
            items = _items(step, bodies)
            findings = [records.finding(
                "CLASH", f"{hit['a']} / {hit['b']}", "Static interference",
                "Review the native assembly.", severity="error"
            ) for hit in checks["static"]["interferences"]]
        except (TypeError, KeyError, IndexError) as exc:
            raise ValueError("Invalid SolidCraft geometry response.") from exc
        report = {
            **rec.identity(), **engine, **checks, "findings": findings,
            "assembly_sha256": records.sha(raw), "step_sha256": records.sha(step),
        }
        page = model.inspection_page(rec, items, [model.mesh(i) for i in items], report, True)
        (stage / "model.html").write_text(page, encoding="utf8")
        (stage / "assembly.step").write_bytes(step)
        (stage / "inspection.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf8")
        require(records.read(folder).identity() == rec.identity() and source(folder) == raw
                and backend.fingerprint(cli) == engine["engine_sha256"],
                "Assembly, revision or engine changed during inspection. Run the check again.")
        dest = out / datetime.now(UTC).strftime("solidcraft-inspection-%Y%m%d-%H%M%S-%fZ")
        stage.rename(dest)
    return {**report, "viewer": str(dest / "model.html")}


def latest(rec):
    """Show only bounded local observations for the current model and build."""
    from ..adapters import native_assembly as backend

    try:
        src = rec.folder / "src"
        if not src.exists() or not (records.regular(src, True) / "assembly.sc").exists():
            return None
        out = records.regular(rec.folder / "out", True)
        name = max((p.name for p in out.iterdir() if re.fullmatch(
            r"solidcraft-inspection-[0-9]{8}-[0-9]{6}-[0-9]{6}Z", p.name
        )), default=None)
        if name is None:
            return {"state": "missing"}
        directory = records.regular(out / name, True)
        path = records.regular(directory / "inspection.json")
        require(path.stat().st_size <= 8 * 1024**2, "Oversized inspection.")
        report = json.loads(path.read_bytes())
        if (any(report[k] != v for k, v in rec.identity().items())
                or report["assembly_sha256"] != records.sha(source(rec.folder))):
            return {"state": "stale"}
        version = report["engine_version"]
        require(report["engine"] == "solidcraft" and len(version) <= 64
                and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.+-]+)?", version)
                and re.fullmatch(r"[0-9a-f]{64}", report["engine_sha256"])
                and report["step_sha256"] == backend.fingerprint(directory / "assembly.step"),
                "Invalid engine or STEP record.")
        bodies, joints = report["body_count"], report["joint_count"]
        require(type(bodies) is int and bodies > 0 and type(joints) is int
                and joints == len(report["joints"]["joints"]), "Invalid assembly counts.")
        backend.validate_static(report["static"], bodies)
        require(isinstance(report["motion"], list), "Invalid study list.")
        runs = []
        for run in report["motion"]:
            study, count = run["study"], run["samples"]
            require(isinstance(study, str) and len(study) <= 256 and study.isprintable()
                    and type(count) is int and 2 <= count <= 1000, "Invalid study.")
            backend.validate_motion(run, study, report["studies"][study], count)
            runs.append({"study": study, "samples": count, "collisions": len(run["collisions"])})
        return {"state": "current", "version": version, "solids": bodies, "joints": joints,
                "static": report["static"]["count"], "motion": runs}
    except (ValueError, OSError, TypeError, KeyError, IndexError, RecursionError, OverflowError):
        return {"state": "invalid"}


def describe(report):
    lines = [
        f"SolidCraft {report['engine_version']} · {report['body_count']} solids · "
        f"{report['joint_count']} joints · {report['static']['count']} static interferences",
        "Saved studies " + (", ".join(report["studies"]) or "(none)"),
    ]
    for run in report["motion"]:
        lines.append(f"{run['study']} · {run['samples']} samples · {len(run['collisions'])} collision pairs")
    return "\n".join([*lines, report["viewer"]])


def example(as_json):
    """Require both a clear sweep and an intentional stop collision."""
    from .. import core
    from ..adapters import native_assembly as backend

    script = records.regular(core.ROOT / "examples/assembly/swing.json").read_bytes()
    with TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        cli, engine = backend.engine(cwd)
        backend.create_example(cli, cwd, script)
        bodies, checks = backend.check(cli, cwd, None, True, None)
        items = _items(records.regular(cwd / "assembly.step").read_bytes(), bodies)
        runs = {r["study"]: r for r in checks["motion"]}
        require(set(runs) == {"Swing", "Overtravel"}, "Expected both sample studies.")
        swing, control = runs["Swing"], runs["Overtravel"]
        hits = control["collisions"]
        passed = (
            len(items) == 3 and checks["joint_count"] == 1 and checks["static"]["count"] == 0
            and swing["samples"] == 13 and swing["clear"] and control["samples"] == 25
            and len(hits) == 1 and {hits[0]["a"], hits[0]["b"]} == {"Lever:1", "Base:1"}
            and hits[0]["steps"] == [[15, 21]] and backend.fingerprint(cli) == engine["engine_sha256"]
        )
        result = {**engine, "passed": passed, "script_sha256": records.sha(script),
                  "solids": len(items), "joints": checks["joint_count"], "motion": checks["motion"]}
    if as_json:
        print(json.dumps(result, indent=2))
    elif passed:
        print(f"SolidCraft {engine['engine_version']} · 3 solids · 1 joint · Swing clear · Overtravel hit at steps 15–21")
    else:
        print("Assembly example failed. Inspect the study results with --json.")
    return int(not passed)
