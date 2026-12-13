"""Create physical scale models from verified plan or building revisions."""

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import machine, revisions
from ..parts.catalog import profile
from ..review import records


def build(
    folder,
    scale=50,
    profile_name=None,
    *,
    revision=None,
    no_roof=False,
    height_mm=None,
    floor_mm=None,
):
    from . import inspection, preview
    from .model import Model

    record = records.read(folder, revision)
    model = Model.from_record(record, scale, no_roof, height_mm, floor_mm)
    selected = profile_name if profile_name is not None else machine.load()["printer"]
    printer = profile(selected)
    checks = model.preflight(printer)
    openings = list(model.openings())
    notes = [
        "Geometry only. Inspect each plate at 100% in mm. Verify nozzle, material, supports and first layer before printing.",
    ]
    if openings:
        notes.append(
            f"The longest opening spans {checks['longest_bridge_mm']:.2f} mm. "
            "Check bridging and support removal."
        )
    if model.roof:
        notes.append(
            "Print the roof separately on the gable end. Check stability and brim clearance. The roof rests on the gables without fasteners."
        )
    if not model.building:
        notes.append(
            f"Plan assumes {model.height:g} mm walls above a {model.floor:g} mm floor at full size."
        )
    report = {
        "kind": "miniature",
        "source": record.identity(),
        "scale": f"1:{scale}",
        "units": "mm",
        "full_size_mm": {"wall_height": model.height, "floor_depth": model.floor},
        "profile": selected,
        "printer": asdict(printer),
        "preflight": checks,
        "openings": openings,
        "notes": notes,
    }
    out = folder / "out"
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / "revision"
        stage.mkdir()
        pieces = list(model.pieces())
        if model.roof:
            report["roof_contact"] = inspection.check_roof(pieces)
        report["pieces"] = {
            piece.name: inspection.export(
                stage, piece, openings if piece.name == "body" else []
            )
            for piece in pieces
        }
        preview.write(stage, model, pieces, report)
        report["sha256"] = revisions.hashes(
            stage, sorted(p.name for p in stage.iterdir())
        )
        (stage / "checks.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf8"
        )
        dest = out / datetime.now(UTC).strftime("miniature-%Y%m%d-%H%M%S-%fZ")
        stage.rename(dest)
    return dest, report


def register(sub):
    parser = sub.add_parser(
        "miniature", help="export a printable plan or building at scale"
    )
    parser.add_argument("name")
    parser.add_argument(
        "--scale",
        default=50,
        metavar="1:N",
        type=lambda v: int(v.removeprefix("1:")),
        help="physical model scale from 1:1 to 1:1000 (default 1:50)",
    )
    parser.add_argument(
        "--profile", help="printer profile (default configured printer)"
    )
    parser.add_argument("--revision", help="source build ID (default latest)")
    parser.add_argument(
        "--no-roof", action="store_true", help="omit the removable building roof"
    )
    parser.add_argument(
        "--height-mm",
        type=float,
        help="plan only, full-size wall height (default 2438.4 mm)",
    )
    parser.add_argument(
        "--floor-mm",
        type=float,
        help="plan only, full-size floor depth (default 100 mm)",
    )
    parser.add_argument("--json", action="store_true")


def run(args):
    dest, report = build(
        records.project(args.name),
        args.scale,
        args.profile,
        revision=args.revision,
        no_roof=args.no_roof,
        height_mm=args.height_mm,
        floor_mm=args.floor_mm,
    )
    if args.json:
        print(json.dumps(dict(report, directory=str(dest)), indent=2))
    else:
        print(
            f"{report['scale']}   /   {report['profile']}   /   {report['source']['revision']}"
        )
        for name, piece in report["pieces"].items():
            size = " × ".join(f"{n:.2f}" for n in piece["size_mm"])
            print(f"{name}.3mf   {size} mm   {piece['orientation']}")
        print(*report["notes"], sep="\n")
        print(dest / "review.svg", dest / "model.html", dest / "checks.json", sep="\n")
    return 0
