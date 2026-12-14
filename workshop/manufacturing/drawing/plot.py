"""One paper-space drawing shared by the PDF and standalone SVG."""

from functools import lru_cache
from html import escape
from math import dist, radians, tan
from xml.etree import ElementTree

from pypdf import PdfReader
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from shapely import LineString, Point, STRtree, box

from ...parts.catalog import require
from ...plans.annotations import PT
from ...plans.inspect import iter_ops
from .model import polar

INK = "#162F42"
MID = "#476377"
TEAL = "#006E65"
BLUE = "#05749C"
PALE = "#E8F3F1"
RULE = "#C7D5D9"
RUST = "#A44225"
WHITE = "#FFFFFF"


@lru_cache(maxsize=64)
def _color(value):
    return HexColor(value)


class Paper:
    def __init__(self, canvas, s):
        self.w, self.h = s.size
        self.c = canvas
        self.c.scale(PT, PT)
        self.c.setLineJoin(1)
        self.svg = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}mm" height="{self.h}mm" font-family="DejaVu Sans, sans-serif">'
        ]
        self.labels = []
        self.boxes = []
        self._box_bounds = []
        self.lines = []
        self.strokes = []
        self.measures = []
        self.curves = []
        self.circles = []
        self.rect(0, 0, self.w, self.h, WHITE)

    def rect(self, x, y, w, h, color):
        self.c.setFillColor(_color(color))
        self.c.rect(x, y, w, h, stroke=0, fill=1)
        self.svg.append(
            f'<rect x="{x}" y="{self.h - y - h}" width="{w}" height="{h}" fill="{color}"/>'
        )

    def style(self, color, lw, dash):
        self.c.setStrokeColor(_color(color))
        self.c.setLineWidth(lw)
        self.c.setDash(dash)
        pattern = ' stroke-dasharray="' + " ".join(map(str, dash)) + '"' if dash else ""
        return f'stroke="{color}" stroke-width="{lw}" fill="none"{pattern}'

    def line(self, a, b, color=INK, lw=0.22, dash=(), length=None):
        style = self.style(color, lw, dash)
        self.c.line(*a, *b)
        self.svg.append(
            f'<line x1="{a[0]}" y1="{self.h - a[1]}" x2="{b[0]}" y2="{self.h - b[1]}" {style}/>'
        )
        if length is not None:
            self.measures.append((len(self.lines), length))
        self.lines.append((*a, *b))
        self.strokes.append(LineString([a, b]).buffer(lw / 2 + 0.08, quad_segs=2))

    def arc(self, center, r, start=0, end=360, color=INK, lw=0.38, dash=()):
        style = self.style(color, lw, dash)
        tol = lw / 2 + 0.08
        if end - start == 360:
            outer = Point(center).buffer(r + tol, quad_segs=16)
            self.strokes.append(
                outer.difference(Point(center).buffer(r - tol, quad_segs=16))
                if r > tol
                else outer
            )
        else:
            angles = list(range(start, end, 5))
            if not angles or angles[-1] != end:
                angles.append(end)
            contour = LineString([polar(center, r, t) for t in angles])
            self.strokes.append(contour.buffer(tol, quad_segs=2))
        a = polar(center, r, start)
        path = self.c.beginPath()
        path.moveTo(*a)
        svg = f"M{a[0]},{self.h - a[1]}"
        for angle in range(start, end, 90):
            b = polar(center, r, angle + 90)
            d = 4 / 3 * tan(radians(90) / 4) * r
            c1 = polar(a, d, angle + 90)
            c2 = polar(b, d, angle)
            path.curveTo(*c1, *c2, *b)
            self.curves.append((*c1, *c2, *b))
            svg += " C" + " ".join(f"{x},{self.h - y}" for x, y in (c1, c2, b))
            a = b
        self.c.drawPath(path, stroke=1, fill=0)
        if end - start == 360:
            self.svg.append(
                f'<circle cx="{center[0]}" cy="{self.h - center[1]}" r="{r}" {style}/>'
            )
            self.circles.append((*center, r))
        else:
            self.svg.append(f'<path d="{svg}" {style}/>')

    def text(
        self,
        x,
        y,
        label,
        size=8,
        color=INK,
        bold=False,
        align="left",
        vertical=False,
        limit=None,
    ):
        """Text anchors are vertically centered. Keep a conservative physical box."""
        label = str(label)
        font = "VeraBold" if bold else "Vera"
        if limit:
            size = min(size, limit * PT / stringWidth(label, font, 1))
        require(size >= 6.4, f"Shorten label {label!r} to fit the drawing")
        width = stringWidth(label, font, size) / PT
        height = size / PT
        left = {"left": 0, "middle": -width / 2, "right": -width}[align]
        bounds = (
            (-height * 0.58, left - 0.15, height * 0.58, left + width + 0.15)
            if vertical
            else (left - 0.15, -height * 0.58, left + width + 0.15, height * 0.58)
        )
        x0, y0, x1, y1 = x + bounds[0], y + bounds[1], x + bounds[2], y + bounds[3]
        require(
            5 <= x0 and x1 <= self.w - 5 and 5 <= y0 and y1 <= self.h - 5,
            f"Label outside sheet {label}",
        )
        for ox0, oy0, ox1, oy1, word in self._box_bounds:
            require(
                not (x0 <= ox1 and ox0 <= x1 and y0 <= oy1 and oy0 <= y1),
                f"Labels overlap: {label} and {word}. Try larger paper or a shorter label.",
            )
        self.boxes.append((box(x0, y0, x1, y1), label))
        self._box_bounds.append((x0, y0, x1, y1, label))
        self.labels.append(label)
        self.c.saveState()
        self.c.setFont(font, height)
        self.c.setFillColor(_color(color))
        self.c.translate(x, y)
        self.c.rotate(90 if vertical else 0)
        self.c.drawString(left, -0.36 * height, label)
        self.c.restoreState()
        angle = -90 if vertical else 0
        self.svg.append(
            f'<text transform="translate({x} {self.h - y}) rotate({angle})" x="{left}" y="{height * 0.36}" font-size="{height}" fill="{color}" font-weight="{700 if bold else 400}">{escape(label)}</text>'
        )

    def check_clearance(self):
        ink = STRtree(self.strokes)
        for area, label in self.boxes:
            require(
                len(ink.query(area, predicate="intersects")) == 0,
                f"Label {label!r} overlaps a drawing line. Try a larger sheet or scale.",
            )

    def preview(self, path):
        path.write_text("\n".join([*self.svg, "</svg>"]), encoding="utf8")
        doc = ElementTree.parse(path).getroot()
        circles = [
            (
                float(n.attrib["cx"]),
                self.h - float(n.attrib["cy"]),
                float(n.attrib["r"]),
            )
            for n in doc.findall("{*}circle")
        ]
        require(
            [n.text for n in doc.findall("{*}text")] == self.labels
            and len(circles) == len(self.circles)
            and all(dist(a, b) < 1e-6 for a, b in zip(circles, self.circles)),
            "Incorrect SVG notes or bore geometry",
        )


def vectors(page):
    """Reapply PDF transformations, then compare coordinates in actual paper mm."""
    a, b, c, d, e, f = 1.0, 0.0, 0.0, 1.0, 0.0, 0.0
    stack = []
    current = None
    lines = []
    curves = []
    pt_div = PT
    for args, op in iter_ops(page):
        if op == b"l":
            x, y = args[-2], args[-1]
            pt = ((x * a + y * c + e) / pt_div, (x * b + y * d + f) / pt_div)
            lines.append((*current, *pt))
            current = pt
        elif op == b"m":
            x, y = args[-2], args[-1]
            current = ((x * a + y * c + e) / pt_div, (x * b + y * d + f) / pt_div)
        elif op == b"c":
            x1, y1, x2, y2, x3, y3 = args[-6:]
            p1x, p1y = (x1 * a + y1 * c + e) / pt_div, (x1 * b + y1 * d + f) / pt_div
            p2x, p2y = (x2 * a + y2 * c + e) / pt_div, (x2 * b + y2 * d + f) / pt_div
            p3x, p3y = (x3 * a + y3 * c + e) / pt_div, (x3 * b + y3 * d + f) / pt_div
            curves.append((p1x, p1y, p2x, p2y, p3x, p3y))
            current = (p3x, p3y)
        elif op == b"q":
            stack.append((a, b, c, d, e, f))
        elif op == b"Q":
            a, b, c, d, e, f = stack.pop()
        elif op == b"cm":
            a0, b0, c0, d0, e0, f0 = args[-6:]
            a, b, c, d, e, f = (
                a0 * a + b0 * c,
                a0 * b + b0 * d,
                c0 * a + d0 * c,
                c0 * b + d0 * d,
                e0 * a + f0 * c + e,
                e0 * b + f0 * d + f,
            )
    return lines, curves


def verify(path, pages):
    pdf = PdfReader(path)
    require(len(pdf.pages) == len(pages), "Drawing page count mismatch")
    for page, p in zip(pdf.pages, pages):
        require(
            not page.rotation
            and page.user_unit == 1
            and all(
                dist([float(x) / PT for x in b], (0, 0, p.w, p.h)) < 0.01
                for b in (page.cropbox, page.mediabox)
            ),
            "Incorrect paper size or scale",
        )
        labels = []

        def read(s, *_, labels=labels):
            if s.strip():
                labels.append(s.strip())

        page.extract_text(visitor_text=read)
        require(
            labels == [s.strip() for s in p.labels], "Drawing labels or schedule differ"
        )
        lines, curves = vectors(page)
        for actual, expected in ((lines, p.lines), (curves, p.curves)):
            require(
                len(actual) == len(expected)
                and all(dist(a, b) < 0.005 for a, b in zip(actual, expected)),
                "PDF geometry or placement mismatch",
            )
        for i, length in p.measures:
            require(
                abs(dist(lines[i][:2], lines[i][2:]) - length) < 0.005,
                "PDF dimension or bar scale mismatch",
            )
