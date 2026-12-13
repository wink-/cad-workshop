"""Coordinate schematic service envelopes and quantity-only finish layers."""

import re
from collections import defaultdict
from itertools import pairwise
from math import dist, isclose

from shapely import LineString, STRtree, union_all

from ..parts.catalog import require
from .types import box, fields, ident, number

HEADERS = {
    "fixtures.csv": "id level trade kind x_mm y_mm z_mm",
    "routes.csv": "id route level trade system from_id to_id x1_mm y1_mm z1_mm x2_mm y2_mm z2_mm length_mm",
    "service-lengths.csv": "trade system routes segments length_m",
    "finishes.csv": "level surface material gross_m2 deduction_m2 net_m2 waste_percent with_allowance_m2 thickness_mm net_m3 with_allowance_m3",
}

ELECTRICAL = {"panel", "junction", "outlet", "switch", "light"}
PLUMBING = {"manifold", "sink", "toilet", "shower", "water-heater", "cleanout"}
SYSTEMS = {
    "power": ELECTRICAL,
    "lighting": ELECTRICAL,
    "cold": PLUMBING - {"cleanout"},
    "hot": PLUMBING - {"cleanout", "toilet"},
    "drain": {"sink", "toilet", "shower", "cleanout"},
}
# Half-extents of explanatory symbols, independent of real product sizes.
PORT = 40.0
RUN = 10.0
EPS = 1e-6


def _interiors(model):
    """Exposed room boundaries include both faces of the partition network."""
    partitions = defaultdict(list)
    for row in model.tables.get("walls.csv", []):
        if row["kind"] == "partition":
            segment = LineString(
                [(row["x1_mm"], row["y1_mm"]), (row["x2_mm"], row["y2_mm"])]
            )
            partitions[row["level"]].append(
                segment.buffer(row["thickness_mm"] / 2, cap_style="flat")
            )
    return {
        key: level.interior.difference(union_all(partitions[key]), grid_size=EPS)
        for key, level in model.levels.items()
    }


def _finishes(model, clear):
    if "finishes" not in model.data:
        return
    data = model.data["finishes"]
    materials = ("floor", "ceiling", "interior", "exterior", "insulation")
    fields(data, (), (*materials, "insulation_mm", "waste_percent"))
    require(any(m in data for m in materials), "Specify at least one finish material")
    require(
        ("insulation" in data) == ("insulation_mm" in data),
        "Provide insulation and insulation_mm together",
    )
    for surface in set(data).intersection(materials):
        label = data[surface]
        require(
            isinstance(label, str)
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_. /-]{0,79}", label),
            f"Expected a material name for {surface}",
        )
    waste = number(data.get("waste_percent", 0), "finish waste percentage", 0, 100)
    levels = sorted(model.levels.values(), key=lambda v: v.z)
    thickness = 0
    if "insulation" in data:
        thickness = number(
            data["insulation_mm"],
            "insulation thickness",
            0.001,
            min(v.wall for v in levels),
        )
    partitions = {
        r["id"] for r in model.tables.get("walls.csv", []) if r["kind"] == "partition"
    }
    exterior = defaultdict(float)
    interior = defaultdict(float)
    for row in model.tables.get("openings.csv", []):
        area = row["width_mm"] * row["height_mm"] / 1e6
        level = row["level"]
        if row["wall"] in partitions:
            interior[level] += 2 * area
        else:
            exterior[level] += area
            interior[level] += area
    storeys = {r["id"]: r for r in model.tables.get("levels.csv", [])}
    for i, level in enumerate(levels):
        key = level.id
        outline = level.polygon
        wall_length = (outline.area - level.interior.area) / level.wall
        gross = outline.area / 1e6
        usable = clear[key].area / 1e6
        # An upper stairwell cuts the lower ceiling, not its own ceiling.
        void = 0.0
        if i + 1 < len(levels):
            above = levels[i + 1].id
            void = storeys.get(above, {}).get("stair_void_m2", 0)
        quantities = {
            "floor": (gross, storeys.get(key, {}).get("net_m2", usable)),
            "ceiling": (gross, usable - void),
            "interior": (clear[key].length * level.height / 1e6, None),
            "exterior": (outline.length * level.height / 1e6, None),
            "insulation": (wall_length * level.height / 1e6, None),
        }
        for surface, (total, net) in quantities.items():
            if surface not in data:
                continue
            if net is None:
                net = total - (
                    interior[key] if surface == "interior" else exterior[key]
                )
            require(-EPS <= net <= total + EPS, f"Invalid {surface} area on {key}")
            net = max(0, min(net, total))
            allowance = net * (1 + waste / 100)
            depth = thickness if surface == "insulation" else 0
            model.tables["finishes.csv"].append(
                {
                    "level": key,
                    "surface": surface,
                    "material": data[surface],
                    "gross_m2": round(total, 6),
                    "deduction_m2": round(total - net, 6),
                    "net_m2": round(net, 6),
                    "waste_percent": waste,
                    "with_allowance_m2": round(allowance, 6),
                    "thickness_mm": depth or "",
                    "net_m3": round(net * depth / 1000, 6) if depth else "",
                    "with_allowance_m3": round(allowance * depth / 1000, 6)
                    if depth
                    else "",
                }
            )


def _point(point, level):
    require(
        isinstance(point, list) and len(point) == 3, "Expected [x, y, height] in mm"
    )
    x, y, h = (number(value, "service coordinate") for value in point)
    return (x, y, level.z + h)


def _fixtures(model, elements):
    fixtures = {}
    for spec in model.data.get("fixtures", []):
        fields(spec, "id level kind at_mm")
        uid = ident(spec["id"])
        require(uid not in fixtures, f"Duplicate fixture {uid}")
        ref = ident(spec["level"])
        require(ref in model.levels, f"Unknown level on fixture {uid}")
        level = model.levels[ref]
        kind = ident(spec["kind"])
        require(kind in ELECTRICAL | PLUMBING, f"Unsupported fixture kind {kind}")
        trade = "electrical" if kind in ELECTRICAL else "plumbing"
        x, y, z = _point(spec["at_mm"], level)
        require(
            level.z + PORT <= z <= level.z + level.height - PORT,
            f"Fixture {uid} crosses floor or ceiling",
        )
        marker = box(
            f"fixture-{uid}",
            f"{trade}-fixture",
            ref,
            kind,
            x - PORT,
            y - PORT,
            z - PORT,
            2 * PORT,
            2 * PORT,
            2 * PORT,
            {"fixture": uid, "kind": kind, "trade": trade},
        )
        elements.append(marker)
        fixtures[uid] = (level, kind, (x, y, z))
        model.tables["fixtures.csv"].append(
            {
                "id": uid,
                "level": ref,
                "trade": trade,
                "kind": kind,
                "x_mm": x,
                "y_mm": y,
                "z_mm": z,
            }
        )
    return fixtures


def _storey(model, z):
    for level in model.levels.values():
        if level.z + RUN <= z <= level.z + level.height - RUN:
            return level
    raise ValueError(f"Route bend at Z={z:g} must be inside a clear storey")


def _spans(row, levels, a, b, axis, start, end):
    # The length schedule retains the complete centerline, including slab crossings.
    segment = row["id"]
    props = {key: row[key] for key in ("route", "system", "trade", "from_id", "to_id")}
    props["segment"] = segment
    # Trim to each fixture face. The incoming run owns the whole elbow cube.
    direction = 1 if b[axis] > a[axis] else -1
    left = PORT if start else RUN
    right = PORT if end else RUN
    require(
        abs(b[axis] - a[axis]) > left + right + EPS,
        f"Segment {segment} too short for markers or elbows",
    )
    lo = [v - RUN for v in a]
    hi = [v + RUN for v in a]
    lo[axis], hi[axis] = sorted(
        (a[axis] + direction * left, b[axis] - direction * (PORT if end else -RUN))
    )
    for index, level in enumerate(levels, 1):
        z0 = max(level.z, lo[2])
        z1 = min(level.z + level.height, hi[2])
        if z1 - z0 <= EPS:
            continue
        yield box(
            f"route-{segment}-p{index}",
            f"{row['trade']}-route",
            level.id,
            row["system"],
            lo[0],
            lo[1],
            z0,
            hi[0] - lo[0],
            hi[1] - lo[1],
            z1 - z0,
            props,
        )


def _routes(model, fixtures, elements):
    seen = set()
    totals = defaultdict(list)
    levels = sorted(model.levels.values(), key=lambda level: level.z)
    risers = []
    for spec in model.data.get("routes", []):
        fields(spec, "id system from to", "via_mm")
        uid = ident(spec["id"])
        require(uid not in seen, f"Duplicate route {uid}")
        seen.add(uid)
        system = ident(spec["system"])
        require(system in SYSTEMS, f"Unknown service system {system}")
        trade = "electrical" if system in ("power", "lighting") else "plumbing"
        src, dst = ident(spec["from"]), ident(spec["to"])
        require(
            src != dst and src in fixtures and dst in fixtures,
            f"Route {uid} needs two distinct known fixtures",
        )
        origin, kind_a, p = fixtures[src]
        _, kind_b, q = fixtures[dst]
        require(
            {kind_a, kind_b} <= SYSTEMS[system],
            f"Incompatible fixtures on {system} route {uid}",
        )
        via = spec.get("via_mm", [])
        require(isinstance(via, list), "Route via_mm must be an array of bend points")
        path = [p, *(_point(v, origin) for v in via), q]
        previous = None
        for n, (a, b) in enumerate(pairwise(path), 1):
            segment = f"{uid}-s{n}"
            axes = [
                i for i in range(3) if not isclose(a[i], b[i], rel_tol=0, abs_tol=EPS)
            ]
            require(len(axes) == 1, f"Expected one changing axis on {segment}")
            axis = axes[0]
            require(axis != previous, f"Redundant bend or reversal at {segment}")
            previous = axis
            first, last = _storey(model, a[2]), _storey(model, b[2])
            if first != last:
                risers.append(segment)
            row = {
                "id": segment,
                "route": uid,
                "level": first.id,
                "trade": trade,
                "system": system,
                "from_id": src,
                "to_id": dst,
                "x1_mm": a[0],
                "y1_mm": a[1],
                "z1_mm": a[2],
                "x2_mm": b[0],
                "y2_mm": b[1],
                "z2_mm": b[2],
                "length_mm": dist(a, b),
            }
            spans = list(_spans(row, levels, a, b, axis, n == 1, n == len(path) - 1))
            require(spans, f"{segment} has no visible run outside the slab")
            elements.extend(spans)
            model.tables["routes.csv"].append(row)
            totals[trade, system].append(row)
    for (trade, system), rows in sorted(totals.items()):
        model.tables["service-lengths.csv"].append(
            {
                "trade": trade,
                "system": system,
                "routes": len({r["route"] for r in rows}),
                "segments": len(rows),
                "length_m": round(sum(r["length_mm"] for r in rows) / 1000, 6),
            }
        )
    connected = {r[k] for r in model.tables["routes.csv"] for k in ("from_id", "to_id")}
    standalone = sorted(fixtures.keys() - connected)
    if standalone:
        model.warnings.append(
            "Unrouted service markers include " + ", ".join(standalone) + "."
        )
    if risers:
        model.warnings.append(
            "Riser centerlines cross slabs at "
            + ", ".join(risers)
            + ". Check penetrations, sleeves and firestopping. No slab holes were created."
        )


def _check(elements, clear):
    # All service markers are world-aligned boxes. Touching joints are permitted.
    tree = STRtree([e.footprint for e in elements])
    for i, e in enumerate(elements):
        require(
            clear[e.level].covers(e.footprint),
            f"{e.id} crosses a wall or leaves level {e.level}",
        )
        for j in tree.query(e.footprint):
            if j >= i:
                continue
            other = elements[j]
            a, b = e.bounds, other.bounds
            require(
                any(min(a[k + 3], b[k + 3]) - max(a[k], b[k]) <= EPS for k in range(3)),
                f"Service envelopes overlap at {e.id} and {other.id}",
            )


def populate(model):
    for key in HEADERS:
        model.tables[key] = []
    for key in ("fixtures", "routes"):
        require(
            isinstance(model.data.get(key, []), list),
            f"{key} must be an array of tables",
        )
    clear = _interiors(model)
    _finishes(model, clear)
    elements = []
    fixtures = _fixtures(model, elements)
    _routes(model, fixtures, elements)
    if elements:
        _check(elements, clear)
        for e in elements:
            model.add(e)
        model.warnings.append(
            "Services are conceptual markers and centerlines. Qualified local review is required for electrical loads, plumbing sizes and slopes, clearances, penetrations and code."
        )
