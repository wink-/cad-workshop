"""Run a real FreeCAD NativeIFC handoff and independently verify the saved IFC."""

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import apps, architecture, core, freecad
from .architecture import ifc


def register(sub):
    check = sub.add_parser(
        "bim-check",
        help="verify a checked architectural project or both examples in FreeCAD",
    )
    check.add_argument("name", nargs="?")
    check.add_argument("--json", action="store_true")
    launch = sub.add_parser("freecad", help="launch the selected FreeCAD desktop")
    launch.add_argument(
        "--path",
        action="store_true",
        help="print the verified executable path without launching",
    )


def roundtrip(executable, project, stage):
    design_file = project / "design.toml"
    spec = core.read_toml(design_file) if design_file.is_file() else {}
    kind = spec.get("kind")
    if kind and kind != "architecture":
        raise ValueError(
            f"bim-check requires an architecture project ({project.name} is {kind}); use cad ifc for {kind} IFC export."
        )
    folder, report = architecture.validate(project)
    local = stage / "revision"
    local.mkdir(parents=True)
    for name in ("checks.json", "elements.csv", "levels.csv", "model.ifc"):
        shutil.copyfile(folder / name, local / name)
    env = freecad.environment()
    env.update(
        CAD_BIM_CHECK=str(stage), FREECAD_USER_HOME=str(stage), PYTHONNOUSERSITE="1"
    )
    try:
        result = subprocess.run(
            [
                *freecad.console(executable),
                str(core.ROOT / "integrations/freecad_check.py"),
            ],
            env=env,
            cwd=stage,
            capture_output=True,
            check=False,
            text=True,
            errors="replace",
            timeout=300,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("FreeCAD NativeIFC check exceeded five minutes") from exc
    receipt = stage / "native.json"
    saved = stage / "saved.ifc"
    if result.returncode or not receipt.is_file() or not saved.is_file():
        log = (result.stdout + result.stderr).strip()[-1300:]
        raise ValueError(f"FreeCAD did not complete the NativeIFC handoff. {log}")
    native = json.loads(receipt.read_bytes())
    _, model, _ = architecture.inputs(project, report["paper"], report["scale"])
    reopened = ifc.verify(saved, model)
    if (
        reopened != report["checks"]["ifc"]
        or native["verified_solids"] != report["elements"]
        or native["storeys"] != report["storeys"]
        or not freecad.accepts(native["freecad"])
    ):
        raise ValueError("FreeCAD round trip differs from the checked revision")
    return {
        **native,
        "reopened_ifc_shapes": reopened["verified_shapes"],
        "materials": reopened["materials"],
        "terrain_triangles": reopened["terrain_triangles"],
    }


def run(args):
    executable = apps.locate("freecad")
    version = freecad.require(executable)
    if args.command == "freecad":
        if args.path:
            print(executable)
        else:
            subprocess.run([executable], env=freecad.environment(), check=True)
        return 0
    checks = {}
    with TemporaryDirectory(prefix="cad-bim-") as td:
        root = Path(td)
        for name in [args.name] if args.name else ("garage", "courtyard"):
            if args.name:
                project = core.project(name)
            else:
                project = core.new_project("architecture", name, base=root / "projects")
                (project / "design.toml").write_bytes(
                    (core.ROOT / "examples/architecture" / f"{name}.toml").read_bytes()
                )
                architecture.build(project)
            checks[name] = roundtrip(executable, project, root / "checks" / name)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "freecad": version,
                    "workflow": "NativeIFC",
                    "projects": checks,
                },
                indent=2,
            )
        )
    else:
        for name, row in checks.items():
            print(
                f"PASS · FreeCAD {version} NativeIFC · {name} · {row['storeys']} storeys · {row['verified_solids']} verified solids · {row['reopened_ifc_shapes']} reopened IFC bodies"
            )
    return 0
