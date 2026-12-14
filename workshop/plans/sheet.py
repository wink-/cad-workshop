"""One paper-space drawing for vector PDF and SVG. No raster steps or fit-to-page transforms."""

from functools import lru_cache
import math
from xml.sax.saxutils import escape

from reportlab.graphics import shapes as g
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .annotations import PT
from .model import PAPERS, check

INK = "#152F39"
TEAL = "#006D68"
MID = "#466473"
RULE = "#BDCED0"
PALE = "#E4F3F0"
WHITE = "#FFFFFF"
GLASS = "#007FA0"


@lru_cache(maxsize=64)
def _color(value):
    return HexColor(value)


class Pen:
    """Small drawing vocabulary using physical mm, with type sizes in points."""

    def __init__(self, w, h):
        self.drawing = g.Drawing(w * PT, h * PT)

    def line(self, a, b, color=INK, width=0.18):
        self.drawing.add(
            g.Line(
                *(n * PT for n in (*a, *b)),
                strokeColor=_color(color),
                strokeWidth=width * PT,
            )
        )

    def rect(self, x, y, w, h, fill=None, edge=None, width=0.18):
        self.drawing.add(
            g.Rect(
                x * PT,
                y * PT,
                w * PT,
                h * PT,
                fillColor=_color(fill) if fill else None,
                strokeColor=_color(edge) if edge else None,
                strokeWidth=width * PT,
            )
        )

    def polygon(self, points, color):
        self.drawing.add(
            g.Polygon(
                [n * PT for p in points for n in p],
                strokeColor=None,
                fillColor=_color(color),
            )
        )

    def text(
        self,
        x,
        y,
        txt,
        size=8,
        color=INK,
        bold=False,
        anchor="start",
        vertical=False,
        max_width=None,
    ):
        font = "VeraBold" if bold else "Vera"
        if max_width:
            size = min(size, max_width * PT / stringWidth(txt, font, 1))
            check(
                size >= 5.5,
                f"Label {txt!r} is too wide for this sheet. Shorten it or use a larger drawing scale.",
            )
        node = g.String(
            0,
            0,
            txt,
            fontName=font,
            fontSize=size,
            textAnchor=anchor,
            fillColor=_color(color),
        )
        group = g.Group(node)
        group.translate(x * PT, y * PT)
        if vertical:
            group.rotate(90)
        self.drawing.add(group)

    def arc(self, pivot, start, radius):
        t = math.radians(start)
        x, y = pivot
        dx, dy = radius * math.cos(t), radius * math.sin(t)
        k = 4 * (math.sqrt(2) - 1) / 3
        path = g.Path(strokeColor=_color(TEAL), strokeWidth=PT * 0.22, fillColor=None)
        path.moveTo((x + dx) * PT, (y + dy) * PT)
        path.curveTo(
            *[
                n * PT
                for n in (
                    x + dx - k * dy,
                    y + dy + k * dx,
                    x - dy + k * dx,
                    y + dx + k * dy,
                    x - dy,
                    y + dx,
                )
            ]
        )
        self.drawing.add(path)


class CanvasPen:
    """Direct-to-canvas drawing vocabulary using physical mm, with type sizes in points."""

    def __init__(self, canvas, w, h):
        self.canvas = canvas
        self.w = w
        self.h = h
        canvas.setPageSize((w * PT, h * PT))
        self._stroke = None
        self._fill = None
        self._width = None
        self._font = None

    def line(self, a, b, color=INK, width=0.18):
        c = self.canvas
        if self._stroke != color:
            c.setStrokeColor(_color(color))
            self._stroke = color
        lw = width * PT
        if self._width != lw:
            c.setLineWidth(lw)
            self._width = lw
        c.line(a[0] * PT, a[1] * PT, b[0] * PT, b[1] * PT)

    def rect(self, x, y, w, h, fill=None, edge=None, width=0.18):
        c = self.canvas
        if fill and self._fill != fill:
            c.setFillColor(_color(fill))
            self._fill = fill
        if edge:
            if self._stroke != edge:
                c.setStrokeColor(_color(edge))
                self._stroke = edge
            lw = width * PT
            if self._width != lw:
                c.setLineWidth(lw)
                self._width = lw
        c.rect(
            x * PT,
            y * PT,
            w * PT,
            h * PT,
            stroke=1 if edge else 0,
            fill=1 if fill else 0,
        )

    def polygon(self, points, color):
        pts = list(points)
        if not pts:
            return
        c = self.canvas
        if self._fill != color:
            c.setFillColor(_color(color))
            self._fill = color
        path = c.beginPath()
        x0, y0 = pts[0]
        path.moveTo(x0 * PT, y0 * PT)
        for px, py in pts[1:]:
            path.lineTo(px * PT, py * PT)
        path.close()
        c.drawPath(path, stroke=0, fill=1)

    def text(
        self,
        x,
        y,
        txt,
        size=8,
        color=INK,
        bold=False,
        anchor="start",
        vertical=False,
        max_width=None,
    ):
        font = "VeraBold" if bold else "Vera"
        if max_width:
            size = min(size, max_width * PT / stringWidth(txt, font, 1))
            check(
                size >= 5.5,
                f"Label {txt!r} is too wide for this sheet. Shorten it or use a larger drawing scale.",
            )
        c = self.canvas
        if anchor == "start":
            draw = c.drawString
        elif anchor == "middle":
            draw = c.drawCentredString
        elif anchor == "end":
            draw = c.drawRightString
        else:
            raise ValueError(f"bad value for textAnchor {anchor!r}")
        if vertical:
            c.saveState()
            c.translate(x * PT, y * PT)
            c.rotate(90)
            if self._fill != color:
                c.setFillColor(_color(color))
            if self._font != (font, size):
                c.setFont(font, size)
            draw(0, 0, txt)
            c.restoreState()
            self._stroke = None
            self._fill = None
            self._width = None
            self._font = None
        else:
            if self._fill != color:
                c.setFillColor(_color(color))
                self._fill = color
            if self._font != (font, size):
                c.setFont(font, size)
                self._font = (font, size)
            draw(x * PT, y * PT, txt)

    def arc(self, pivot, start, radius):
        t = math.radians(start)
        x, y = pivot
        dx, dy = radius * math.cos(t), radius * math.sin(t)
        k = 4 * (math.sqrt(2) - 1) / 3
        c = self.canvas
        if self._stroke != TEAL:
            c.setStrokeColor(_color(TEAL))
            self._stroke = TEAL
        lw = PT * 0.22
        if self._width != lw:
            c.setLineWidth(lw)
            self._width = lw
        path = c.beginPath()
        path.moveTo((x + dx) * PT, (y + dy) * PT)
        path.curveTo(
            (x + dx - k * dy) * PT,
            (y + dy + k * dx) * PT,
            (x - dy + k * dx) * PT,
            (y + dx + k * dy) * PT,
            (x - dy) * PT,
            (y + dx) * PT,
        )
        c.drawPath(path, stroke=1, fill=0)


class SvgPen:
    """Direct SVG writer using physical mm, with type sizes in points."""

    def __init__(self, w, h):
        self.w = w
        self.h = h
        self._nodes = []

    def line(self, a, b, color=INK, width=0.18):
        h = self.h
        self._nodes.append(
            f'<line x1="{a[0] * PT:.3f}" y1="{(h - a[1]) * PT:.3f}" '
            f'x2="{b[0] * PT:.3f}" y2="{(h - b[1]) * PT:.3f}" '
            f'stroke="{color}" stroke-width="{width * PT:.3f}"/>'
        )

    def rect(self, x, y, w, h, fill=None, edge=None, width=0.18):
        stroke = (
            f'stroke="{edge}" stroke-width="{width * PT:.3f}"'
            if edge
            else 'stroke="none"'
        )
        self._nodes.append(
            f'<rect x="{x * PT:.3f}" y="{(self.h - y - h) * PT:.3f}" '
            f'width="{w * PT:.3f}" height="{h * PT:.3f}" '
            f'fill="{fill or "none"}" {stroke}/>'
        )

    def polygon(self, points, color):
        pts = list(points)
        if not pts:
            return
        h = self.h
        coords = " ".join(f"{px * PT:.3f},{(h - py) * PT:.3f}" for px, py in pts)
        self._nodes.append(f'<polygon points="{coords}" fill="{color}" stroke="none"/>')

    def text(
        self,
        x,
        y,
        txt,
        size=8,
        color=INK,
        bold=False,
        anchor="start",
        vertical=False,
        max_width=None,
    ):
        font = "VeraBold" if bold else "Vera"
        if max_width:
            size = min(size, max_width * PT / stringWidth(txt, font, 1))
            check(
                size >= 5.5,
                f"Label {txt!r} is too wide for this sheet. Shorten it or use a larger drawing scale.",
            )
        weight = ' font-weight="bold"' if bold else ""
        escaped = escape(str(txt))
        if vertical:
            pos = f'x="0" y="0" transform="translate({x * PT:.3f},{(self.h - y) * PT:.3f}) rotate(-90)"'
        else:
            pos = f'x="{x * PT:.3f}" y="{(self.h - y) * PT:.3f}"'
        self._nodes.append(
            f'<text {pos} font-family="DejaVu Sans,sans-serif"{weight} '
            f'font-size="{size:.3f}" text-anchor="{anchor}" fill="{color}">{escaped}</text>'
        )

    def arc(self, pivot, start, radius):
        t = math.radians(start)
        x, y = pivot
        dx, dy = radius * math.cos(t), radius * math.sin(t)
        k = 4 * (math.sqrt(2) - 1) / 3
        h = self.h
        x0, y0 = (x + dx) * PT, (h - (y + dy)) * PT
        x1, y1 = (x + dx - k * dy) * PT, (h - (y + dy + k * dx)) * PT
        x2, y2 = (x - dy + k * dx) * PT, (h - (y + dx + k * dy)) * PT
        x3, y3 = (x - dy) * PT, (h - (y + dx)) * PT
        self._nodes.append(
            f'<path d="M {x0:.3f} {y0:.3f} C {x1:.3f} {y1:.3f} {x2:.3f} {y2:.3f} {x3:.3f} {y3:.3f}" '
            f'fill="none" stroke="{TEAL}" stroke-width="{0.22 * PT:.3f}"/>'
        )

    def render(self) -> str:
        wp, hp = self.w * PT, self.h * PT
        return (
            '<?xml version="1.0" encoding="utf-8"?>'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{wp:.3f}" height="{hp:.3f}" '
            f'viewBox="0 0 {wp:.3f} {hp:.3f}">'
            f'{"".join(self._nodes)}'
            "</svg>"
        )


class MultiPen:
    """Forward drawing calls to multiple pens in a single pass."""

    def __init__(self, *pens):
        self.pens = pens

    def line(self, a, b, color=INK, width=0.18):
        for pen in self.pens:
            pen.line(a, b, color, width)

    def rect(self, x, y, w, h, fill=None, edge=None, width=0.18):
        for pen in self.pens:
            pen.rect(x, y, w, h, fill, edge, width)

    def polygon(self, points, color):
        pts = list(points)
        for pen in self.pens:
            pen.polygon(pts, color)

    def text(
        self,
        x,
        y,
        txt,
        size=8,
        color=INK,
        bold=False,
        anchor="start",
        vertical=False,
        max_width=None,
    ):
        for pen in self.pens:
            pen.text(x, y, txt, size, color, bold, anchor, vertical, max_width)

    def arc(self, pivot, start, radius):
        for pen in self.pens:
            pen.arc(pivot, start, radius)


def scale_label(plan):
    familiar = {
        12: "1",
        16: "3/4",
        24: "1/2",
        32: "3/8",
        48: "1/4",
        64: "3/16",
        96: "1/8",
        128: "3/32",
        192: "1/16",
    }
    if plan.units == "in" and plan.scale in familiar:
        return f'{familiar[plan.scale]}" = 1\'-0"'
    return f"1:{plan.scale}"


def frame(plan, notes):
    w, h = PAPERS[plan.paper]
    x0, y0, x1, y1 = notes.bounds
    # Keep the title strip, schedule and a gutter for extension marks clear.
    left, right, bottom, top = 15, w - 78, 37, h - 15
    avail = min((right - left) / (x1 - x0), (top - bottom) / (y1 - y0))
    check(
        1 / plan.scale <= avail + 1e-10,
        f"Drawing does not fit {plan.paper} at 1:{plan.scale}. Choose larger paper or a denominator of at least {math.ceil(1 / avail)}. Scale was not changed.",
    )
    dx = (left + right) / 2 - (x0 + x1) / 2 / plan.scale
    dy = (bottom + top) / 2 - (y0 + y1) / 2 / plan.scale
    return lambda p: (dx + p[0] / plan.scale, dy + p[1] / plan.scale)


def dimension(pen, plan, dim, plot):
    a, b = map(plot, dim.line)
    vertical = dim.axis == "y"
    for start, end in zip((dim.start, dim.end), (a, b)):
        x, y = plot(start)
        u, v = end
        delta = (u - x) if vertical else (v - y)
        sign = 1 if delta >= 0 else -1
        if abs(delta) > 1:
            pen.line(
                (x + sign if vertical else x, y if vertical else y + sign),
                (u + sign if vertical else u, v if vertical else v + sign),
                MID,
                0.12,
            )
        pen.line((u - 0.75, v - 0.75), (u + 0.75, v + 0.75), INK, 0.27)
    pen.line(a, b, MID, 0.15)
    x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    offset = 3.1 if dim.at > max(dim.start[0], dim.end[0]) else -1.1
    pen.text(
        x + offset if vertical else x,
        y if vertical else y + 1.1,
        plan.length(dim.length),
        7,
        INK,
        False,
        "middle",
        vertical,
    )


def plan_view(pen, plan, notes, plot):
    for room in plan.rooms:
        pen.polygon(map(plot, room.polygon.exterior.coords), "#F2F7F6")
    for poly in getattr(plan.solid, "geoms", [plan.solid]):
        pen.polygon(map(plot, poly.exterior.coords), INK)
        for hole in poly.interiors:
            pen.polygon(map(plot, hole.coords), "#F2F7F6")
    for opening in plan.openings:
        if opening.hinge:
            pivot, start, _ = opening.arc
            pen.arc(plot(pivot), start, opening.width / plan.scale)
        for a, b in opening.lines:
            pen.line(
                plot(a),
                plot(b),
                TEAL if opening.hinge else GLASS,
                0.63 if opening.hinge else 0.24,
            )
    for dim in notes.dimensions:
        dimension(pen, plan, dim, plot)
    for point, lines in notes.labels:
        x, y = plot(point)
        pen.text(
            x, y + (1.8 if len(lines) > 1 else -1.2), lines[0], 10, INK, True, "middle"
        )
        if len(lines) > 1:
            pen.text(x, y - 2.5, lines[1], 8, TEAL, True, "middle")
        if len(lines) > 2:
            pen.text(x, y - 6.4, lines[2], 7, MID, False, "middle")
    for key, pos in notes.tags.items():
        x, y = plot(pos)
        width = max(7, stringWidth(key, "VeraBold", 6.5) / PT + 2)
        pen.rect(x - width / 2, y - 1.95, width, 3.9, WHITE, TEAL, 0.16)
        pen.text(x, y - 0.81, key, 6.5, TEAL, True, "middle")


def bar(plan):
    # Choose a scale bar in the range 15 to 34 mm on paper.
    us = plan.units == "in"
    unit = 304.8 if us else 1000
    choices = [m * 10**e for e in range(-3, 4) for m in (1, 2, 4, 5)]
    length = max(v for v in choices if v * unit / plan.scale <= 30)
    return length * unit / plan.scale, f"{length:g} {'ft' if us else 'm'}"


def schedule(pen, plan):
    w, h = PAPERS[plan.paper]
    x = w - 65
    right = w - 13
    pen.line((x - 5, 29), (x - 5, h - 8), INK, 0.25)
    y = h - 17

    def heading(y, title):
        pen.text(x, y, title, 9.5, INK, True)
        pen.line((x, y - 2.6), (right, y - 2.6), TEAL, 0.4)

    def pair(y, title, value, emph=False):
        pen.text(x, y, title, 7.5, INK, emph, max_width=32)
        pen.text(right, y, value, 7.5, TEAL if emph else INK, emph, "end")

    heading(y, "Opening schedule")
    y -= 8
    columns = (x, x + 22, x + 37, right)

    def row(y, values, header=False):
        for i, (at, value) in enumerate(zip(columns, values)):
            pen.text(
                at,
                y,
                value,
                6.5 if header else 7.2,
                MID if header else TEAL if i == 0 else INK,
                header or not i,
                "end" if i else "start",
                max_width=11 if not i else 13.5,
            )

    row(y, ("ID", "WIDTH", "HEIGHT", "SILL"), True)
    max_rows = int((y - 103) / 6)
    if len(plan.openings) + len(plan.rooms) <= max_rows:
        for op in plan.openings:
            y -= 6
            row(
                y,
                (
                    op.id,
                    plan.length(op.width),
                    plan.length(op.height),
                    "-" if op.hinge else plan.length(op.sill),
                ),
            )
            pen.line((x, y - 1.9), (right, y - 1.9), RULE, 0.12)
    else:
        y -= 7
        pair(y, "Full list in openings.csv", str(len(plan.openings)))
    y -= 12
    heading(y, "Floor area")
    if y - 6 * len(plan.rooms) >= 88:
        for room in plan.rooms:
            y -= 6
            pair(y, room.name, plan.area(room.polygon.area))
    else:
        y -= 7
        pair(y, "Full list in rooms.csv", str(len(plan.rooms)))
    y -= 8
    pen.rect(x - 1, y - 1.9, right - x + 2, 5.8, PALE)
    pair(y, "Net room area", plan.area(plan.net), True)
    pair(y - 6.5, "Footprint", plan.area(plan.envelope.area))
    pen.line((x, 65), (right, 65), RULE)
    pen.text(x, 59, "PLOT CHECK", 6.8, TEAL, True)
    pen.text(x, 54, "Print at 100% / Actual size", 7.2)
    length, legend = bar(plan)
    pen.line((x, 44), (x + length, 44), INK, 0.24)
    steps = 5 if legend.startswith("5 ") else 4
    for i in range(steps):
        pen.rect(
            x + length * i / steps,
            44,
            length / steps,
            1.7,
            INK if i % 2 == 0 else WHITE,
            INK,
            0.15,
        )
    pen.text(x, 40, "0", 7)
    pen.text(x + length, 40, legend, 7, INK, True, "end")
    pen.text(x, 34.8, f"Bar measures {length:.2f} mm", 6.8, MID)
    u = right - 5
    pen.text(u, 51, "N", 8.5, INK, True, "middle")
    pen.polygon([(u, 49), (u + 3.2, 38), (u, 40.5), (u - 3.2, 38)], INK)
    pen.polygon([(u, 47), (u + 2.3, 39.3), (u, 41.2)], WHITE)


def sheet(plan, notes, folder):
    w, h = PAPERS[plan.paper]
    plot = frame(plan, notes)
    canvas = Canvas(str(folder / "plan.pdf"), invariant=1, pageCompression=1)
    svg = SvgPen(w, h)
    pen = MultiPen(CanvasPen(canvas, w, h), svg)
    pen.rect(8, 8, w - 16, h - 16, WHITE, INK, 0.32)
    pen.line((8, 29), (w - 8, 29), INK, 0.32)
    plan_view(pen, plan, notes, plot)
    schedule(pen, plan)
    title_block(pen, plan, "A-101", "FLOOR PLAN")
    canvas.showPage()
    canvas.save()
    (folder / "review.svg").write_text(svg.render(), encoding="utf8")


def title_block(pen, plan, code, title):
    w, _ = PAPERS[plan.paper]
    pen.rect(8, 8, 28, 21, INK)
    pen.text(22, 20, "SHEET", 6.5, WHITE, True, "middle")
    pen.text(22, 12.8, code, 13, WHITE, True, "middle")
    pen.text(41, 21.7, title + "    /    CONCEPT", 7.2, TEAL, True)
    pen.text(41, 13.2, plan.title, 16, INK, True, max_width=w - 180)

    def cell(x, heading, txt):
        pen.line((x, 8), (x, 29), INK, 0.23)
        pen.text(x + 4, 21.7, heading, 6.8, TEAL, True)
        pen.text(
            x + 4, 14, txt, 10.5, INK, True, max_width=22 if heading != "SCALE" else 29
        )

    cell(w - 136, "REVISION", plan.revision)
    cell(w - 104, "UNITS", "ft / in" if plan.units == "in" else "mm")
    cell(w - 70, "SCALE", scale_label(plan))
    cell(w - 36, "PAPER", plan.paper.upper())
