"""Prepare fabrication deliverables from a validated, unchanged CAD revision."""

import json
import re
import shutil
import tomllib
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, evidence, handoff
from ..parts.catalog import require
from ..sync import linked

# Stable command names, built-in fixtures and report titles.
PROCESSES = {
    "fdm": ("housing", "Print orientation"),
    "multimaterial": ("plate", "Multi-material print"),
    "cnc": ("pattern", "CNC setup"),
    "laser": ("pattern", "Laser cutting"),
    "sheetmetal": ("plate", "Sheet metal"),
    "router": ("plate", "Router template"),
    "drawing": ("plate", "Manufacturing drawing"),
}


def register(sub):
    parser = sub.add_parser(
        "manufacture",
        help="prepare a checked manufacturing job without operating equipment",
    )
    parser.add_argument("name")
    parser.add_argument(
        "--process", choices=PROCESSES, default="fdm", help="default: fdm"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--init",
        action="store_true",
        help="create editable settings under src/manufacturing/",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="verify the newest job against the current project",
    )
    parser.add_argument(
        "--pack",
        action="store_true",
        help="include a portable verified ZIP or require one when checking",
    )
    parser.add_argument(
        "--with",
        dest="extra_projects",
        nargs="+",
        metavar="PROJECT",
        help="additional printable projects to pack onto one FDM platter (requires --process fdm)",
    )
    parser.add_argument(
        "--spacing-mm",
        type=float,
        default=6.0,
        help="minimum XY spacing between parts on an FDM platter (default: 6 mm)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="output directory for a multi-part FDM platter",
    )
    parser.add_argument("--json", action="store_true")
    verify = sub.add_parser(
        "verify-manufacturing",
        help="verify an offline manufacturing ZIP without extracting it",
    )
    verify.add_argument("archive", type=Path)
    verify.add_argument("--sha256", help="expected SHA-256 from the sender")
    verify.add_argument("--json", action="store_true")
    from . import profiles

    profiles.register(sub)


def module(key):
    require(key in PROCESSES, "Unknown manufacturing process")
    return import_module("." + key, __name__)


def template(key):
    return core.ROOT / "examples/manufacturing" / (key + ".toml")


def compatible(folder, key):
    design = core.read_toml(folder / "design.toml")
    kind = design.get("kind")
    kinds = module(key).KINDS
    message = f"{key} requires a project of type {', '.join(kinds)}"
    if key == "router" and kind == "wood":
        message += " (for woodworking 1:1 router templates, run: cad templates <name> --all)"
    require(kind in kinds, message)
    if key == "sheetmetal":
        require(
            design.get("part") == "plate",
            "Sheet metal requires a plate web (start with: cad new sheetmetal <name>)",
        )
    return kind


def validate(folder, key, settings, stage, pack):
    from . import packet

    kind = compatible(folder, key)
    source, record = evidence.source_record(folder, kind)
    result = packet.check(stage, key, record, settings.read_bytes(), pack)
    evidence.check_source(folder, source, record)
    return result


def prepare(folder, key, settings, stage, *, pack=False, sample=False):
    from . import packet, report

    kind = compatible(folder, key)
    raw = settings.read_bytes()
    config = tomllib.loads(raw.decode("utf-8-sig"))
    source, record = evidence.source_record(folder, kind)
    evidence.check_source(folder, source, record)
    stage.mkdir()
    with evidence.snapshot_of(source, record) as snapshot:
        result = module(key).run(config, snapshot, stage)
        evidence.check_result(result, require_engine=False)
        cad = stage / "cad"
        cad.mkdir()
        for name in ("model.step", "print.3mf"):
            shutil.copyfile(snapshot / name, cad / name)
        if key != "laser" and kind in ("part", "profile"):
            from .laser import nominal_dxf

            nominal_dxf(snapshot, cad / "nominal.dxf")
        shutil.copyfile(snapshot / "design.toml", stage / "design.toml")
        shutil.copyfile(snapshot / "checks.json", cad / "checks.json")
    (stage / "settings.toml").write_bytes(raw)
    meta = {
        "schema": 1,
        "process": key,
        "source": record,
        "settings_sha256": evidence.digest(raw),
        "workshop": handoff.version(),
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "packed": pack,
        "sample": sample,
    }
    evidence.write(stage / "source.json", meta)
    evidence.write(stage / "results.json", result)
    report.write(stage, meta, result)
    packet.seal(stage, pack)
    summary = packet.check(stage, key, record, raw, pack)
    evidence.check_source(folder, source, record)
    require(
        settings.read_bytes() == raw,
        "Settings changed during preparation. Rerun the job.",
    )
    return summary


def _autosize_cnc_template(raw: bytes, folder: Path, base: Path) -> bytes:
    """Raise starter flute_mm / stickout_mm when the project is taller than 12 mm."""
    import math
    import re

    height_mm = None
    try:
        design = core.read_toml(folder / "design.toml")
        dims = design.get("dimensions") if isinstance(design.get("dimensions"), dict) else {}
        cand = dims.get("height_mm")
        if not isinstance(cand, (int, float)) or isinstance(cand, bool):
            cand = design.get("thickness_mm")
        if isinstance(cand, (int, float)) and not isinstance(cand, bool) and cand > 0:
            height_mm = float(cand)
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        pass
    if height_mm is None and base.is_dir():
        try:
            rev = sorted(
                (p for p in base.iterdir() if p.is_dir() and (p / "checks.json").is_file()),
                key=lambda p: p.name,
                reverse=True,
            )
            if rev:
                chk = json.loads((rev[0] / "checks.json").read_bytes())
                sz = chk.get("size_mm") or chk.get("envelope_mm")
                if isinstance(sz, list) and len(sz) == 3 and isinstance(sz[2], (int, float)):
                    height_mm = float(sz[2])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if height_mm is None or height_mm + 0.25 <= 12.0:
        return raw
    flute = int(math.ceil(height_mm + 2.0))
    stickout = max(18, flute + 6)
    text = raw.decode("utf-8")
    text = re.sub(r"(?m)^flute_mm\s*=\s*\d+(?:\.\d+)?", f"flute_mm = {flute}", text, count=1)
    text = re.sub(
        r"(?m)^stickout_mm\s*=\s*\d+(?:\.\d+)?", f"stickout_mm = {stickout}", text, count=1
    )
    return text.encode("utf-8")


def project_run(folder, key, *, init=False, check=False, pack=False):
    settings = folder / "src" / "manufacturing" / (key + ".toml")
    base = folder / "out"
    require(
        not any(
            linked(p)
            for p in (
                folder,
                base,
                folder / "design.toml",
                folder / "src",
                settings.parent,
                settings,
            )
        ),
        "Use local project and manufacturing paths without links",
    )
    compatible(folder, key)
    if init:
        require(not pack and not check, "Initialize settings separately")
        settings.parent.mkdir(parents=True, exist_ok=True)
        raw = template(key).read_bytes()
        if key == "cnc":
            raw = _autosize_cnc_template(raw, folder, base)
        with settings.open("xb") as f:
            f.write(raw)
        return {"ok": True, "file": str(settings)}
    require(
        settings.is_file(),
        f"Run cad manufacture {folder.name} --process {key} --init and review the example settings first.",
    )
    prefix = "mfg-" + key + "-"
    if check:
        stamp_re = re.compile(re.escape(prefix) + r"\d{8}-\d{6}-\d{6}Z\Z")
        dest = max(
            (p for p in base.glob(prefix + "*Z") if stamp_re.fullmatch(p.name)),
            default=None,
        )
        require(dest is not None, "Run manufacturing first")
        result = validate(folder, key, settings, dest, pack)
    else:
        require(base.is_dir(), f"Run cad build {folder.name} first")
        with TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp) / "job"
            result = prepare(folder, key, settings, stage, pack=pack)
            dest = base / (prefix + evidence.stamp())
            stage.rename(dest)
    return {
        "ok": True,
        "file": str(dest / "index.html"),
        **result,
        **(
            {"archive": str(dest / "package.zip")} if "archive_sha256" in result else {}
        ),
    }


def example(key="all"):
    from . import report

    base = core.ROOT / "out"
    base.mkdir(exist_ok=True)
    rows = []
    with TemporaryDirectory(dir=base) as tmp:
        root = Path(tmp)
        stage = root / "sample"
        stage.mkdir()
        for process in PROCESSES if key == "all" else (key,):
            name = PROCESSES[process][0]
            folder = root / "projects" / name
            if not folder.exists():
                kind = {"plate": "part", "pattern": "profile", "housing": "custom"}[
                    name
                ]
                if kind == "part":
                    core.new_project(
                        kind, name, base=folder.parent, part="plate", fastener="M4"
                    )
                    core.workflow(kind).build(folder, "generic-pla")
                else:
                    core.new_project(kind, name, base=folder.parent)
                    core.workflow(kind).build(folder)
            rows.append(
                prepare(
                    folder,
                    process,
                    template(process),
                    stage / process,
                    pack=True,
                    sample=True,
                )
            )
        report.overview(stage, rows)
        dest = base / ("manufacturing-" + evidence.stamp())
        stage.rename(dest)
    return {"ok": True, "file": str(dest / "index.html"), "jobs": rows}


def run(args):
    if args.command == "print-profiles":
        from . import profiles

        return profiles.run(args)
    if args.command == "verify-manufacturing":
        from . import packet

        data = packet.verify(args.archive, args.sha256)
    elif args.command == "example":
        data = example(args.process or "all")
    else:
        extras = getattr(args, "extra_projects", None) or []
        if extras:
            require(
                args.process == "fdm" and not args.init and not args.check,
                "--with is supported with --process fdm (cannot be combined with --init or --check)",
            )
            from .fdm import platter

            folders = [core.project(args.name), *(core.project(n) for n in extras)]
            data = platter.pack(
                folders,
                spacing_mm=args.spacing_mm,
                output=args.output,
                archive=args.pack,
            )
        else:
            require(
                args.output is None,
                "--output requires --with for a multi-part FDM platter",
            )
            data = project_run(
                core.project(args.name),
                args.process,
                init=args.init,
                check=args.check,
                pack=args.pack,
            )
    data = core.public_cli(data)
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        for row in data.get("jobs", [data]):
            if "process" in row:
                print(row["project"], row["process"], "verified", row["revision"])
                for warning in row["warnings"]:
                    print("Review:", warning)
            if "archive" in row:
                print(row["archive"])
                print("SHA-256", row["archive_sha256"])
        if "file" in data:
            print(data["file"])
    return 0
