"""Floor-standing rectangles and directional service areas in plan coordinates."""

import json
import re
from dataclasses import dataclass
from itertools import combinations

from shapely import Point, Polygon, box, union_all
from shapely.affinity import rotate

from ..plans.model import EPS, check, fields, number
from ..review.access import routes
from ..review.records import finding

# Illustrative local width, depth and front access, in mm. No product specifications.
CATALOG = {
    "bed": (1524, 2032, 610),
    "chair": (500, 530, 450),
    "desk": (1370, 710, 810),
    "sofa": (2100, 900, 610),
    "table": (1524, 914, 760),
    "wardrobe": (1200, 600, 760),
    "sink": (760, 560, 760),
    "toilet": (410, 710, 760),
    "shower": (914, 914, 760),
    "fridge": (900, 810, 1000),
    "washer": (690, 760, 915),
    "cabinet": (915, 610, 760),
    "shelf": (1200, 400, 610),
    "workbench": (1829, 762, 915),
    "assembly-table": (1524, 915, 915),
    "printer-stand": (760, 760, 915),
    "tool-cart": (690, 460, 610),
    "drill-press": (600, 800, 915),
    "compressor": (760, 510, 760),
    "dust-collector": (800, 800, 760),
}
UNITS = {"in": 25.4, "mm": 1}


@dataclass
class Item:
    id: str
    kind: str
    at: tuple
    angle: int
    size: tuple
    clearance: tuple
    body: Polygon
    zone: Polygon
    room: str = ""


def item(row, factor):
    fields(row, "id kind at", "size angle clearance", "item")
    key, kind = row["id"], row["kind"]
    check(
        isinstance(key, str) and re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,7}", key),
        "Use a letter then up to 7 letters, digits, underscores or hyphens for each item ID",
    )
    check(
        isinstance(kind, str) and (kind in CATALOG or kind == "custom"),
        f"{key} needs a catalog kind or custom",
    )
    angle = row.get("angle", 0)
    check(
        type(angle) is int and angle in (0, 90, 180, 270),
        f"{key} angle must be 0, 90, 180 or 270 degrees",
    )

    def lengths(name, count):
        values = row.get(name)
        check(
            isinstance(values, list) and len(values) == count,
            f"{key} needs {count} values in {name}",
        )
        return tuple(number(v, positive=name == "size") * factor for v in values)

    x, y = lengths("at", 2)
    size = (
        lengths("size", 2) if kind == "custom" or "size" in row else CATALOG[kind][:2]
    )
    if "clearance" in row:
        clearance = lengths("clearance", 4)
    else:
        clearance = (CATALOG[kind][2] if kind != "custom" else 0, 0, 0, 0)
    check(min(clearance) >= 0, f"Negative clearance on {key}")
    a, b = (v / 2 for v in size)
    front, right, back, left = clearance
    # South-facing at 0 degrees. Rotate the *offset* service zone around the same pivot.
    body = rotate(box(x - a, y - b, x + a, y + b), angle, (x, y))
    zone = rotate(
        box(x - a - left, y - b - front, x + a + right, y + b + back), angle, (x, y)
    )
    check(
        body.area > EPS and body.is_valid, f"{key} footprint too small for a floor plan"
    )
    return Item(key, kind, (x, y), angle, size, clearance, body, zone)


def parse(data):
    fields(data, "units items", "approach", label="layout")
    units, rows = data["units"], data["items"]
    check(isinstance(units, str) and units in UNITS, "Layout units must be mm or in")
    check(
        isinstance(rows, list) and 1 <= len(rows) <= 200,
        "Use 1 to 200 entries in items",
    )
    if "approach" in data:
        check(
            number(data["approach"], positive=False) >= 0,
            "Door approach must be nonnegative",
        )
    items = [item(row, UNITS[units]) for row in rows]
    check(len({part.id.lower() for part in items}) == len(items), "Duplicate item ID")
    return items


def approaches(plan, distance):
    """Reserve a strip inside the room on the side opposite each swing."""
    result = {}
    if not distance:
        return result
    for op in plan.openings:
        if not op.hinge:
            continue
        wall = op.wall
        sign = -1 if op.swing == "left" else 1
        face = wall.thickness / 2
        point = Point(wall.at(op.offset + op.width / 2, sign * (face + EPS)))
        room = next((r for r in plan.rooms if r.polygon.contains(point)), None)
        if room:
            a = wall.at(op.offset, sign * face)
            b = wall.at(op.offset + op.width, sign * (face + distance))
            result[op.id] = room.polygon.intersection(box(*a, *b))
    return result


def rooms_by_name(plan):
    return dict(zip(routes(plan)["room_labels"], (r.polygon for r in plan.rooms)))


def areas(plan, items):
    """Clip the union per room. Shared service areas and overlapping bodies count once."""
    bodies = union_all([obj.body for obj in items])
    zones = union_all([obj.zone for obj in items])
    result = {}
    for name, room in rooms_by_name(plan).items():
        occupied = room.intersection(bodies).area
        reserved = room.intersection(zones).area
        result[name] = {
            "net_m2": round(room.area / 1e6, 6),
            "occupied_m2": round(occupied / 1e6, 6),
            "service_m2": round((reserved - occupied) / 1e6, 6),
            "unallocated_m2": round((room.area - reserved) / 1e6, 6),
        }
    return result


def inspect(plan, items, door_zones=None):
    rooms = rooms_by_name(plan)
    # Numerical tolerance only. Touching faces are allowed.
    limits = {name: room.buffer(EPS) for name, room in rooms.items()}
    swings = {op.id: op.sector for op in plan.openings if op.hinge}
    issues = []

    def issue(code, ids, shape, action, other=""):
        p = shape.representative_point()
        location = " / ".join(ids + ([other] if other else []))
        issues.append(
            finding(
                code,
                location,
                {
                    "items": ids,
                    "at_mm": [round(p.x, 3), round(p.y, 3)],
                    "area_mm2": round(shape.area, 3),
                },
                action,
                "error",
            )
        )

    for obj in items:
        obj.room = next(
            (name for name, room in limits.items() if room.covers(obj.body)),
            "",
        )
        if not obj.room:
            outside = obj.body.difference(union_all(list(rooms.values())))
            issue(
                "outside-room",
                [obj.id],
                outside if outside.area else obj.body,
                "Move the complete footprint inside a single room, clear of walls and thresholds.",
            )
        elif not limits[obj.room].covers(obj.zone):
            issue(
                "clearance-outside-room",
                [obj.id],
                obj.zone.difference(rooms[obj.room]),
                "Rotate the item or move its service area inside the room.",
                obj.room,
            )
        for door, area in (door_zones or {}).items():
            overlap = area.intersection(obj.body)
            if overlap.area > EPS:
                issue(
                    "door-approach",
                    [obj.id],
                    overlap,
                    f"Move the footprint clear of the approach to {door}.",
                    door,
                )
        for door, sector in swings.items():
            for code, shape in [("door-sweep", obj.body), ("clearance-door", obj.zone)]:
                overlap = shape.intersection(sector)
                if overlap.area > EPS:
                    issue(
                        code,
                        [obj.id],
                        overlap,
                        f"Keep the full {door} swing clear of equipment and service areas.",
                        door,
                    )
                    break

    for a, b in combinations(items, 2):
        overlap = a.body.intersection(b.body)
        if overlap.area > EPS:
            issue(
                "collision",
                [a.id, b.id],
                overlap,
                "Separate the two footprints. Check center points and rotation.",
            )
            continue
        for owner, intruder in ((a, b), (b, a)):
            overlap = owner.zone.intersection(intruder.body)
            if overlap.area > EPS:
                issue(
                    "blocked-clearance",
                    [owner.id, intruder.id],
                    overlap,
                    f"Move {intruder.id} out of the access zone of {owner.id}.",
                )
    return issues


def starter(plan):
    """Try plausible placements along room edges. Skip examples that do not fit."""
    units = plan.units
    factor = UNITS[units]
    placed = []
    rows = []
    rooms = sorted(plan.rooms, key=lambda r: -r.polygon.area)
    distance = 24 if units == "in" else 609.6
    swings = [o.sector for o in plan.openings if o.hinge]
    swings.extend(approaches(plan, distance * factor).values())

    def place(key, kind, index):
        depth = CATALOG[kind][1]
        for room in rooms[index:] + rooms[:index]:
            x, y, u, v = room.polygon.bounds
            d = depth / 2 + 65
            for angle in (0, 270, 90, 180):
                for t in (0.5, 0.24, 0.76):
                    p = x + (u - x) * t
                    q = y + (v - y) * t
                    center = {
                        0: (p, v - d),
                        270: (u - d, q),
                        90: (x + d, q),
                        180: (p, y + d),
                    }[angle]
                    row = {
                        "id": key,
                        "kind": kind,
                        "at": [round(c / factor, 3) for c in center],
                        "angle": angle,
                    }
                    candidate = item(row, factor)
                    if room.polygon.covers(candidate.zone) and all(
                        candidate.zone.disjoint(block)
                        for block in swings + [part.zone for part in placed]
                    ):
                        rows.append(row)
                        placed.append(candidate)
                        return

    for index, (key, kind) in enumerate(
        [
            ("B1", "workbench"),
            ("T1", "desk"),
            ("S1", "shelf"),
            ("P1", "printer-stand"),
            ("C1", "tool-cart"),
        ]
    ):
        place(key, kind, index if index < len(rooms) else 0)
    check(
        rows,
        "No starter furniture fits. Add a measured custom footprint to src/layout.toml.",
    )
    lines = [
        f'units = "{units}"',
        "# Measured from the non-swing wall face. Replace this example distance.",
        f"approach = {distance}",
        "# Centers in plan coordinates. Front at 0 / 90 / 180 / 270 faces south / east / north / west.",
        "# Optional overrides in these units include size = [width, depth], clearance = [front, right, back, left].",
        "items = [",
    ]
    for row in rows:
        lines.append(
            "  { " + ", ".join(f"{k} = {json.dumps(v)}" for k, v in row.items()) + " },"
        )
    return ("\n".join(lines) + "\n]\n").encode()
