"""Export one checked plan or building revision as IFC4 STEP."""

import csv
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from shapely import Polygon, box, get_parts

from .. import revisions
from ..buildings.model import parse_building
from ..plans.model import ASSUMED_WALL_HEIGHT_MM, check, number, parse
from ..review import records
from .step import BOUND_FIELDS, Model, prism_bounds, real


def register(sub):
    p = sub.add_parser("ifc", help="export a checked plan or building as IFC4")
    p.add_argument("name")
    p.add_argument("--revision", help="build ID from cad revisions, defaults to latest")
    p.add_argument(
        "--height-mm",
        type=float,
        help="plan wall height in mm (default 2438.4). Buildings use design.toml.",
    )
    p.add_argument("--json", action="store_true")


def run(args):
    folder = records.project(args.name)
    if records.kind_of(folder) == "architecture":
        check(args.height_mm is None, "Storey heights come from the design")
        rec = records.read(folder, args.revision)
        result = {
            **rec.identity(),
            "output": str(rec.directory / "model.ifc"),
            **rec.report["checks"]["ifc"],
        }
        print(json.dumps(result, indent=2) if args.json else result["output"])
        return 0
    path, result = export(folder, args.revision, args.height_mm)
    if args.json:
        print(json.dumps(dict(result, output=str(path)), indent=2))
    else:
        print(f"IFC4 from {result['revision']} in {path}")
        print(f"Wall height {result['wall_height_mm']} mm ({result['height_source']})")
        print(result["scope"])
    return 0


def footprints(plan, building):
    if building:
        return {r.wall.id: r.footprint for r in building.runs}
    # Each square-cap joint belongs to the first wall in input order.
    occupied = Polygon()
    runs = {}
    for wall in plan.walls.values():
        face = wall.footprint
        runs[wall.id] = face.difference(occupied)
        occupied = occupied.union(face)
    return runs


def opening(model, host, o):
    # Local X follows the directed wall. The fill is relative to the opening.
    t = o.wall.thickness / 2
    axes = model.axes(
        (*o.endpoints[0], o.sill), model.up, model.direction(*o.wall.along, 0)
    )
    cut = model.sweep(box(0, -t, o.width, t), o.height)
    dims = {
        "host": o.wall.id,
        "opening": o.id,
        "width_mm": real(o.width),
        "height_mm": real(o.height),
        "offset_mm": real(o.offset),
        "sill_mm": real(o.sill),
        "bounds": prism_bounds(o.cut, o.sill, o.height),
    }
    void = model.element(
        "IfcOpeningElement",
        o.id,
        "opening",
        ".OPENING.",
        [cut],
        contained=False,
        parent=host,
        axes=axes,
        **dims,
    )
    model.root("IfcRelVoidsElement", o.id, None, host, void)
    attributes = (
        real(o.height),
        real(o.width),
        f".{o.kind.upper()}.",
        ".NOTDEFINED.",
        "$",
    )
    fill = model.element(
        "Ifc" + o.kind.title(),
        o.id,
        o.kind,
        attributes,
        parent=void,
        hinge=o.hinge,
        swing=o.swing,
        **dims,
    )
    model.root("IfcRelFillsElement", o.id, None, void, fill)
    model.properties(
        fill,
        HostWall=o.wall.id,
        Offset=o.offset,
        Sill=o.sill,
        Hinge=o.hinge,
        Swing=o.swing,
    )


def architecture(model, plan, building, height):
    runs = footprints(plan, building)
    wall_area = sum(face.area for face in runs.values())
    check(
        abs(wall_area + plan.net - plan.envelope.area)
        < max(0.1, plan.envelope.length * 0.00002),
        "Wall and room areas do not cover the footprint",
    )
    for wid, face in runs.items():
        openings = [o for o in plan.openings if o.wall.id == wid]
        solids = [model.sweep(p, height) for p in get_parts(face)]
        check(bool(solids), f"Empty footprint for {wid}")
        volume = face.area * height - sum(o.cut.area * o.height for o in openings)
        wall = model.element(
            "IfcWall",
            wid,
            "wall",
            ".NOTDEFINED.",
            solids,
            key="wall/" + wid,
            volume=volume,
            height_mm=real(height),
            host=wid,
            bounds=prism_bounds(face, 0, height),
        )
        w = plan.walls[wid]
        model.properties(
            wall,
            AxisStartX=w.start[0],
            AxisStartY=w.start[1],
            AxisEndX=w.end[0],
            AxisEndY=w.end[1],
            Thickness=w.thickness,
            Height=height,
        )
        for o in openings:
            check(
                o.sill + o.height <= height + 1e-7 and face.buffer(1e-6).covers(o.cut),
                f"{o.id} exceeds wall {wid}. Check wall height and opening dimensions.",
            )
            opening(model, wall, o)
    names = Counter()
    spaces = []
    for room in plan.rooms:
        names[room.name] += 1
        key = f"{room.name}/{names[room.name]}"
        spaces.append(model.space(room, height, key, len(spaces) + 1))
    model.aggregate(model.storey, spaces)
    if building:
        roof = model.element("IfcRoof", "roof", "roof", ".GABLE_ROOF.")
        slopes = []
        for p in building.shell:
            if p.role == "wall":
                continue
            entity, subtype = {
                "gable": ("IfcWall", ".POLYGONAL."),
                "floor-zone": ("IfcSlab", ".FLOOR."),
                "roof-zone": ("IfcSlab", ".ROOF."),
            }[p.role]
            is_roof = p.role == "roof-zone"
            ref = model.element(
                entity,
                p.id,
                p.role,
                subtype,
                [piece_sweep(model, p)],
                key="zone/" + p.id,
                volume=p.volume,
                bounds=p.bounds,
                host=p.group,
                contained=not is_roof,
                parent=roof if is_roof else None,
            )
            if is_roof:
                slopes.append(ref)
        model.aggregate(roof, slopes)


def piece_sweep(model, piece):
    # Source profiles are XZ or YZ. Right-handed XZ extrudes toward -Y.
    if piece.axis == 0:
        axes = model.axes(
            (0, piece.back, 0), model.direction(0, -1, 0), model.direction(1, 0, 0)
        )
    else:
        axes = model.axes(
            (piece.front, 0, 0), model.direction(1, 0, 0), model.direction(0, 1, 0)
        )
    return model.sweep(piece.profile, piece.back - piece.front, axes)


def framing(model, building):
    for piece in building.frame:
        if piece.role in {
            "stud",
            "king",
            "jack",
            "gable-stud",
            "upper-cripple",
            "lower-cripple",
        }:
            subtype = ".STUD."
        elif piece.role.endswith("-plate"):
            subtype = ".PLATE."
        elif piece.role == "rafter":
            subtype = ".RAFTER."
        else:
            subtype = ".MEMBER."
        # Generated member numbers may change when another wall gains a stud.
        bounds = "/".join(f"{v:.6f}" for corner in piece.bounds for v in corner)
        key = f"{piece.group}/{piece.role}/{piece.opening}/{bounds}"
        model.element(
            "IfcMember",
            piece.id,
            piece.role,
            subtype,
            [piece_sweep(model, piece)],
            key=key,
            host=piece.group,
            opening=piece.opening,
            volume=piece.volume,
            bounds=piece.bounds,
        )


def check_map(record, rows):
    """Compare the reopened export index to the selected build's schedules."""
    walls = [r for r in rows if r["role"] == "wall"]
    check(
        [r["id"] for r in walls] == [r["wall"] for r in record.table("walls.csv")],
        "Wall schedule mismatch",
    )
    spaces = [r for r in rows if r["role"] == "room"]
    check(
        len(spaces) == record.report["rooms"]
        and abs(sum(float(r["net_m2"]) for r in spaces) - record.report["net_m2"])
        < 0.00000051,
        "Room area mismatch",
    )
    fills = [r for r in rows if r["role"] in ("door", "window")]
    openings = record.table("openings.csv")
    check(
        len(fills) == len(openings) == sum(r["role"] == "opening" for r in rows),
        "Opening count mismatch",
    )
    for a, b in zip(
        sorted(fills, key=lambda x: x["id"]), sorted(openings, key=lambda x: x["id"])
    ):
        check(
            (a["id"], a["host"], a["role"], a["hinge"], a["swing"])
            == (b["id"], b["wall"], b["kind"], b["hinge"], b["swing"])
            and all(
                abs(float(a[k]) - float(b[k])) < 1e-6
                for k in ("offset_mm", "sill_mm", "width_mm", "height_mm")
            ),
            f"Opening schedule mismatch for {b['id']}",
        )
    if record.kind == "building":
        mapped = {
            ("wall-" + r["id"] if r["role"] == "wall" else r["id"]): r
            for r in rows
            if r["volume_m3"]
        }
        components = record.table("components.csv")
        check(len(mapped) == len(components), "Component count mismatch")
        for c in components:
            r = mapped.get(c["id"])
            check(
                r
                and (r["host"], r["role"], r["opening"])
                == (c["host"], c["role"], c["opening"])
                and abs(float(r["volume_m3"]) - float(c["volume_m3"])) <= 0.000005001
                and all(
                    abs(float(r[k]) - float(c[k])) <= 0.000005001 for k in BOUND_FIELDS
                ),
                f"Component mismatch for {c['id']}",
            )


def export(folder, revision=None, height_mm=None):
    record = records.read(folder, revision)
    check(record.kind in ("plan", "building"), "IFC export requires a plan or building")
    page = {key: record.report[key] for key in ("paper", "scale")}
    building = None
    if record.kind == "building":
        check(height_mm is None, "Buildings use wall_height from design.toml")
        building = parse_building(record.data, **page)
        plan = building.plan
        height = building.spec.wall_height
        source = "building design"
    else:
        plan = parse(record.data, **page)
        height = ASSUMED_WALL_HEIGHT_MM if height_mm is None else number(height_mm)
        check(height >= 1, "Plan wall height must be at least 1 mm")
        source = "assumed 8 ft" if height_mm is None else "plan export override"
    model = Model(folder.name, plan.title, "model.ifc")
    architecture(model, plan, building, height)
    models = [model]
    if building:
        frame = Model(folder.name, plan.title, "framing.ifc")
        framing(frame, building)
        models.append(frame)
    now = datetime.now(UTC)
    dest = folder / "out" / now.strftime("ifc-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "ifc"
        stage.mkdir()
        fields = [
            "file",
            "global_id",
            "ifc_class",
            "id",
            "role",
            "host",
            "opening",
            "offset_mm",
            "width_mm",
            "height_mm",
            "sill_mm",
            "hinge",
            "swing",
            "net_m2",
            "volume_m3",
            *BOUND_FIELDS,
        ]
        index = stage / "elements.csv"
        with index.open("w", encoding="utf8", newline="") as f:
            writer = csv.DictWriter(f, fields)
            writer.writeheader()
            for item in models:
                item.properties(
                    item.storey,
                    Revision=record.directory.name,
                    RecordSHA256=record.digest,
                    WallHeight=height,
                    HeightSource=source,
                )
                item.write(stage, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
                writer.writerows(item.rows)
        with index.open(encoding="utf8", newline="") as f:
            rows = list(csv.DictReader(f))
        check_map(record, rows)
        result = {
            **record.identity(),
            "schema": "IFC4",
            "length_unit": "mm",
            "wall_height_mm": height,
            "height_source": source,
            "net_m2": record.report["net_m2"],
            "models": {
                m.filename: {
                    "project_id": m.project_id,
                    "counts": dict(Counter(r["ifc_class"] for r in m.rows)),
                }
                for m in models
            },
            "scope": "Concept only. Openings have semantic fills without panels. Verify stock, structure, site and code separately.",
            "sha256": revisions.hashes(
                stage, [m.filename for m in models] + [index.name]
            ),
        }
        (stage / "checks.json").write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf8"
        )
        stage.rename(dest)
    return dest, result
