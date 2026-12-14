"""Plot construction concepts at the requested scale and measure the resulting PDF."""

from io import BytesIO
from math import dist
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen.canvas import Canvas
from ..plans import inspect
from ..plans.sheet import (
    CanvasPen,
    Pen,
    INK,
    TEAL,
    MID,
    WHITE,
    RULE,
    PALE,
    PAPERS,
    PT,
    bar,
    dimension,
    title_block,
    scale_label,
)
from ..plans.model import check, Dimension
from .schedules import areas
from . import overview

WOOD = "#D6A160"
RUST = "#A4542D"
SLATE = "#315361"
PALETTE = {
    "base": MID,
    "facade": "#F5F0E5",
    "door": "#347C77",
    "window": "#B2DDE1",
    "roof": INK,
    "slope": SLATE,
    "roof-zone": TEAL,
    "floor-zone": SLATE,
    "wall": INK,
    "gable": INK,
    "header": RUST,
    "king": "#BD7235",
    "jack": "#BD7235",
    "rough-sill": RUST,
    "rafter": "#4C9490",
}


def pagination(plan, groups):
    w, h = PAPERS[plan.paper]
    for prefix, start, title, views in groups:
        sizes = [v.bounds for v in views]
        width = max(c - a for a, _, c, _ in sizes) / plan.scale + 28
        height = max(d - b for _, b, _, d in sizes) / plan.scale + 27
        rows = min(2, int((h - 37) / height))
        cols = min(2, int((w - 78) / width))
        check(
            rows and cols,
            f"{title} will not fit {plan.paper} at 1:{plan.scale}. Choose larger paper or scale denominator.",
        )
        n = rows * cols
        for i in range(0, len(views), n):
            page = views[i : i + n]
            nc = min(len(page), cols)
            nr = (len(page) + nc - 1) // nc
            dx, dy = (w - 78) / nc, (h - 37) / nr
            yield (
                f"{prefix}-{start + i // n}",
                title,
                [
                    (v, (8 + (j % nc) * dx, h - 8 - (j // nc + 1) * dy, dx, dy))
                    for j, v in enumerate(page)
                ],
            )


def draw_view(pen, plan, view, cell, key):
    x, y, width, height = cell
    a, z, c, d = view.bounds
    s = plan.scale

    def plot(p):
        return (
            x + width / 2 + (p[0] - (a + c) / 2) / s,
            y + height / 2 + (p[1] - (z + d) / 2) / s,
        )

    pen.rect(x, y, width, height, None, RULE, 0.15)
    pen.text(x + 5, y + height - 7, key, 8, TEAL, True)
    pen.text(x + 14, y + height - 7, view.title, 9, INK, True, max_width=width - 18)
    for role, poly in view.shapes:
        color = PALETTE.get(role, WOOD)
        for i, ring in enumerate((poly.exterior, *poly.interiors)):
            pts = list(map(plot, ring.coords))
            pen.polygon(pts, WHITE if i else color)
            for p, q in zip(pts, pts[1:]):
                pen.line(p, q, INK, 0.15 if role in PALETTE else 0.10)
        left, m, r, n = poly.bounds
        if role == "window":
            pen.line(plot(((left + r) / 2, m)), plot(((left + r) / 2, n)), SLATE, 0.3)
            pen.line(plot((left, (m + n) / 2)), plot((r, (m + n) / 2)), SLATE, 0.3)
        if role == "slope":
            for i in range(1, int((r - left) / (s * 4))):
                p = left + i * s * 4
                pen.line(plot((p, m)), plot((p, n)), "#50707C", 0.13)
    for text, t, k, length, high in view.labels:
        if length / s >= 9 and high / s >= 6:
            q, r = plot((t, k))
            pen.rect(q - 4, r - 2.1, 8, 4.2, WHITE, TEAL, 0.15)
            pen.text(q, r - 0.8, text, 6.5, TEAL, True, "middle", max_width=7)
    # Position witnesses outside the actual extents, including eaves.
    low, high = view.low, view.high
    base = z if view.title in ("Floor frame", "Rafter plan") else 0
    if view.title == "Rafter plan":
        low, high = a, c
    spans = [
        Dimension("x", (low, z), (high, z), z - 6 * s),
        Dimension("y", (c, base), (c, d), c + 6 * s),
    ]
    for dim in spans:
        check(dim.length / s > 13, "View dimensions too small at this scale")
        dimension(pen, plan, dim, plot)


def sidebar(pen, b, title):
    p = b.plan
    w, h = PAPERS[p.paper]
    x, right = w - 65, w - 13
    pen.line((x - 5, 29), (x - 5, h - 8), INK, 0.25)

    def head(y, txt):
        pen.text(x, y, txt, 9, INK, True)
        pen.line((x, y - 2.5), (right, y - 2.5), TEAL, 0.4)

    def row(y, name, value):
        pen.text(x, y, name, 7.2, MID, max_width=26)
        pen.text(right, y, value, 7.2, INK, True, "end", max_width=25)

    s = b.spec
    head(h - 17, "Building data")
    info = [
        ("Plate height", p.length(s.wall_height)),
        ("Ridge above floor", p.length(b.peak)),
        ("Roof rise / run", f"{s.pitch:g} / 12"),
        ("Roof angle", f"{b.angle:.2f}°"),
        ("Overhang", p.length(s.overhang)),
    ]
    for i, (key, val) in enumerate(info):
        row(h - 25 - i * 6, key, val)
    if title.startswith("SECTIONS"):
        head(h - 61, "Section locations")
        a = h - 92
        q = min(38 / b.width, 20 / b.span)
        dx, dy = b.width * q, b.span * q
        left = x + 26 - dx / 2
        pen.rect(left, a, dx, dy, PALE, INK)
        ax = left + s.section_x * dx
        by = a + s.section_y * dy
        pen.line((ax, a - 2), (ax, a + dy + 2), TEAL, 0.4)
        pen.line((left - 2, by), (left + dx + 2, by), RUST, 0.4)
        pen.text(ax, a - 5, "A", 7, TEAL, True, "middle")
        pen.text(left - 3, by - 1, "B", 7, RUST, True, "end")
        row(h - 104, "A from west", p.length(b.width * s.section_x))
        row(h - 110, "B from south", p.length(b.span * s.section_y))
    elif title.startswith("WALL"):
        head(h - 61, "Member layout")
        for i, (name, value) in enumerate(
            [
                ("Stud grid", s.stud_spacing),
                ("Member face", s.face),
                ("Header depth", s.header_depth),
                ("Joist grid", s.joist_spacing),
                ("Rafter grid", s.rafter_spacing),
            ]
        ):
            row(h - 69 - i * 6, name, p.length(value))
        pen.rect(x, h - 104, 3, 3, RUST)
        pen.text(x + 5, h - 103.5, "Opening framing", 7)
        row(h - 111, "Total members", str(len(b.frame)))
    else:
        head(h - 61, "Net areas")
        for i, (name, area) in enumerate(areas(b).items()):
            row(h - 69 - i * 6, name, p.area(area))
        pen.text(x, h - 103, "Openings deducted from walls.", 7, MID)
        pen.text(x, h - 109, "Roof includes both slopes.", 7, MID)
    if h >= 255:
        head(h - 129, "Reference files")
        for i, (name, ref) in enumerate(
            [
                ("Envelope", "building.step"),
                ("Timber", "framing.step"),
                ("Members", "cut-list.csv"),
                ("Materials", "takeoff.csv"),
            ]
        ):
            row(h - 137 - i * 6, name, ref)
    head(82, "Concept only")
    for i, line in enumerate(
        [
            "Verify stock and openings.",
            "Loads, foundations and joints",
            "require separate review.",
        ]
    ):
        pen.text(x, 74 - 5 * i, line, 7.2, MID)
    pen.line((x, 58), (right, 58), RULE)
    pen.text(x, 52, "Print at 100% / Actual size", 7.4, TEAL, True)
    length, legend = bar(p)
    for i in range(4):
        pen.rect(
            x + i * length / 4,
            44,
            length / 4,
            1.7,
            INK if i % 2 == 0 else WHITE,
            INK,
            0.15,
        )
    pen.line((x, 44), (x + length, 44), INK, 0.24)
    pen.text(x, 40, "0", 7)
    pen.text(x + length, 40, legend, 7, INK, True, "end")
    pen.text(x, 34.8, f"Bar measures {length:.2f} mm", 6.8, MID)


def _build_page(pen, b, code, title, cells):
    w, h = PAPERS[b.plan.paper]
    pen.rect(8, 8, w - 16, h - 16, WHITE, INK, 0.3)
    for i, (view, cell) in enumerate(cells, 1):
        draw_view(pen, b.plan, view, cell, f"{i:02}")
    sidebar(pen, b, title)
    pen.line((8, 29), (w - 8, 29), INK, 0.32)
    title_block(pen, b.plan, code, title)
    return pen


def page_drawing(b, code, title, cells):
    w, h = PAPERS[b.plan.paper]
    return _build_page(Pen(w, h), b, code, title, cells).drawing


class _VectorPen:
    def __init__(self):
        self.segments = []

    def line(self, a, b, color=INK, width=0.18):
        self.segments.append((*a, *b))

    def rect(self, x, y, w, h, fill=None, edge=None, width=0.18):
        pass

    def polygon(self, points, color):
        pts = list(points)
        for a, b in zip(pts, pts[1:]):
            self.segments.append((*a, *b))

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
        pass


def _overview_plot(p, notes):
    w, h = PAPERS[p.paper]
    dx = (w - 78) / 2
    x, y, u, v = notes.bounds
    if dx < 155 or (u - x) / p.scale > dx - 20 or (v - y) / p.scale > h - 123:
        return None
    mid = (h - 29 + 92) / 2
    return lambda q: (
        8 + dx / 2 + (q[0] - (x + u) / 2) / p.scale,
        mid + (q[1] - (y + v) / 2) / p.scale,
    )


def write(folder, b, groups, notes):
    w, h = PAPERS[b.plan.paper]
    if _overview_plot(b.plan, notes) is not None:
        canvas = Canvas(str(folder / "drawings.pdf"), invariant=1, pageCompression=1)
        overview.draw(CanvasPen(canvas, w, h), b, notes)
        canvas.showPage()
        for data in pagination(b.plan, groups):
            _build_page(CanvasPen(canvas, w, h), b, *data)
            canvas.showPage()
        canvas.save()
        return
    buf = BytesIO()
    canvas = Canvas(buf, invariant=1, pageCompression=1)
    for data in pagination(b.plan, groups):
        _build_page(CanvasPen(canvas, w, h), b, *data)
        canvas.showPage()
    canvas.save()
    buf.seek(0)
    writer = PdfWriter()
    writer.append(folder / "plan.pdf")
    writer.append(buf)
    writer.write(folder / "drawings.pdf")


def verify(folder, b, groups, notes):
    path = folder / "drawings.pdf"
    pages = PdfReader(path).pages
    texts = inspect.pdf_texts(path)
    p = b.plan
    w, h = PAPERS[p.paper]
    planned = list(pagination(p, groups))
    check(
        len(pages) == 1 + len(planned) and len(texts) == len(pages),
        "Missing building sheets",
    )
    inspect.verify_page(pages[0], p, notes, _overview_plot(p, notes), text=texts[0])
    for page, text, data in zip(pages[1:], texts[1:], planned):
        code, title, cells = data
        check(
            page.user_unit == 1
            and not page.rotation
            and all(
                dist([float(v) / PT for v in box], (0, 0, w, h)) < 0.01
                for box in (page.mediabox, page.cropbox)
            ),
            f"Incorrect sheet scale on {code}",
        )
        norm = " ".join(text.split())
        for token in [
            code,
            p.title,
            scale_label(p),
            title,
            *(v.title for v, _ in cells),
        ]:
            check(" ".join(str(token).split()) in norm, f"Missing {token!r} on {code}")
        # Compare the actual transformed vector segments to every model edge,
        # dimension and scale bar in the unscaled paper-space drawing.
        lines = list(inspect.segments(page))
        expected = _build_page(_VectorPen(), b, *data).segments
        check(len(lines) == len(expected), f"Unexpected vectors on {code}")
        for line, (first, last) in zip(expected, lines):
            check(
                dist(line, (*first, *last)) < 0.005,
                f"Geometry or scale mismatch on {code}",
            )
    return len(pages)
