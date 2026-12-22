"""Local preview, export and independent validation for declarative custom parts."""

import csv
import json
import os
import subprocess
from pathlib import Path

from .. import apps, core, revisions
from ..parts.catalog import require
from .design import resolve

FILES = (
    "design.toml",
    "model.step",
    "print.3mf",
    "print.stl",
    "review.svg",
    "model.html",
    "features.csv",
    "print.md",
)


def starter(name):
    core.valid_name(name)
    example = core.ROOT / "examples/custom/enclosure.toml"
    return example.read_text(encoding="utf8").replace(
        'name = "enclosure"', f'name = "{name}"', 1
    )


def register(sub):
    parser = sub.add_parser(
        "custom", help="Preview custom geometry and print estimates without saving"
    )
    parser.add_argument("name")
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        dest="overrides",
        metavar="PARAM=VALUE",
        help="Try a different numeric parameter (repeatable)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Show resolved features and estimate inputs as JSON",
    )


def run(args):
    overrides = {}
    for item in args.overrides:
        key, eq, value = item.partition("=")
        require(
            eq and key and key not in overrides, "Specify each --set PARAM=VALUE once"
        )
        overrides[key] = float(value)
    _, data = revisions.source(core.project(args.name))
    info = resolve(data, overrides).info
    if args.json:
        print(json.dumps(info, indent=2))
    else:
        print(f"{info['name']} / {len(info['features'])} features / {info['profile']}")
        print(summary(info))
        print("Preview only. Edit design.toml to keep changes and run cad build.")
    return 0


def summary(info):
    e = info["estimate"]
    size = " × ".join(f"{n:g}" for n in info["envelope_mm"])
    shell = (
        f" (FDM 20%-infill shell est.: {e['shell_infill_20_filament_g']:.2f} g, {e['shell_infill_20_filament_m']:.2f} m)"
        if "shell_infill_20_filament_g" in e
        else ""
    )
    return (
        f"{size} mm. Bulk-fraction estimate: {e['filament_g']:.2f} g, "
        f"{e['time_min']:.1f} min, {e['currency']} {e['total_cost']:.2f}{shell}.\n"
        + info["limits"]
    )


def inputs(folder, paper=None, scale=None):
    raw, data = revisions.source(folder)
    return raw, resolve(data)


def draw(stage, design):
    from build123d import export_step

    from ..buildings.viewer import page
    from ..exchange import write_3mf_and_stl
    from ..review.assembly import Item
    from ..review.model import mesh
    from .sheet import sheet

    body, info = design.body, design.info
    require(
        export_step(body, stage / "model.step", write_pcurves=False),
        "STEP export failed",
    )
    write_3mf_and_stl(design.mesh_body or body, stage / "print.3mf", stage / "print.stl")
    with (stage / "features.csv").open("w", newline="", encoding="utf8") as f:
        keys = [
            "op",
            "shape",
            "at",
            "xy",
            "size",
            "diameter",
            "height",
            "axis",
            "wall",
            "floor",
            "change_mm3",
        ]
        if any("points" in v for v in info["features"].values()):
            keys.insert(keys.index("change_mm3"), "points")
        writer = csv.DictWriter(f, fieldnames=["id", *keys])
        writer.writeheader()
        for key, values in info["features"].items():
            writer.writerow({"id": key, **values})
    (stage / "review.svg").write_text(sheet(design), encoding="utf8")
    name = info["name"]
    model = mesh(Item(name, body, "model"))
    viewer = page(
        json.dumps([[model]], separators=(",", ":")),
        name,
        f"{len(info['features'])} features   /   mm",
        default_units="mm",
    )
    (stage / "model.html").write_text(viewer, encoding="utf8")
    (stage / "print.md").write_text(
        f"# {name} · {info['profile']}\n\n{summary(info)}\n\n"
        "1. Choose the actual printer, material, nozzle and layer settings.\n"
        "2. Import print.3mf as geometry in mm at 100% scale. Check the bed contact and margins.\n"
        "3. Inspect walls, bridges, support access and clearances in the layer preview.\n"
        "4. Check slicer usage and time. Print a test piece and measure the cooled interfaces.\n",
        encoding="utf8",
    )


def report(stage, design):
    from .inspection import inspect

    return design.info | {"checks": inspect(stage, design)}


def build(folder):
    return revisions.publish(
        folder, "custom", inputs, draw, report, FILES, None, None, None
    )


def validate(folder):
    return revisions.validate(folder, "custom", inputs, report, FILES)


def handoff(folder, launch, as_json=False):
    dest, report = validate(folder)
    path = dest / "print.3mf"
    if as_json:
        print(
            json.dumps(
                core.public_cli(
                    {
                        "project": folder.name,
                        "directory": dest,
                        "file": path,
                        "profile": report.get("profile"),
                        "opened": bool(launch),
                    }
                ),
                indent=2,
            )
        )
    else:
        print((dest / "print.md").read_text(encoding="utf8"))
        print(core.public_path(path))
    if launch:
        tool = os.environ.get("CAD_SLICER") or apps.locate("prusaslicer")
        require(
            tool and Path(tool).is_file(),
            "Install PrusaSlicer or set CAD_SLICER to the slicer executable.",
        )
        subprocess.Popen([tool, str(path)])
