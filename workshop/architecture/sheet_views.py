"""True plane intersections and orthographic silhouettes, in model millimeters."""

from collections import defaultdict
from math import dist

from shapely import MultiPoint, Polygon, box, constrained_delaunay_triangles, union_all


def rings(points):
    return zip(points, points[1:] + points[:1])


def _cells(element):
    """Split concave bases in their dominant plane, preserving all 3D coordinates."""
    drop = max(range(3), key=lambda i: abs(element.area_vector[i]))
    vertices = {
        p[:drop] + p[drop + 1 :]: (p, q) for p, q in zip(element.bottom, element.top)
    }
    face = Polygon(list(vertices))
    if face.equals(face.convex_hull):
        yield element.bottom, element.top
    else:
        for triangle in constrained_delaunay_triangles(face).geoms:
            yield tuple(zip(*(vertices[xy] for xy in triangle.exterior.coords[:-1])))


def section(element, axis, coordinate):
    """Return the exact section of a planar extrusion at x or y = coordinate."""
    if not element.bounds[axis] <= coordinate <= element.bounds[axis + 3]:
        return Polygon()
    pieces = []
    for bottom, top in _cells(element):
        points = [(p[1 - axis], p[2]) for p in bottom + top if p[axis] == coordinate]
        for a, b in (*rings(bottom), *rings(top), *zip(bottom, top)):
            if (a[axis] - coordinate) * (b[axis] - coordinate) < 0:
                frac = (coordinate - a[axis]) / (b[axis] - a[axis])
                points.append(tuple(a[i] + frac * (b[i] - a[i]) for i in (1 - axis, 2)))
        hull = MultiPoint(points).convex_hull
        if hull.area > 1e-6:
            pieces.append(hull)
    return union_all(pieces, grid_size=1e-6)


def cuts(model):
    # Cut across the longer dimension. Bias away from exact wall and jamb planes.
    outline = min(model.levels.values(), key=lambda lev: lev.z).polygon
    a, b, c, d = outline.bounds
    axis = int(d - b >= c - a)
    origin = (a, b)[axis]
    width = (c - a, d - b)[axis]
    faces = [
        p[axis]
        for e in model.elements
        if e.role in ("wall", "partition")
        for p in e.points
    ]
    candidates = [origin + width * f for f in (0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65)]
    coord = next(
        (x for x in candidates if all(abs(p - x) > 0.01 for p in faces)),
        outline.representative_point().coords[0][axis],
    )
    result = [("A", axis, coord)]
    stairs = model.tables.get("stairs.csv", [])
    if stairs:
        row = stairs[0]
        axis = int(row["direction"] in ("east", "west"))
        coord = row[("x_mm", "y_mm")[axis]]
        if (axis, coord) != result[0][1:]:
            result.append(("B", axis, coord))
    return result


def _envelope(model):
    return [
        e for e in model.elements if not e.role.startswith(("electrical-", "plumbing-"))
    ]


def profile(model, cut):
    _, axis, coord = cut
    groups = defaultdict(list)
    for e in _envelope(model):
        poly = section(e, axis, coord)
        if not poly.is_empty:
            groups[e.role].append(poly)
    return [(role, union_all(polys, grid_size=1e-6)) for role, polys in groups.items()]


def endpoints(r):
    return (r["x1_mm"], r["y1_mm"]), (r["x2_mm"], r["y2_mm"])


def elevation(model, direction):
    # Positive depth is toward the observer. Merge coplanar pieces so the separate
    # solids above and below openings do not introduce artificial facade seams.
    axis, sign = {"South": (1, 1), "East": (0, 1), "North": (1, -1), "West": (0, -1)}[
        direction
    ]
    toward = sign * (1 - 2 * axis)
    groups = defaultdict(list)
    for e in _envelope(model):
        if e.role.startswith("stair-") or e.role in (
            "partition",
            "door",
            "overhead-door",
            "window",
        ):
            continue
        depth = max(toward * p[axis] for p in e.points)
        if e.role == "roof-infill" and e.vector[axis] == 0:
            # An end profile viewed edge-on lies behind its pitched roof planes.
            depth = toward * (e.bounds[axis] + e.bounds[axis + 3]) / 2

        def project(p):
            return sign * p[1 - axis], p[2]

        faces = [e.bottom, e.top]
        faces.extend(
            (a, b, d, c) for (a, b), (c, d) in zip(rings(e.bottom), rings(e.top))
        )
        for face in faces:
            coords = [project(p) for p in face]
            area2 = abs(
                sum(
                    x1 * y2 - x2 * y1
                    for (x1, y1), (x2, y2) in zip(coords, coords[1:] + coords[:1])
                )
            )
            if area2 <= 2e-6:
                continue
            poly = Polygon(coords)
            if poly.area > 1e-6:
                groups[depth, e.role].append(poly)

    partitions = {
        w["id"]
        for w in model.tables.get("walls.csv", [])
        if w["kind"] == "partition"
    }
    for row in model.tables.get("openings.csv", []):
        if row["wall"] in partitions:
            continue
        a, b = endpoints(row)
        u, v = sign * a[1 - axis], sign * b[1 - axis]
        if v <= u:  # CCW exterior wall, facing away or edge-on
            continue
        z = model.levels[row["level"]].z + row["sill_mm"]
        groups[toward * a[axis] + 0.001, row["kind"]].append(
            box(u, z, v, z + row["height_mm"])
        )
    return [
        (role, union_all(polys, grid_size=1e-6))
        for (_, role), polys in sorted(groups.items())
    ]


def opening(row, wall):
    """Return the gap and the jambs on the swing side of a directed host."""
    a, b = endpoints(row)
    size = dist(a, b)
    normal = ((a[1] - b[1]) / size, (b[0] - a[0]) / size)
    thickness = wall["thickness_mm"]
    bias = 0 if wall["kind"] == "exterior" else -thickness / 2

    def shift(p, offset):
        return tuple(x + (offset + bias) * n for x, n in zip(p, normal))

    right = row.get("swing") == "right"
    edge = 0 if right else thickness
    return (
        Polygon(
            [
                shift(a, -0.1),
                shift(b, -0.1),
                shift(b, thickness + 0.1),
                shift(a, thickness + 0.1),
            ]
        ),
        shift(a, edge),
        shift(b, edge),
        tuple(-x for x in normal) if right else normal,
    )
