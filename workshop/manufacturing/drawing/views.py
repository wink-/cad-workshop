"""Dimensioned model views, including the real material cut through H01."""

import itertools
from math import atan2, cos, degrees, radians, sin

from reportlab.pdfbase.pdfmetrics import stringWidth
from shapely import Point, box

from ...parts.catalog import require
from .model import fmt, outline, polar, section
from .plot import BLUE, INK, MID, PT, RUST, TEAL

CENTER = (5, 1.2, 1, 0.9)


def arrow(q, tip, angle, color=INK):
    for offset in (-17, 17):
        q.line(tip, polar(tip, 2.6, angle + offset), color, 0.32)


def dimension(q, s, a, b, at, label, length, vertical=False):
    axis = int(vertical)
    line_start, line_end = sorted((a[axis], b[axis]))
    sign = 1 if at > max(a[1 - axis], b[1 - axis]) else -1

    def xy(u, v):
        return (v, u) if vertical else (u, v)

    for point in (a, b):
        u, v = point[axis], point[1 - axis]
        q.line(xy(u, v + sign), xy(u, at + sign * 1.9), MID, 0.15)
    first, second = xy(line_start, at), xy(line_end, at)
    q.line(first, second, INK, 0.19, length=length * s.factor)
    small = line_end - line_start < 7
    for pt, direction in ((first, 1), (second, -1)):
        dx = direction * (-1 if small else 1)
        arrow(q, pt, axis * 90 + (0 if dx == 1 else 180))
        if small:
            q.line(pt, polar(pt, 4.6, axis * 90 + (0 if dx == 1 else 180)), INK, 0.19)
    mid = (line_start + line_end) / 2
    q.text(*xy(mid, at + 4.1 * sign), label, 8.5, INK, True, "middle", vertical)
    q.dimensions.append((a, b, first, label, 90 * axis, length))


def leader(q, anchor, end, notes):
    angle = degrees(atan2(end[1] - anchor[1], end[0] - anchor[0]))
    q.leaders.append((anchor, end, notes))
    q.line(anchor, end, TEAL, 0.23)
    arrow(q, anchor, angle, TEAL)
    q.line(end, (end[0] + 4, end[1]), TEAL, 0.23)
    for i, line in enumerate(notes):
        q.text(
            end[0] + 5,
            end[1] - i * 5,
            line,
            8 if i == 0 else 7.5,
            TEAL if i == 0 else MID,
            i == 0,
            limit=q.right - end[0] - 9,
        )


def cross(q, x, y, r):
    for i, j in ((0, 1), (1, 0)):
        length = r + 1.7
        q.line(
            (x - i * length, y - j * length),
            (x + i * length, y + j * length),
            BLUE,
            0.15,
            CENTER,
        )


def tag(q, i, hole, holes, cut_y, angle):
    """Avoid the section axis, adjacent bores and already placed text."""
    x, y, r = hole
    value = f"H{i:02}"
    half = stringWidth(value, "VeraBold", 7.4) / (2 * PT) + 0.6
    for t in (angle, -angle, 90, -90, 45, 135, -45, -135, 0, 180):
        margin = abs(cos(radians(t))) * half + abs(sin(radians(t))) * 2
        u, v = polar((x, y), r + margin + 2.2, t)
        target = box(u - half, v - 2, u + half, v + 2)
        if abs(v - cut_y) < 3 or any(target.intersects(rect) for rect, _ in q.boxes):
            continue
        if any(target.distance(Point(a, b)) < radius + 1 for a, b, radius in holes):
            continue
        if any(target.intersects(ink) for ink in q.strokes):
            continue
        q.text(u, v, value, 7.4, BLUE, True, "middle")
        q.hole_labels.append((value, (u, v)))
        return True
    return False


def draw_section(q, p, s, spans, cut):
    k = s.factor
    x0 = q.center[0]
    bottom = 59
    top = bottom + p.height * k
    q.section_base = bottom
    q.text(16, top + 13, "02    /    SECTION  A-A", 10, INK, True)
    q.text(
        q.right - 9,
        top + 13,
        f"Y = {fmt(cut)} mm    /    looking +Y",
        8,
        MID,
        False,
        "right",
    )
    for a, b in spans:
        left, right = x0 + a * k, x0 + b * k
        # Clip 45-degree hatching to each separate material interval.
        start = left - (top - bottom) + 1.5
        while start < right - 0.1:
            low, high = max(0, left - start), min(top - bottom, right - start)
            if high > low + 0.05:
                first, last = (start + low, bottom + low), (start + high, bottom + high)
                q.line(first, last, "#699A99", 0.17)
                q.hatches.append((first, last))
            start += 2.4
        for y in (top, bottom):
            q.line((left, y), (right, y), INK, 0.39, length=(b - a) * k)
        for x in (left, right):
            q.line((x, bottom), (x, top), INK, 0.39, length=p.height * k)
    for (_, a), (b, _) in itertools.pairwise(spans):
        x = x0 + (a + b) * k / 2
        q.line((x, bottom - 3), (x, top + 3), BLUE, 0.15, CENTER)
    edge = x0 + spans[-1][1] * k
    dimension(
        q,
        s,
        (edge, bottom),
        (edge, top),
        edge + 14,
        f"{fmt(p.height)} ±{fmt(s.general_tolerance_mm)}",
        p.height,
        True,
    )


def views(q, p, s):
    k = s.factor
    q.right = q.w - 128
    q.dimensions = []
    q.leaders = []
    q.hole_labels = []
    q.hatches = []
    q.center = ((q.right - 8) / 2, (q.h - 56 + 87 + p.height * k) / 2)
    cx, cy = q.center

    def paper(point):
        return cx + k * point[0], cy + k * point[1]

    x0, y0 = paper((-p.width / 2, -p.depth / 2))
    x1, y1 = paper((p.width / 2, p.depth / 2))
    require(
        min(y1 - y0, x1 - x0) >= 9
        and p.height * k >= 0.65
        and min(h.diameter * k for h in p.holes) >= 0.7,
        "Features too small to read. Use a larger scale or larger paper.",
    )
    q.text(16, q.h - 18, "01    /    TOP VIEW", 10, INK, True)
    q.text(
        q.right - 9,
        q.h - 18,
        "+X right    /    +Y up    /    origin at blank center",
        8,
        MID,
        False,
        "right",
    )
    q.line((16, q.h - 24), (q.right - 9, q.h - 24), "#BCD0D2", 0.19)
    lines, arcs = outline(p)
    for a, b in lines:
        q.line(paper(a), paper(b), INK, 0.4)
    for c, r, start, end in arcs:
        q.arc(paper(c), k * r, start, end)
    if p.part == "flange":
        q.arc((cx, cy), k * p.dims["bolt_circle_mm"] / 2, 0, 360, MID, 0.17, CENTER)
    if p.part in ("plate", "coupon"):
        cross(q, cx, cy, 3)
    holes = []
    for hole in p.holes:
        a = paper((hole.x, hole.y))
        radius = k * hole.diameter / 2
        q.arc(a, radius, color=INK, lw=0.35)
        cross(q, *a, radius)
        holes.append((*a, radius))
    cut, spans = section(p)
    sy = cy + k * cut
    q.line((x0 - 7, sy), (x1 + 7, sy), RUST, 0.21, (7, 1.4, 1, 1.4))
    for x in (x0 - 7, x1 + 7):
        q.line((x, sy - 5), (x, sy), RUST, 0.35)
        arrow(q, (x, sy), -90, RUST)
        q.text(x, sy + 3.3, "A", 8, RUST, True, "middle")
    tol = fmt(s.general_tolerance_mm)
    if p.part == "plate":
        r = p.dims["corner_mm"] * k
        left, bottom, _ = holes[0]
        right, top, _ = holes[-1]
        dimension(
            q,
            s,
            (left, top),
            (right, top),
            y1 + 12,
            f"{fmt(p.dims['pitch_x_mm'])} REF",
            p.dims["pitch_x_mm"],
        )
        dimension(
            q,
            s,
            (left, bottom),
            (left, top),
            x0 - 14,
            f"{fmt(p.dims['pitch_y_mm'])} REF",
            p.dims["pitch_y_mm"],
            True,
        )
        leader(
            q,
            polar((x1 - r, y1 - r), r, 45),
            (x1 + 7, y1 + 6),
            [f"4× R{fmt(p.dims['corner_mm'])} ±{tol}"],
        )
    if p.part in ("spacer", "flange"):
        dimension(q, s, (x0, cy), (x1, cy), y1 + 14, f"Ø{fmt(p.width)} ±{tol}", p.width)
    else:
        gap = 26 if p.part == "plate" else 14
        label = (
            f"{fmt(p.width)} REF" if p.part == "standoff" else f"{fmt(p.width)} ±{tol}"
        )
        radius = p.dims.get("corner_mm", 0) * k
        clip = p.dims.get("pitch_mm", 0) * k / 4
        flat = (x1 - x0) / 4 if p.part == "standoff" else 0
        tangent = cy if p.part == "standoff" else y1 - radius
        dimension(
            q,
            s,
            (x0, tangent - clip),
            (x1, tangent),
            y1 + gap,
            label,
            p.width,
        )
        dimension(
            q,
            s,
            (x0 + radius + flat, y0),
            (x0 + radius + flat + clip, y1),
            x0 - gap - 1,
            f"{fmt(p.depth)} ±{tol}",
            p.depth,
            True,
        )
    h = {"plate": 1, "flange": 1, "coupon": 4}.get(p.part, 0)
    x, y, r = holes[h]
    note = f"{len(holes) - (p.part == 'flange')}× Ø{fmt(p.holes[h].diameter)} ±{fmt(p.tolerance)}"
    notes = [note, "THRU   /   " + p.hardware.id]
    if p.part == "flange":
        notes += [f"PCD {fmt(p.dims['bolt_circle_mm'])} REF"]
    if p.part == "coupon":
        notes = ["5× GAUGE THRU", "See bore schedule"]
    end = (x1 + 9, sy + 12)
    leader(q, polar((x, y), r, degrees(atan2(end[1] - y, end[0] - x))), end, notes)
    for i, hole in enumerate(holes, 1):
        angle = -90 if i > 2 and p.part == "plate" else 90
        if p.part == "flange":
            if i == 1:
                angle = -90
            else:
                angle = (i - 2) * 360 / p.dims["bolt_count"] + 180
                if p.dims["bolt_count"] > 12 and i != 2:
                    continue
        tag(q, i, hole, holes, sy, angle)
    draw_section(q, p, s, spans, cut)
