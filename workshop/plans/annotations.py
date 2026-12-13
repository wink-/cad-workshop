"""Positions shared by model-space DXF and the plotted drawing."""

from dataclasses import dataclass
from pathlib import Path

import reportlab
from reportlab.pdfbase.pdfmetrics import registerFont, stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from shapely import LineString, Point, box, union_all

from .model import Dimension, check, move

PT = 72 / 25.4
for name, file in (("Vera", "Vera.ttf"), ("VeraBold", "VeraBd.ttf")):
    registerFont(TTFont(name, str(Path(reportlab.__file__).parent / "fonts" / file)))


@dataclass
class Annotations:
    dimensions: list
    tags: dict
    bounds: tuple
    omitted: list
    labels: list


def room_lines(plan, room):
    result = [room.name, plan.area(room.polygon.area)]
    if room.polygon.equals(room.polygon.envelope):
        x, y, u, v = room.polygon.bounds
        result.append(plan.length(u - x) + " × " + plan.length(v - y))
    return result


def room_label(plan, room, keep_out):
    """Fit readable labels in clear space. Drop secondary rows on small plots."""
    s = plan.scale
    lines = room_lines(plan, room)
    clear = room.polygon.difference(keep_out)
    check(not clear.is_empty, f"No label space in {room.name}")
    preferred = room.at
    candidates = [preferred, tuple(clear.representative_point().coords[0])]
    # Try small shifts near the user's anchor before dropping data from the plan view.
    for step in (1.5, 3, 5, 8, 12):
        candidates.extend(
            move(preferred, d, step * s) for d in ((1, 0), (-1, 0), (0, 1), (0, -1))
        )
    sizes = [("VeraBold", 10), ("VeraBold", 8), ("Vera", 7)]
    for count in range(len(lines), 0, -1):
        for x, y in candidates:
            for i, line in enumerate(lines[:count]):
                half_width = (stringWidth(line, *sizes[i]) / PT / 2 + 0.55) * s
                pos = y + (3 - 4 * i if count > 1 else 0) * s
                if not clear.covers(
                    box(x - half_width, pos - 2 * s, x + half_width, pos + 2 * s)
                ):
                    break
            else:
                return (x, y), lines[:count]
    raise ValueError(
        f"Label for {room.name} cannot fit. Move the label, shorten it or enlarge the drawing."
    )


def annotations(plan):
    """Dimension all four outer runs where sufficient paper space is available."""
    s = plan.scale
    x0, y0, x1, y1 = plan.bounds
    cuts = {k: [] for k in ("south", "north", "east", "west")}
    tags = {}
    limits = [x0, y0, x1, y1]
    for o in plan.openings:
        c = o.cut.centroid
        x, y = c.x, c.y
        w = o.wall
        # Positive normal is left of a person walking the wall's baseline.
        sign = -1 if o.swing == "left" else 1
        for direction in (1, -1):
            p = move((x, y), w.left, direction * (w.thickness / 2 + 1))
            if not plan.envelope.covers(Point(p)):
                if not o.hinge or sign == direction:
                    sign = direction
                break
        tags[o.id] = move((x, y), w.left, sign * (w.thickness / 2 + 4.2 * s))
        a, b, u, v = o.cut.bounds
        if w.along[0]:
            if abs(b - y0) < 0.001:
                cuts["south"] += [a, u]
            if abs(v - y1) < 0.001:
                cuts["north"] += [a, u]
        else:
            if abs(a - x0) < 0.001:
                cuts["west"] += [b, v]
            if abs(u - x1) < 0.001:
                cuts["east"] += [b, v]
        if o.hinge:
            a, b, u, v = o.sector.bounds
            limits = [
                min(limits[0], a),
                min(limits[1], b),
                max(limits[2], u),
                max(limits[3], v),
            ]

    dims = []
    omitted = []
    for key, axis, lo, hi, face, edge, sign in (
        ("north", "x", x0, x1, y1, limits[3], 1),
        ("west", "y", y0, y1, x0, limits[0], -1),
        ("south", "x", x0, x1, y0, limits[1], -1),
        ("east", "y", y0, y1, x1, limits[2], 1),
    ):

        def pt(x):
            return (x, face) if axis == "x" else (face, x)

        at = edge + sign * 11 * s
        if cuts[key]:
            points = [lo] + sorted(cuts[key]) + [hi]
            chain = [
                Dimension(axis, pt(a), pt(b), at) for a, b in zip(points, points[1:])
            ]
            if all(
                d.length / s >= stringWidth(plan.length(d.length), "Vera", 7) / PT + 1.5
                for d in chain
            ):
                dims.extend(chain)
                at += sign * 8 * s
            else:
                omitted.append(key)
        if key in ("north", "west"):
            dims.append(Dimension(axis, pt(lo), pt(hi), at))
    dims.extend(plan.dimensions)
    for d in dims:
        check(
            d.length / s >= stringWidth(plan.length(d.length), "Vera", 7) / PT + 1.5,
            "Dimension text cannot fit. Use a larger drawing scale or a longer dimension.",
        )
    points = [(limits[0], limits[1]), (limits[2], limits[3])]
    for dim in dims:
        points.extend([dim.start, dim.end, *dim.line])
    points.extend(tags.values())
    xs, ys = zip(*points)
    obstacles = [o.sector for o in plan.openings if o.hinge]
    obstacles.extend(
        box(x - 4 * s, y - 2.2 * s, x + 4 * s, y + 2.2 * s) for x, y in tags.values()
    )
    obstacles.extend(LineString(d.line).buffer(3.5 * s) for d in plan.dimensions)
    keep_out = union_all(obstacles)
    labels = [room_label(plan, r, keep_out) for r in plan.rooms]
    return Annotations(
        dims, tags, (min(xs), min(ys), max(xs), max(ys)), omitted, labels
    )
