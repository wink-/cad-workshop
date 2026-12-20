"""Run bounded, local studies on checked revisions of workshop designs."""

import json
import platform
import shutil
import tomllib
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core
from .. import revisions as revisions
from ..evidence import (
    check_result,
    check_source,
    digest,
    inventory,
    read,
    snapshot_of,
    source_record,
    stamp,
    write,
)
from ..parts.catalog import require
from ..sync import linked

# Explicit registry. No project or TOML value is an executable or import path.
STUDIES = {
    "structural": "plate",
    "optimization": "plate",
    "motion": "garage",
    "airflow": "spacer",
    "thermal": "garage",
    "energy": "garage",
    "solid_thermal": "plate",
    "circuit": "plate",
}


def options(parser, *, example=False):
    parser.add_argument(
        "--study",
        choices=[*STUDIES, *(["all"] if example else [])],
        help="engineering study (simulation examples default to all)"
        if example
        else "default: structural",
    )
    parser.add_argument(
        "--native",
        action="store_true",
        help="require the external solver for this study",
    )
    parser.add_argument("--json", action="store_true", help="print results as JSON")


def register(sub):
    task = sub.add_parser(
        "simulate", help="run or verify an engineering study on a validated design"
    )
    task.add_argument("name")
    options(task)
    mode = task.add_mutually_exclusive_group()
    mode.add_argument(
        "--init", action="store_true", help="create a study in src/ without overwriting"
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="verify the latest study and its source revision",
    )


def module(study):
    require(study in STUDIES, "Unknown simulation study")
    return import_module("." + study, __name__)


def template(study):
    return core.ROOT / "examples/simulation" / (study + ".toml")


def compatible(folder, study):
    design = core.read_toml(folder / "design.toml")
    kind = design.get("kind")
    kinds = module(study).KINDS
    message = f"{study} requires a project of type {', '.join(kinds)}"
    if study == "structural" and kind == "wood":
        message += " (woodworking frame checks run during cad validate)"
    elif study == "airflow" and kind not in kinds:
        message += " (bore flow supports catalog parts with circular through-bores such as spacer or flange)"
    require(kind in kinds, message)
    shape = {"optimization": "plate"}.get(study)
    if shape:
        require(design.get("part") == shape, f"{study} requires a {shape} part")
    return kind


def study_run(folder, study, settings, native, stage, *, sample=False):
    from . import report

    kind = compatible(folder, study)
    raw = settings.read_bytes()
    config = tomllib.loads(raw.decode("utf-8-sig"))
    source, record = source_record(folder, kind)
    check_source(folder, source, record)
    stage.mkdir()
    with snapshot_of(source, record) as snapshot:
        result = module(study).run(config, snapshot, stage, native=native)
        check_result(result)
        shutil.copyfile(snapshot / "design.toml", stage / "design.toml")
    require(any(stage.rglob("*.csv")), "Study produced no data table")
    (stage / "study.toml").write_bytes(raw)
    meta = {
        "schema": 1,
        "study": study,
        "native": native,
        "example": sample,
        "source": record,
        "study_sha256": digest(raw),
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "workshop": core.read_toml(core.ROOT / "pyproject.toml")["project"]["version"],
        "python": platform.python_version(),
    }
    write(stage / "source.json", meta)
    write(stage / "results.json", result)
    report.detail(stage, meta, result)
    write(stage / "checks.json", {"schema": 1, "sha256": inventory(stage)})
    check_source(folder, source, record)
    require(settings.read_bytes() == raw, "Study changed during simulation. Rerun it.")
    return verify(stage, study, record, raw, native)


def verify(stage, study, record, raw, native):
    require(not linked(stage), "Unexpected simulation link")
    require(
        read(stage / "checks.json") == {"schema": 1, "sha256": inventory(stage)},
        "Simulation files changed. Rerun the study.",
    )
    meta = read(stage / "source.json")
    require(
        meta.get("schema") == 1
        and meta.get("study") == study
        and type(meta.get("native")) is bool
        and meta.get("source") == record
        and meta.get("study_sha256") == digest(raw)
        and (stage / "study.toml").read_bytes() == raw
        and digest((stage / "design.toml").read_bytes())
        == record["sha256"]["design.toml"],
        "Study settings or CAD revision changed. Rerun the study.",
    )
    require(not native or meta["native"], "Latest study did not run the native solver")
    result = read(stage / "results.json")
    check_result(result)
    return {
        "study": study,
        "native": meta["native"],
        "project": record["project"],
        "revision": record["revision"],
        "engine": result["engine"],
        "metrics": result["metrics"],
        "warnings": result.get("warnings", []),
        "checks": result["checks"],
    }


def project_run(folder, study, *, init=False, check=False, native=False):
    kind = compatible(folder, study)
    settings = folder / "src" / (study + ".toml")
    require(
        not any(
            linked(path)
            for path in (
                folder,
                folder / "design.toml",
                folder / "out",
                settings.parent,
                settings,
            )
        ),
        "Use local project, source and output paths without links",
    )
    if init:
        require(not native, "Use --native when running or checking a study")
        settings.parent.mkdir(exist_ok=True)
        raw = template(study).read_bytes()
        if study == "motion" and kind == "building":
            raw = _autoset_building_door_id(raw, folder)
        with settings.open("xb") as output:
            output.write(raw)
        return {"ok": True, "file": str(settings)}
    require(
        settings.is_file(),
        f"Run cad simulate {folder.name} --study {study} --init and review the example inputs first.",
    )
    base = folder / "out"
    prefix = "sim-" + study + "-"
    if check:
        path = max(base.glob(prefix + "*Z"), default=None)
        require(path is not None, "No previous study. Run a simulation first.")
        source, record = source_record(folder, kind)
        check_source(folder, source, record)
        info = verify(path, study, record, settings.read_bytes(), native)
    else:
        require(base.is_dir(), f"Run cad build {folder.name} first.")
        with TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp) / "study"
            info = study_run(folder, study, settings, native, stage)
            path = base / (prefix + stamp())
            stage.rename(path)
    return {"ok": True, "file": str(path / "index.html"), **info}


def _autoset_building_door_id(raw: bytes, folder: Path) -> bytes:
    """Point a starter motion.toml at the building's first side-hinged door ID."""
    import re

    door_id = None
    try:
        design = core.read_toml(folder / "design.toml")
        doors = design.get("doors")
        if isinstance(doors, list):
            for entry in doors:
                if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"].strip():
                    door_id = entry["id"].strip()
                    break
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        pass
    if not door_id:
        return raw
    text = raw.decode("utf-8")
    text = re.sub(r'(?m)^door_id\s*=\s*"[^"]*"', f'door_id = "{door_id}"', text, count=1)
    return text.encode("utf-8")


def example(study="all", *, native=False):
    from . import report

    base = core.ROOT / "out"
    base.mkdir(exist_ok=True)
    rows = []
    with TemporaryDirectory(dir=base) as tmp:
        root = Path(tmp)
        stage = root / "run"
        stage.mkdir()
        for key in STUDIES if study == "all" else (study,):
            name = STUDIES[key]
            folder = root / "projects" / name
            if not folder.exists():
                if name == "garage":
                    core.new_project("architecture", name, base=folder.parent)
                    core.workflow("architecture").build(folder)
                else:
                    core.new_project(
                        "part", name, base=folder.parent, part=name, fastener="M4"
                    )
                    core.workflow("part").build(folder, "generic-pla")
            rows.append(
                study_run(folder, key, template(key), native, stage / key, sample=True)
            )
        report.overview(stage, rows)
        dest = base / ("simulation-" + stamp())
        stage.rename(dest)
    return {"ok": True, "file": str(dest / "index.html"), "studies": rows}


def run(args):
    if args.command == "example":
        from .. import capabilities

        study = args.study or "all"
        try:
            data = example(study, native=args.native)
        except (OSError, ValueError):
            if study in STUDIES:
                capabilities.automatic(
                    capabilities.remember_studies, [study], args.native, False
                )
            raise
        capabilities.automatic(
            capabilities.remember_studies,
            [r["study"] for r in data["studies"]],
            args.native,
            True,
        )
    else:
        data = project_run(
            core.project(args.name),
            args.study or "structural",
            init=args.init,
            check=args.check,
            native=args.native,
        )
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        for row in data.get("studies", [data]):
            if "study" in row:
                print(row["study"], "·", row["engine"])
                for warning in row["warnings"]:
                    print("Review:", warning)
        print(data["file"])
    return 0
