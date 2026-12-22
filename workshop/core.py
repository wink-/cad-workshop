"""Shared installation checks, project creation and reference builds."""

import json
import os
import platform
import subprocess
import re
import shutil
import stat
import sys
import tomllib
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory

from . import freecad
from .apps import APPS, ROOT, locate, selected

SAMPLE = ROOT / "examples/shed"
TEMPLATES = (
    "part",
    "building",
    "plan",
    "custom",
    "cabinet",
    "profile",
    "wood",
    "architecture",
)


def is_linked(path: Path) -> bool:
    """Exclude aliases when collecting project or plugin files for exchange."""
    try:
        entry = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return (
        stat.S_ISLNK(entry.st_mode)
        or path.is_junction()
        or (stat.S_ISREG(entry.st_mode) and entry.st_nlink != 1)
    )


def read_toml(path):
    return tomllib.loads(path.read_text(encoding="utf-8-sig"))


def smoke():
    # Exercise the real exporters and importers instead of trusting package metadata.
    from examples.shed.pilot import build

    from .buildings import workflow as buildings
    from .parts import catalog, workflow
    from .plans import workflow as plans

    with TemporaryDirectory(dir=ROOT / ".cad") as tmp:
        report = build(Path(tmp), **read_toml(SAMPLE / "shed.toml"))
        folder = new_project("part", "test-spacer", base=Path(tmp))
        _, part = workflow.build(folder, catalog.DEFAULT_PROFILE)
        _, building = buildings.build(
            new_project("building", "test-shed", base=Path(tmp))
        )
        _, plan = plans.build(new_project("plan", "test-plan", base=Path(tmp)))
    return {
        "pilot_opening_mm": round(report["step_opening_mm"], 4),
        "pilot_miniature_mm": round(report["miniature_opening_mm"], 4),
        "spacer_bore_mm": part["target_bores_mm"][0],
        "studio_net_ft2": plan["net_ft2"],
        "studio_bar_mm": plan["checks"]["pdf"]["bar_mm"],
        "studio_dimensions": plan["checks"]["dxf"]["dimensions"],
        "shed_solids": building["checks"]["envelope_solids"],
        "shed_members": building["checks"]["framing_solids"],
        "shed_sheets": building["checks"]["sheets"],
        "shed_roof_m2": building["roof_area_m2"],
    }


def lock_check():
    version = (ROOT / "setup/uv.csv").read_text().splitlines()[1].split(",")[1]
    cached = ROOT / ".cad" / ("uv-" + version + (".exe" if os.name == "nt" else ""))
    uv = str(cached) if cached.is_file() else shutil.which("uv")
    if not uv:
        raise ValueError("uv unavailable. Rerun setup.")
    env = dict(
        os.environ, UV_PROJECT_ENVIRONMENT=str(ROOT / ".cad/venv"), UV_OFFLINE="true"
    )
    env.pop("VIRTUAL_ENV", None)
    env.pop("CONDA_PREFIX", None)
    actual = subprocess.check_output([uv, "--version"], text=True).split()
    if actual[1] != version:
        raise ValueError(f"Expected uv {version}. Rerun setup.")
    cmd = [
        uv,
        "sync",
        "--check",
        "--locked",
        "--offline",
        "--no-build",
        "--no-dev",
        "--python",
        (ROOT / ".python-version").read_text().strip(),
    ]
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, env=env)
    if result.returncode:
        raise ValueError(
            "Environment differs from uv.lock or the lock is stale. Rerun setup."
        )
    return "uv " + version + " verified the locked environment offline"


def doctor(profiles, printer=None):
    from .parts import catalog

    required = set(selected(profiles))
    rows = []

    def record(name, ok, detail, mandatory=True):
        status = "ok" if ok else ("fail" if mandatory else "optional")
        rows.append({"check": name, "status": status, "detail": str(detail)})

    target = f"{platform.system()}-{platform.machine()}"
    platforms = (ROOT / "setup/uv.csv").read_text().splitlines()[1:]
    record("system", any(line.startswith(target + ",") for line in platforms), target)
    version = (ROOT / ".python-version").read_text().strip()
    record(
        "python",
        platform.python_version() == version,
        f"{platform.python_version()} (expected {version})",
    )
    record(
        "environment",
        Path(sys.prefix).resolve() == (ROOT / ".cad/venv").resolve(),
        sys.prefix,
    )
    for dependency in read_toml(ROOT / "pyproject.toml")["project"]["dependencies"]:
        package, expected = dependency.split("==")
        try:
            actual = metadata.version(package)
        except metadata.PackageNotFoundError:
            actual = "missing"
        record(package, actual == expected, f"{actual} (expected {expected})")
    for name, probe in (
        ("dependency lock", lock_check),
        (
            "printer profile",
            lambda: catalog.profile(printer or catalog.DEFAULT_PROFILE).printer,
        ),
    ):
        try:
            record(name, True, probe())
        except Exception as exc:
            record(name, False, str(exc))
    measurements = {}
    try:
        measurements = smoke()
        reference = json.loads(
            (ROOT / "setup/reference.json").read_text(encoding="utf8")
        )
        changed = [k for k in reference if measurements.get(k) != reference[k]]
        record(
            "CAD round trip",
            measurements == reference,
            f"Unexpected reference measurements {changed}"
            if changed
            else json.dumps(measurements),
        )
    except Exception as exc:
        record("CAD round trip", False, f"{type(exc).__name__}: {exc}")
    actual = None
    for name in APPS:
        found = locate(name)
        if name == "freecad":
            try:
                actual = freecad.version(found) if found else None
                detail = (
                    f"{actual or 'not detected'} (expected {freecad.FREECAD_VERSION})"
                )
            except ValueError as exc:
                detail = str(exc)
            record(name, freecad.accepts(actual), detail, name in required)
        else:
            record(name, bool(found), found or "not detected", name in required)
    try:
        from .onboarding import agent_wiring

        wiring = agent_wiring()
        connected = sorted(name for name, ok in wiring.items() if ok)
        record(
            "agent plugin wiring",
            bool(connected),
            ", ".join(connected) if connected else "not connected; see docs/plugins.md",
            mandatory=False,
        )
    except Exception as exc:
        record(
            "agent plugin wiring",
            False,
            f"{type(exc).__name__}: {exc}",
            mandatory=False,
        )
    return {
        "ok": not any(row["status"] == "fail" for row in rows),
        "freecad": actual,
        "checks": rows,
        "measurements": measurements,
    }


def example():
    from examples.shed.pilot import build

    spec = read_toml(SAMPLE / "shed.toml")
    output = ROOT / "out"
    output.mkdir(exist_ok=True)
    # Keep past runs and publish both revisions together after all checks pass.
    dest = output / datetime.now(timezone.utc).strftime("shed-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp) / "exchange"
        build(stage / "baseline", **(spec | {"opening": 60}))
        build(stage / "revision", **spec)
        stage.rename(dest)
    return dest


def valid_name(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", name) or re.fullmatch(
        r"con|prn|aux|nul|com[0-9]|lpt[0-9]", name
    ):
        raise ValueError(
            "Use a portable project name of 1-63 lowercase letters, digits, hyphens or underscores."
        )


def data_root():
    """Select private storage lazily, so a broken pointer can still be repaired."""
    from .workspace import home

    return home(ROOT)


def public_path(path):
    """Return a workspace-relative path when the file lives in the active workspace."""
    raw = Path(path)
    try:
        return raw.resolve().relative_to(data_root().resolve()).as_posix()
    except (OSError, ValueError, RuntimeError):
        # Paths outside the workspace stay openable. A bare filename would drop the file.
        return str(raw) if raw.is_absolute() else raw.as_posix()


def public_cli(value):
    """Rewrite local absolute paths in CLI reports before they are printed."""
    path_keys = {"file", "directory", "archive", "path", "output"}
    if isinstance(value, dict):
        return {
            key: public_path(item)
            if key in path_keys and isinstance(item, (str, Path))
            else public_cli(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [public_cli(item) for item in value]
    return value


def project(name):
    valid_name(name)
    folder = data_root() / "projects" / name
    if not (folder / "design.toml").is_file():
        raise ValueError(f"Project {name} not found. Start with cad new.")
    return folder


def new_project(
    kind,
    name,
    base=None,
    *,
    part=None,
    fastener=None,
    units=None,
    from_plan=None,
    family=None,
):
    valid_name(name)
    if base is None:
        base = data_root() / "projects"
    if family is not None and kind != "wood":
        raise ValueError("--family applies to wood projects")
    if kind not in TEMPLATES:
        raise ValueError("Unknown template")
    if from_plan is not None and (
        kind not in ("building", "architecture") or units is not None
    ):
        raise ValueError(
            "--from-plan copies an existing plan into a building with its original units"
        )
    if units is not None and (
        kind not in ("plan", "building", "wood") or units not in ("mm", "in")
    ):
        raise ValueError("--units is for plans, buildings and wood in mm or in")
    if kind == "part":
        from .parts.design import starter

        params = starter(name, part or "spacer", fastener or "M4")
    else:
        if part or fastener:
            raise ValueError("--type and --hardware are for part projects only")
        if kind == "architecture":
            if from_plan is not None:
                from .architecture.from_plan import convert

                valid_name(from_plan)
                params = convert(name, read_toml(base / from_plan / "design.toml"))
            else:
                params = workflow(kind).starter(name)
        elif kind == "wood":
            params = workflow(kind).starter(name, family or "workbench", units or "in")
        elif kind in ("custom", "cabinet", "profile"):
            params = workflow(kind).starter(name)
        elif kind == "plan":
            from .plans.starter import starter

            params = starter(name, units or "in")
        else:
            from .buildings.starter import starter

            source = None
            if from_plan is not None:
                valid_name(from_plan)
                source = read_toml(base / from_plan / "design.toml")
            params = starter(name, units or "in", source)
    base.mkdir(exist_ok=True)
    path = base / name
    path.mkdir()  # Exclusive, including on case-insensitive filesystems.
    shutil.copyfile(ROOT / "templates" / f"{kind}.md", path / "brief.md")
    chosen = family
    if kind == "wood" and not chosen:
        chosen = "workbench"
    notes = [
        "",
        "## Starter assumptions",
        "",
        f"- Template: {kind}" + (f" / {chosen}" if chosen else ""),
        "- Dimensions in design.toml are template defaults until they are measured.",
        "- Replace this checklist with the actual request, stock, and constraints.",
        "",
    ]
    brief = path / "brief.md"
    brief.write_text(
        brief.read_text(encoding="utf8").rstrip() + "\n" + "\n".join(notes),
        encoding="utf8",
    )
    (path / "design.toml").write_text(params, encoding="utf8")
    for folder in ("src", "references"):
        (path / folder).mkdir()
    return path


def workflow(kind):
    """Resolve only trusted built-in generators. Load the relevant CAD kernel on demand."""
    from importlib import import_module

    if not isinstance(kind, str) or kind not in TEMPLATES:
        raise ValueError("Unknown project type")
    packages = {
        "part": "parts.workflow",
        "plan": "plans.workflow",
        "building": "buildings.workflow",
    }
    return import_module("." + packages.get(kind, kind), __package__)
