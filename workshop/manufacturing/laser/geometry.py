"""Nominal Z-extrusion outlines and exact line, quarter-arc and circular paths."""

import csv
import json
from dataclasses import dataclass
from itertools import combinations
from math import dist, hypot, isclose, pi, tan

from shapely import Point, Polygon

from ...parts.catalog import require
from ...review.delta import step_solid

EPS = 1e-7


def _corners(x0, y0, x1, y1):
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


@dataclass(frozen=True)
class Loop:
    """One point for a circle, four box corners for a fillet, or a plain polygon."""

    points: tuple
    radius: float = 0.0

    @property
    def circle(self):
        return len(self.points) == 1

    @property
    def bounds(self):
        if self.circle:
            ((x, y),) = self.points
            r = self.radius
            return x - r, y - r, x + r, y + r
        return Polygon(self.points).bounds

    @property
    def length(self):
        if self.circle:
            return 2 * pi * self.radius
        return Polygon(self.points).length - (8 - 2 * pi) * self.radius

    @property
    def area(self):
        if self.circle:
            return pi * self.radius**2
        return Polygon(self.points).area - (4 - pi) * self.radius**2

    def vertices(self):
        """DXF bulge belongs to the segment beginning at each tangent point."""
        if not self.radius:
            return [(x, y, 0.0) for x, y in self.points]
        a, b, c, d = self.bounds
        r = self.radius
        k = tan(pi / 8)
        return [
            (a + r, b, 0.0),
            (c - r, b, k),
            (c, b + r, 0.0),
            (c, d - r, k),
            (c - r, d, 0.0),
            (a + r, d, k),
            (a, d - r, 0.0),
            (a, b + r, k),
        ]

    def placed(self, turn, dx, dy):
        points = tuple(
            (dx - y, dy + x) if turn else (dx + x, dy + y) for x, y in self.points
        )
        return Loop(points, self.radius)

    def clearance(self, xy):
        if self.circle:
            return self.radius - dist(xy, self.points[0])
        if self.radius:
            # Signed distance to the rounded rectangle's inner box, plus fillet.
            a, b, c, d = self.bounds
            x, y = xy
            u = max(a - x, x - c) + self.radius
            v = max(b - y, y - d) + self.radius
            return self.radius - (hypot(max(u, 0.0), max(v, 0.0)) + min(max(u, v), 0.0))
        poly = Polygon(self.points)
        p = Point(xy)
        return poly.exterior.distance(p) if poly.contains(p) else -1.0

    def offset(self, delta):
        if self.circle:
            require(self.radius + delta > EPS, "Kerf consumes a circular contour")
            return Loop(self.points, self.radius + delta)
        if self.radius:
            a, b, c, d = self.bounds
            return Loop(
                _corners(a - delta, b - delta, c + delta, d + delta),
                self.radius + delta,
            )
        return Loop(_mitre(self.points, delta))


def _directions(points):
    for a, b in zip(points, points[1:] + points[:1], strict=True):
        length = dist(a, b)
        require(length > EPS, "Collapsed contour edge")
        yield (b[0] - a[0]) / length, (b[1] - a[1]) / length


def _mitre(points, delta):
    """Intersect adjacent right-shifted edges of a CCW loop without healing notches."""
    old = Polygon(points)
    require(
        old.is_valid and old.exterior.is_ccw,
        "Expected a simple counterclockwise outline",
    )
    edges = list(_directions(points))
    result = []
    for i, (x, y) in enumerate(points):
        ux, uy = edges[i - 1]
        vx, vy = edges[i]
        denominator = 1 + ux * vx + uy * vy
        require(denominator > 1e-10, "Kerf offset is unstable at an acute tip")
        result.append(
            (x + delta * (uy + vy) / denominator, y - delta * (ux + vx) / denominator)
        )
    shifted = Polygon(result)
    require(
        shifted.is_valid and shifted.contains(old),
        "Kerf offset changes outline topology",
    )
    for (a, b), (u, v) in zip(edges, _directions(result), strict=True):
        require(a * u + b * v > 1 - EPS, "Kerf reverses a short edge or closes a notch")
    require(
        isclose(old.exterior.distance(shifted.exterior), delta, abs_tol=EPS),
        "Nonuniform kerf clearance",
    )
    return tuple(result)


@dataclass(frozen=True)
class Pattern:
    outside: Loop
    holes: tuple[Loop, ...]
    thickness: float

    @property
    def area(self):
        return self.outside.area - sum(h.area for h in self.holes)

    @property
    def paths(self):
        return (*self.holes, self.outside)

    def compensate(self, kerf, web):
        # Web is measured in the retained part, before beam offsets.
        for h in self.holes:
            gap = self.outside.clearance(h.points[0]) - h.radius
            require(
                gap + EPS >= web, "Insufficient web between a hole and the outside edge"
            )
        for a, b in combinations(self.holes, 2):
            gap = dist(a.points[0], b.points[0]) - a.radius - b.radius
            require(gap + EPS >= web, "Insufficient web between holes")
        x0, y0, x1, y1 = self.outside.bounds
        require(
            min(x1 - x0, y1 - y0) + EPS >= web, "Outside width is below the minimum web"
        )
        if not self.outside.radius:
            core = Polygon(self.outside.points).buffer(-web / 2 + EPS)
            require(
                not core.is_empty and core.geom_type == "Polygon",
                "Thin or disconnected outline neck",
            )
            # The entire beam occupies a full kerf outside the finished perimeter.
            # Check the far side as well to reject a slit the swept cuts would close.
            self.outside.offset(kerf)
        return Pattern(
            self.outside.offset(kerf / 2),
            tuple(h.offset(-kerf / 2) for h in self.holes),
            self.thickness,
        )


def _circle(wire):
    edges = wire.edges()
    require(
        len(edges) == 1 and edges[0].geom_type.name == "CIRCLE",
        "Expected a circular through hole",
    )
    edge = edges[0]
    require(
        isclose(edge.length, 2 * pi * edge.radius, abs_tol=EPS), "Incomplete circle"
    )
    return Loop((tuple(edge.arc_center)[:2],), edge.radius)


def _outer(wire):
    edges = wire.order_edges()
    if len(edges) == 1:
        return _circle(wire)
    lines = [e for e in edges if e.geom_type.name == "LINE"]
    if len(lines) == len(edges):
        points = tuple(tuple(e.position_at(0))[:2] for e in edges)
        poly = Polygon(points)
        require(
            poly.is_valid
            and poly.area > EPS
            and all(
                dist(tuple(e.position_at(1))[:2], points[(i + 1) % len(points)]) < EPS
                for i, e in enumerate(edges)
            ),
            "Open or self-crossing STEP outline",
        )
        return Loop(points if poly.exterior.is_ccw else points[::-1])
    arcs = [e for e in edges if e.geom_type.name == "CIRCLE"]
    require(
        len(lines) == len(arcs) == 4 and len(edges) == 8,
        "Unsupported outline. Use a polygon, round disc or rounded plate.",
    )
    r = arcs[0].radius
    bounds = wire.bounding_box()
    a, b, c, d = bounds.min.X, bounds.min.Y, bounds.max.X, bounds.max.Y
    expected = _corners(a + r, b + r, c - r, d - r)
    require(
        2 * r < min(c - a, d - b)
        and all(
            isclose(e.radius, r, abs_tol=EPS)
            and isclose(e.length, r * pi / 2, abs_tol=EPS)
            for e in arcs
        )
        and all(
            min(dist(center, tuple(e.arc_center)[:2]) for e in arcs) < EPS
            for center in expected
        ),
        "Unsupported rounded plate geometry",
    )
    return Loop(_corners(a, b, c, d), r)


def _order_holes(source, wires):
    """Cross-check STEP circles against the checked target order, never mesh corrections."""
    pending = [_circle(w) for w in wires]
    bores, checks = source / "bores.csv", source / "checks.json"
    require(
        not bores.is_symlink() and not checks.is_symlink(),
        "Expected local CAD schedules",
    )
    if bores.is_file():
        with bores.open(encoding="utf8", newline="") as stream:
            targets = [
                (float(row["x_mm"]), float(row["y_mm"]), float(row["target_mm"]))
                for row in csv.DictReader(stream)
            ]
    else:
        require(checks.is_file(), "Missing profile checks")
        targets = json.loads(checks.read_text(encoding="utf8")).get("holes_mm")
    require(
        isinstance(targets, list) and len(targets) == len(pending),
        "STEP hole count differs from the CAD schedule",
    )
    ordered = []
    for x, y, d in targets:
        hole = min(pending, key=lambda h: dist((x, y), h.points[0]))
        # Catalog center coordinates in bores.csv are rounded to six decimals.
        require(
            dist((x, y), hole.points[0]) < 1e-6 and abs(2 * hole.radius - d) < EPS,
            "STEP hole disagrees with the nominal CAD schedule",
        )
        ordered.append(hole)
        pending.remove(hole)
    return tuple(ordered)


def read(source):
    """STEP retains the nominal bore targets independently of printer calibration."""
    path = source / "model.step"
    require(
        path.is_file() and not path.is_symlink(), "Expected the validated nominal STEP"
    )
    solid = step_solid(path.read_bytes())
    caps = []
    for face in solid.faces():
        kind = face.geom_type.name
        if face.bounding_box().size.Z < EPS and kind == "PLANE":
            caps.append(face)
            continue
        # Equal cap areas and volume alone would also allow a sheared prism.
        require(
            (kind == "PLANE" and abs(face.normal_at().Z) < EPS)
            or (
                kind == "CYLINDER"
                and face.axis_of_rotation is not None
                and hypot(*tuple(face.axis_of_rotation.direction)[:2]) < EPS
            ),
            "Only vertical walls and through bores are supported",
        )
    require(len(caps) == 2, "Expected a simple flat extrusion with two planar faces")
    bottom, top = sorted(caps, key=lambda f: f.center().Z)
    thickness = top.center().Z - bottom.center().Z
    require(
        abs(bottom.center().Z) < EPS and thickness > EPS,
        "Expected a flat part resting at Z = 0",
    )
    outside = _outer(top.outer_wire())
    holes = _order_holes(source, top.inner_wires())
    result = Pattern(outside, holes, thickness)
    require(
        isclose(top.outer_wire().length, outside.length, rel_tol=1e-7, abs_tol=1e-6)
        and all(isclose(f.area, result.area, rel_tol=1e-7, abs_tol=1e-6) for f in caps)
        and isclose(solid.volume, result.area * thickness, rel_tol=1e-7, abs_tol=1e-5),
        "Nominal geometry does not match the STEP extrusion",
    )
    return result
