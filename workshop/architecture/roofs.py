"""Roof planes above an outer wall line, with closed end walls and plumb seams."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations, pairwise
from math import dist, hypot

from shapely import LineString, Point, Polygon, box, get_parts, union_all
from shapely.geometry.polygon import orient
from shapely.ops import polygonize

from ..parts.catalog import require
from .types import Element, Model, fields, ident, number

HEADERS = {
    "roofs.csv": "id roof level style pitch plan_m2 area_m2 thickness_mm eave_mm low_mm high_mm material",
    "roof-edges.csv": "id roof level type facet1 facet2 x1_mm y1_mm z1_mm x2_mm y2_mm z2_mm length_mm",
}
EPS = 1e-5
SIDES = ("west", "east", "south", "north")


@dataclass(frozen=True)
class Plane:
    """Signed slope on one horizontal axis. All rises are above wall-top datum."""

    name: str
    axis: int
    edge: float
    slope: float
    rise: float = 0

    def at(self, xy):
        return self.rise + self.slope * (xy[self.axis] - self.edge)


def pair(bounds, axis, slope):
    return [
        Plane(
            SIDES[2 * axis + i], axis, bounds[axis + 2 * i], slope if i == 0 else -slope
        )
        for i in (0, 1)
    ]


def intersection(plan, slope):
    """Recover both full-length rectangular wings of an orthogonal L or T."""
    strips = []
    axes = [sorted({p[i] for p in plan.exterior.coords}) for i in (0, 1)]
    require(
        sorted(map(len, axes)) in ([3, 3], [3, 4]),
        "Intersecting roofs require an orthogonal L or T",
    )
    # The unique strip spanning the entire other coordinate is a gable wing.
    for axis, coords in enumerate(axes):
        found = []
        for low, high in pairwise(coords):
            bounds = list(plan.bounds)
            bounds[axis] = low
            bounds[axis + 2] = high
            wing = box(*bounds)
            if plan.covers(wing):
                found.append(wing)
        require(len(found) == 1, "Expected two perpendicular L or T wings")
        strips.append(found[0])
    require(plan.equals(strips[0].union(strips[1])), "Outline is not an L or T")
    exterior = []
    interior = []
    for axis, wing in enumerate(strips):
        for plane in pair(wing.bounds, axis, slope):
            if plane.edge in (plan.bounds[axis], plan.bounds[axis + 2]):
                exterior.append(plane)
            else:
                interior.append(plane)
    # Both inside eaves at each re-entrant corner form a valley (max).
    # Outside eaves cap the intersection (min), including the hip of an L.
    if len(exterior) == 2 and len(interior) == 2:
        return exterior + interior, lambda h: min(h[0], h[1], max(h[2], h[3]))
    require(len(exterior) == 1 and len(interior) == 3, "Unsupported wing arrangement")
    outer = exterior[0]
    main = next(p for p in interior if p.axis == outer.axis)
    stem = [p for p in interior if p.axis != outer.axis]
    return [outer, main, *stem], lambda h: min(h[0], max(h[1], min(h[2], h[3])))


def profile(plan, config):
    style = config["style"]
    pitch = number(config["pitch"], "pitch", 0.1, 24)
    slope = pitch / 12
    if style == "intersecting":
        return intersection(plan, slope)
    bounds = plan.bounds
    require(
        plan.equals(box(*bounds)),
        f"Use a rectangular level for {style} or intersecting for an L or T",
    )
    if style == "lean-to":
        high = config.get("high_side", "north")
        require(high in SIDES, "Choose a north, south, east or west high_side")
        index = SIDES.index(high)
        return [pair(bounds, index // 2, slope)[1 - index % 2]], min
    if style == "hip":
        return pair(bounds, 0, slope) + pair(bounds, 1, slope), min
    ridge = config.get("ridge_axis", "x")
    require(ridge in ("x", "y"), "Use x or y for ridge_axis")
    axis = 1 if ridge == "x" else 0
    planes = pair(bounds, axis, slope)
    if style == "gambrel":
        upper = number(config.get("upper_pitch", 4), "upper_pitch", 0.1, 24)
        require(
            upper + 1e-6 < pitch,
            "Gambrel upper_pitch must be less than the lower pitch",
        )
        fraction = number(
            config.get("break_fraction", 0.5), "break_fraction", 0.05, 0.95
        )
        run = (bounds[axis + 2] - bounds[axis]) * fraction / 2
        # The two projected lines change slope precisely at the break.
        planes.extend(
            Plane(p.name + "-upper", axis, p.edge, p.slope, run * (slope - upper / 12))
            for p in pair(bounds, axis, upper / 12)
        )
    return planes, min


def equality(a, b, bounds):
    """The line of equal roof heights, extended beyond the plan."""
    delta = [0, 0]
    delta[a.axis] += a.slope
    delta[b.axis] -= b.slope
    axis = 0 if abs(delta[0]) > abs(delta[1]) else 1
    center = [(bounds[i] + bounds[i + 2]) / 2 for i in (0, 1)]
    coords = []
    for k in (0, 2):
        point = center.copy()
        point[1 - axis] = bounds[k + 1 - axis] + (-1 if k == 0 else 1)
        point[axis] += (b.at(point) - a.at(point)) / delta[axis]
        coords.append(point)
    return LineString(coords)


def facets(plan, planes, select):
    """Partition by all candidate ridges, breaks, hips and valleys, then dissolve."""
    lines = [plan.boundary]
    for a, b in combinations(planes, 2):
        lines.append(equality(a, b, plan.bounds))
    groups = defaultdict(list)
    # Snap numerical noise at coincident ridges before building loops.
    for cell in polygonize(union_all(lines, grid_size=1e-7)):
        point = cell.representative_point()
        if not plan.covers(point):
            continue
        heights = [plane.at(point.coords[0]) for plane in planes]
        groups[heights.index(select(heights))].append(cell)
    for i in sorted(groups):
        merged = union_all(groups[i]).simplify(1e-6)
        for part in sorted(get_parts(merged), key=lambda p: p.bounds):
            require(
                part.is_valid and not part.interiors and part.area > EPS,
                "Degenerate roof patch. Check wing dimensions and pitch.",
            )
            # Precision snapping can leave points inside a straight seam.
            ring = list(part.exterior.coords)[:-1]
            corners = [
                b
                for a, b, c in zip(ring[-1:] + ring, ring, ring[1:] + ring[:1])
                if abs((a[0] - b[0]) * (c[1] - b[1]) - (a[1] - b[1]) * (c[0] - b[0]))
                >= 1e-6 * dist(a, c)
            ]
            require(len(corners) >= 3, "Degenerate edge at roof intersection")
            part = Polygon(corners)
            yield planes[i], orient(part)


def closure(model, level, config, rise):
    """End profiles extrude perpendicular to the wall. Fit the high wall between them."""
    eave = level.z + level.height
    t = level.wall
    style = config["style"]
    for j, (a, b) in enumerate(pairwise(level.outline + level.outline[:1]), 1):
        length = dist(a, b)
        u, v = (b[0] - a[0]) / length, (b[1] - a[1]) / length

        def point(run, inside=0, a=a, u=u, v=v):
            return (a[0] + u * run - v * inside, a[1] + v * run + u * inside)

        h0, h1, hmid = (rise(p) for p in (a, b, point(length / 2)))
        if max(h0, h1, hmid) < EPS:
            continue
        if min(h0, h1) > EPS:
            # The lean-to high side slopes down through its thickness.
            require(style == "lean-to" and length > 2 * t, "Invalid high wall")
            outside = point(t)
            inside = point(t, t)
            profile = [
                (*outside, eave),
                (*inside, eave),
                (*inside, eave + rise(inside)),
                (*outside, eave + h0),
            ]
            vector = (u * (length - 2 * t), v * (length - 2 * t), 0)
        else:
            runs = [0, length]
            if style != "lean-to":
                runs.insert(1, length / 2)
            if style == "gambrel":
                lower = length * config.get("break_fraction", 0.5) / 2
                runs.extend((lower, length - lower))
            if style == "intersecting":
                require(
                    abs(hmid - length * config["pitch"] / 24) < EPS,
                    "Wing too short for its gable end",
                )
            profile = [(*a, eave), (*b, eave)]
            for run in sorted(runs, reverse=True):
                p = point(run)
                h = rise(p)
                require(
                    abs(h - rise(point(run, t))) < EPS,
                    "Provide enough wing length for the end wall below the roof",
                )
                if h > EPS:
                    profile.append((*p, eave + h))
            vector = (-v * t, u * t, 0)
        model.add(
            Element(
                f"{config['id']}-end-{j}",
                "roof-infill",
                level.id,
                config.get("infill_material", "cladding"),
                tuple(profile),
                vector,
                {"roof": config["id"], "style": style, "wall": f"{level.id}-w{j}"},
            )
        )


def edges(config, faces, plan, base):
    """Split edges at T junctions and count each physical seam once."""
    groups = defaultdict(list)
    vertices = {xy for _, _, shape in faces for xy in shape.exterior.coords}
    for uid, plane, shape in faces:
        for a, b in pairwise(shape.exterior.coords):
            segment = LineString([a, b])
            points = sorted(
                (p for p in vertices if segment.distance(Point(p)) < EPS),
                key=lambda p: dist(a, p),
            )
            # CCW boundaries have the patch interior to their left.
            inward = (a[1] - b[1], b[0] - a[0])
            for start, end in pairwise(points):
                groups[tuple(sorted((start, end)))].append((uid, plane, inward))
    for i, ((start, end), hosts) in enumerate(sorted(groups.items()), 1):
        uid, plane, inward = hosts[0]
        first = (*start, base + plane.at(start))
        last = (*end, base + plane.at(end))
        other = ""
        if len(hosts) == 1:
            mid = LineString([start, end]).interpolate(0.5, normalized=True)
            require(plan.boundary.distance(mid) < EPS, "Unpaired seam in roof")
            if abs(first[2] - last[2]) > EPS:
                kind = "rake"
            elif config["style"] == "lean-to" and plane.at(start) > EPS:
                kind = "high-edge"
            else:
                kind = "eave"
        else:
            require(len(hosts) == 2, "Unexpected roof edge incidence")
            other, adjacent, _ = hosts[1]
            require(
                all(abs(plane.at(q) - adjacent.at(q)) < EPS for q in (start, end)),
                "Roof surfaces disagree at seam",
            )
            if plane.axis == adjacent.axis:
                kind = "ridge" if plane.slope * adjacent.slope < 0 else "break"
            else:
                # Each facet rises away from a valley and falls away from a hip.
                kind = "valley" if plane.slope * inward[plane.axis] > 0 else "hip"
        values = (
            f"{config['id']}-edge-{i:02}",
            config["id"],
            config["level"],
            kind,
            uid,
            other,
            *first,
            *last,
            dist(first, last),
        )
        yield dict(zip(HEADERS["roof-edges.csv"].split(), values, strict=True))


def populate(model: Model):
    rows = model.tables["roofs.csv"] = []
    model.tables["roof-edges.csv"] = []
    entries = model.data.get("roofs", [])
    require(
        isinstance(entries, list) and len(entries) <= 1,
        "Use one full-cover roof on the top level",
    )
    if not entries:
        return
    config = entries[0]
    extras = {
        "gable": "ridge_axis",
        "hip": "",
        "lean-to": "high_side",
        "gambrel": "ridge_axis upper_pitch break_fraction",
        "intersecting": "",
    }
    require(isinstance(config, dict), "Use [[roofs]] for the roof settings")
    style = config.get("style")
    require(isinstance(style, str) and style in extras, "Unknown roof style")
    fields(
        config,
        "id level style pitch",
        "thickness_mm overhang_mm material infill_material " + extras[style],
    )
    roof = ident(config["id"])
    level_id = ident(config["level"])
    require(level_id in model.levels, f"Unknown roof level {level_id}")
    level = model.levels[level_id]
    require(
        level.z == max(l.z for l in model.levels.values()),
        "Place the roof on the highest level",
    )
    material = ident(config.get("material", "roofing"))
    ident(config.get("infill_material", "cladding"))
    thickness = number(config.get("thickness_mm", 100), "roof thickness", 1, 1000)
    overhang = number(config.get("overhang_mm", 0), "overhang_mm", 0, 5000)
    eave = level.z + level.height
    planes, select = profile(level.polygon, config)
    plan = (
        level.polygon.buffer(overhang, join_style="mitre")
        if overhang
        else level.polygon
    )
    area = 0
    faces = []
    counts = defaultdict(int)
    for plane, shape in facets(plan, planes, select):
        counts[plane.name] += 1
        suffix = f"-{counts[plane.name]}" if counts[plane.name] > 1 else ""
        uid = f"{roof}-{plane.name}{suffix}"
        bottom = tuple(
            (x, y, eave + plane.at((x, y))) for x, y in list(shape.exterior.coords)[:-1]
        )
        props = {
            "roof": roof,
            "style": style,
            "pitch": round(abs(plane.slope) * 12, 10),
            "plan_m2": shape.area / 1e6,
            "area_m2": shape.area * hypot(1, plane.slope) / 1e6,
            "thickness_mm": thickness,
        }
        piece = model.add(
            Element(uid, "roof", level.id, material, bottom, (0, 0, thickness), props)
        )
        rows.append(
            {
                "id": uid,
                "roof": roof,
                "level": level.id,
                "style": style,
                "pitch": props["pitch"],
                "plan_m2": props["plan_m2"],
                "area_m2": props["area_m2"],
                "thickness_mm": thickness,
                "eave_mm": eave,
                "low_mm": piece.bounds[2],
                "high_mm": piece.bounds[5],
                "material": material,
            }
        )
        faces.append((uid, plane, shape))
        area += shape.area
    require(
        abs(area - plan.area) < max(0.01, 1e-9 * plan.area), "Incomplete roof coverage"
    )
    model.tables["roof-edges.csv"] = list(edges(config, faces, plan, eave + thickness))
    closure(model, level, config, lambda xy: select([p.at(xy) for p in planes]))
