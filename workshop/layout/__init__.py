"""Local, editable furniture and workshop layouts for verified plan revisions."""

import csv
import json
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import revisions

FILES = ("layout.toml", "layout.dxf", "layout.pdf", "review.svg", "items.csv")


def register(sub):
    p = sub.add_parser(
        "layout",
        help="place furniture and check clearances on a built plan or building",
    )
    p.add_argument("name", nargs="?")
    option = p.add_mutually_exclusive_group()
    option.add_argument(
        "--init",
        action="store_true",
        help="create a starter src/layout.toml without overwriting",
    )
    option.add_argument(
        "--catalog",
        action="store_true",
        help="list example footprints and front access in mm",
    )
    p.add_argument("--json", action="store_true")


def schedule(path, items, conflicts):
    with path.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "id",
                "kind",
                "room",
                "x_mm",
                "y_mm",
                "angle_deg",
                "width_mm",
                "depth_mm",
                "front_mm",
                "right_mm",
                "back_mm",
                "left_mm",
                "status",
            ]
        )
        for obj in items:
            room = obj.room
            if room.lstrip().startswith(("=", "+", "-", "@")):
                room = "'" + room
            writer.writerow(
                [
                    obj.id,
                    obj.kind,
                    room,
                    *[
                        round(v, 6)
                        for v in (*obj.at, obj.angle, *obj.size, *obj.clearance)
                    ],
                    "review" if obj.id in conflicts else "clear",
                ]
            )


def build(folder, init=False):
    from ..plans.model import check
    from ..review import records
    from ..review.access import from_source
    from . import drawing, model

    check(
        records.kind_of(folder) in ("plan", "building"),
        "Use a plan or building for cad layout",
    )
    record = records.read(folder)
    plan = from_source(record.data, record.report["paper"], record.report["scale"])
    source = records.regular(folder / "src", True) / "layout.toml"
    if init:
        check(
            not source.exists() and not source.is_symlink(),
            "src/layout.toml already exists. Run cad layout without --init.",
        )
        raw = model.starter(plan)
    else:
        check(
            source.exists(), "Run cad layout NAME --init or add src/layout.toml first"
        )
        raw = records.regular(source).read_bytes()
    data = tomllib.loads(raw.decode("utf-8-sig"))
    items = model.parse(data)
    distance = data.get("approach", 0) * model.UNITS[data["units"]]
    zones = model.approaches(plan, distance)
    issues = model.inspect(plan, items, zones)
    conflicts = {key for issue in issues for key in issue["evidence"]["items"]}
    out = records.regular(folder / "out", True)
    dest = out / datetime.now(UTC).strftime("layout-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / "revision"
        stage.mkdir()
        (stage / "layout.toml").write_bytes(raw)
        schedule(stage / "items.csv", items, conflicts)
        checks = drawing.draw(stage, plan, items, conflicts, zones)
        report = {
            "source": record.identity(),
            "paper": plan.paper,
            "scale": plan.scale,
            "layout_units": data["units"],
            "door_approach_mm": round(distance, 6),
            "items": len(items),
            "rooms": model.areas(plan, items),
            "passed": not issues,
            "findings": issues,
            "checks": checks,
            "scope": "2D concept. Verify measured dimensions, service access, circulation, heights and local requirements.",
            "sha256": revisions.hashes(stage, FILES),
        }
        (stage / "checks.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf8"
        )
        if init:
            with source.open("xb") as stream:
                stream.write(raw)
        stage.rename(dest)
    return dest, report


def run(args):
    from ..review.records import project
    from .model import CATALOG

    if args.catalog:
        if args.name:
            raise ValueError("Use cad layout --catalog without a project name")
        rows = [
            {"kind": key, "width_mm": w, "depth_mm": d, "front_mm": f}
            for key, (w, d, f) in CATALOG.items()
        ]
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            print("Example sizes in mm. Verify actual equipment and access needs.")
            print(f"{'Kind':18} {'Width':>8} {'Depth':>8} {'Front':>8}")
            for row in rows:
                print("{kind:18} {width_mm:8} {depth_mm:8} {front_mm:8}".format(**row))
        return 0
    if not args.name:
        raise ValueError("Use cad layout NAME [--init] or cad layout --catalog")
    dest, report = build(project(args.name), args.init)
    if args.json:
        print(json.dumps({"directory": str(dest), **report}, indent=2))
    else:
        print(
            f"{report['items']} items, {len(report['findings'])} conflicts. Review layout.pdf at 1:{report['scale']}."
        )
        for issue in report["findings"][:10]:
            print(
                issue["code"],
                issue["location"],
                "at",
                issue["evidence"]["at_mm"],
                "mm.",
                issue["action"],
            )
        if len(report["findings"]) > 10:
            print("See checks.json for the complete list.")
        print("Edit src/layout.toml and rerun cad layout", args.name)
        print(report["scope"])
        print(dest)
    return 0 if report["passed"] else 1
