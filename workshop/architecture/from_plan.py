"""Carry a Phase 3 drawing or Phase 4 building into a separate architecture model."""

import json
import tomllib
from itertools import pairwise

from shapely import Point, orient_polygons, union_all

from .. import core
from ..parts.catalog import require
from ..plans.model import ASSUMED_WALL_HEIGHT_MM, EPS, Wall, parse
from . import envelope


def _outline(plan):
    points = [
        (round(x, 6), round(y, 6))
        for x, y in list(orient_polygons(plan.envelope).exterior.coords)[:-1]
    ]
    # A square end cap can leave extra collinear vertices on a straight run.
    corners = []
    for i, b in enumerate(points):
        a, c = points[i - 1], points[(i + 1) % len(points)]
        if not (a[0] == b[0] == c[0] or a[1] == b[1] == c[1]):
            corners.append(b)
    require(len(corners) >= 4, "Cannot identify an orthogonal perimeter")
    start = min(range(len(corners)), key=lambda i: corners[i][::-1])
    return corners[start:] + corners[:start]


def _walls(plan, outline):
    """Match one source centerline to each outside face, then trim T joints."""
    hosts = {}
    exterior = []
    walls = list(plan.walls.values())
    for i, (a, b) in enumerate(pairwise(outline + outline[:1]), 1):
        candidates = []
        for wall in walls:
            side = Wall(f"ground-w{i}", a, b, wall.thickness)
            if side.along[0] * wall.along[1] != side.along[1] * wall.along[0]:
                continue
            midpoint = Point(side.at(side.axis.length / 2, wall.thickness / 2))
            if wall.axis.distance(midpoint) < EPS:
                candidates.append((wall, side))
        require(
            len(candidates) == 1,
            f"Cannot match outer edge {i}. Use one continuous wall per side.",
        )
        old, new = candidates[0]
        require(
            old.id not in hosts,
            "A wall continues past a perimeter corner. Split it at the corner.",
        )
        hosts[old.id] = new
        exterior.append(old)
    thickness = exterior[0].thickness
    require(
        all(w.thickness == thickness for w in exterior),
        "Use uniform exterior wall thickness",
    )
    shell = plan.envelope - plan.envelope.buffer(-thickness, join_style="mitre")
    require(
        shell.symmetric_difference(union_all([w.footprint for w in exterior])).area
        < 0.01,
        "Unmatched or split perimeter walls. Use one wall per exterior edge.",
    )
    partitions = []
    projected = [shell]
    for wall in walls:
        if wall.id in hosts:
            continue

        def trim(point, wall=wall):
            neighbors = [
                other
                for other in walls
                if other != wall and other.axis.distance(Point(point)) < EPS
            ]
            require(
                len(neighbors) == 1
                and neighbors[0].along[0] != wall.along[0]
                and neighbors[0].along[1] != wall.along[1],
                f"Partition {wall.id} needs a simple T joint at each end",
            )
            return neighbors[0].thickness / 2

        left, right = trim(wall.start), wall.axis.length - trim(wall.end)
        require(right > left, f"Partition {wall.id} disappears after trimming")
        a, b = wall.at(left), wall.at(right)
        new = Wall(wall.id, a, b, wall.thickness)
        hosts[wall.id] = new
        projected.append(new.axis.buffer(new.thickness / 2, cap_style="flat"))
        partitions.append(
            {
                "id": wall.id,
                "level": "ground",
                "start": a,
                "end": b,
                "thickness_mm": wall.thickness,
            }
        )
    original = union_all([w.footprint for w in walls])
    require(
        union_all(projected).symmetric_difference(original).area < 0.01,
        "Wall junctions would change during conversion. Use simple T partitions.",
    )
    return thickness, hosts, partitions


def _opening(item, host):
    # Preserve the physical jambs. Reverse both hinge and swing semantics
    # whenever the new counterclockwise host runs in the opposite direction.
    along = host.along

    def parameter(p):
        return sum(
            (pos - origin) * u
            for pos, origin, u in zip(p, host.start, along, strict=True)
        )

    a, b = map(parameter, item.endpoints)
    require(abs(abs(a - b) - item.width) < EPS, f"Misaligned host at {item.id}")
    row = {
        "id": item.id,
        "wall": host.id,
        "kind": item.kind,
        "offset_mm": round(min(a, b), 7),
        "width_mm": item.width,
        "height_mm": item.height,
        "sill_mm": round(item.sill, 7),
    }
    if item.kind == "door":
        row["hinge"] = (
            item.hinge if a < b else {"start": "end", "end": "start"}[item.hinge]
        )
        row["swing"] = (
            item.swing if a < b else {"left": "right", "right": "left"}[item.swing]
        )
    return row


def convert(name, data):
    """Return a self-contained, checked migration. Do not modify either project."""
    core.valid_name(name)
    require(
        isinstance(data, dict) and data.get("kind") in ("plan", "building"),
        "Use an existing plan or building as the source",
    )
    building = None
    if data["kind"] == "building":
        from ..buildings.model import parse_building

        building = parse_building(data)
        plan = building.plan
    else:
        plan = parse(data)
    outline = _outline(plan)
    thickness, hosts, partitions = _walls(plan, outline)
    openings = [_opening(o, hosts[o.wall.id]) for o in plan.openings]
    header = {
        "name": name,
        "kind": "architecture",
        "units": "mm",
        "title": plan.title,
        "revision": plan.revision,
        "paper": "a2" if plan.paper in ("a2", "arch-d") else "a3",
        "scale": plan.scale,
    }
    level = {
        "id": "ground",
        "z_mm": 0,
        "height_mm": building.spec.wall_height if building else ASSUMED_WALL_HEIGHT_MM,
        "slab_mm": round(-building.floor_z, 6) if building else 150,
        "wall_mm": thickness,
        "outline": outline,
    }
    lines = [f"{k} = {json.dumps(v)}" for k, v in header.items()]
    lines += [
        "",
        "# Converted to an independent one-storey model. Confirm floor zones and foundation.",
        f"# Original sheet {plan.paper} at 1:{plan.scale}. Source dimensions in {plan.units}.",
        "# Host mapping " + json.dumps({k: v.id for k, v in hosts.items()}),
        "# Source room tags and drawing dimensions are reference annotations only.",
        "# Rooms " + json.dumps(data.get("rooms", [])),
        "# Dimensions " + json.dumps(data.get("dimensions", [])),
    ]
    tables = [("levels", [level]), ("partitions", partitions), ("openings", openings)]
    if building:
        spec = building.spec
        lines += [
            "# Floor and roof assemblies are composite depth allowances. No member framing transferred.",
            "# Prior framing, sections and waste assumptions "
            + json.dumps(data["building"]),
        ]
        tables.append(
            (
                "roofs",
                [
                    {
                        "id": "gable",
                        "level": "ground",
                        "style": "gable",
                        "pitch": spec.pitch,
                        "ridge_axis": "x",
                        "overhang_mm": spec.overhang,
                        "thickness_mm": round(
                            (spec.rafter_depth + spec.roof_deck) * building.factor, 6
                        ),
                    }
                ],
            )
        )
    else:
        lines += [
            "# Assumed 2438.4 mm clear height and 150 mm slab. No roof inferred from the drawing."
        ]
    for key, rows in tables:
        for row in rows:
            lines.extend(
                ["", f"[[{key}]]", *(f"{k} = {json.dumps(v)}" for k, v in row.items())]
            )
    source = "\n".join(lines) + "\n"
    model = envelope.assemble(tomllib.loads(source))
    if building:
        from . import roofs

        roofs.populate(model)
    require(
        len(model.tables["spaces.csv"]) == len(plan.rooms)
        and abs(model.tables["levels.csv"][0]["net_m2"] * 1e6 - plan.net) < 0.01,
        "Room count or net area changed during conversion",
    )
    return source
