"""Millimetre template geometry with independent DXF and PDF read-back."""

import itertools
from collections import Counter
from math import dist

import ezdxf
from pypdf import PdfReader
from reportlab.lib.colors import HexColor
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from ...parts.catalog import require
from ...plans.inspect import iter_ops, pdf_texts, segments

PAPERS = {
    "a4": (210, 297),
    "letter": (215.9, 279.4),
    "a3": (297, 420),
    "tabloid": (279.4, 431.8),
}


def dxf(path, g):
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    space = doc.modelspace()
    for layer, color, poly in (("BLANK", 7, g.blank), ("OPENING", 5, g.opening)):
        doc.layers.add(layer, color=color)
        space.add_lwpolyline(
            list(poly.exterior.coords)[:-1], close=True, dxfattribs={"layer": layer}
        )
    doc.layers.add("REGISTRATION", color=1)
    for center in g.pins:
        space.add_circle(
            center,
            g.config["registration_mm"] / 2,
            dxfattribs={"layer": "REGISTRATION"},
        )
    doc.saveas(path)
    verify_dxf(path, g)


def verify_dxf(path, g):
    checked = ezdxf.readfile(path)
    items = list(checked.modelspace())
    require(
        checked.units == ezdxf.units.MM
        and len(items) == 6
        and not checked.audit().has_errors,
        "Bad guide DXF or units",
    )
    for ent, layer, shape in zip(
        items[:2], ("BLANK", "OPENING"), (g.blank, g.opening), strict=True
    ):
        coords = list(shape.exterior.coords)[:-1]
        require(
            ent.dxftype() == "LWPOLYLINE"
            and ent.closed
            and ent.dxf.layer == layer
            and len(ent) == len(coords)
            and all(
                dist(row, (*p, 0)) < 1e-6
                for row, p in zip(ent.get_points("xyb"), coords, strict=True)
            ),
            "Guide DXF contour mismatch",
        )
    for ent, xy in zip(items[2:], g.pins, strict=True):
        require(
            ent.dxftype() == "CIRCLE"
            and ent.dxf.layer == "REGISTRATION"
            and dist(ent.dxf.center, (*xy, 0)) < 1e-6
            and abs(2 * ent.dxf.radius - g.config["registration_mm"]) < 1e-6,
            "Guide registration mark mismatch",
        )


def bars():
    return [((32, 46), (132, 46)), ((16, 68), (16, 168))]


def positions(g):
    w, h = PAPERS[g.config["paper"]]
    x, y, u, v = g.blank.bounds
    require(
        u - x <= w - 46 and v - y <= h - 115,
        "Template exceeds usable page. Select larger 1:1 paper or reduce blank dimensions.",
    )
    return w, h, (w + 12 - x - u) / 2, (h + 6 - y - v) / 2


def contours(g):
    _, _, ox, oy = positions(g)
    for poly in (g.blank, g.opening):
        xy = [(x + ox, y + oy) for x, y in poly.exterior.coords]
        yield from itertools.pairwise(xy)


def pdf(path, g):
    w, h, ox, oy = positions(g)
    c = Canvas(str(path), pagesize=(w * mm, h * mm), invariant=1)
    c.setTitle("Router template | 1:1")
    c.scale(mm, mm)
    navy = HexColor("#192f43")
    teal = HexColor("#076759")
    c.setStrokeColor(navy)
    c.setFillColor(navy)

    def text(x, y, t, s=3.1, bold=False):
        font = "VeraBold" if bold else "Vera"
        c.setFont(font, min(s, s * (w - x - 15) / stringWidth(t, font, s)))
        c.drawString(x, y, t)

    text(16, h - 17, "CAD WORKSHOP   /   ROUTER GUIDES", 3.2, True)
    text(16, h - 29, "Inset pocket template", 6.6, True)
    text(w - 48, h - 28, "1:1   /   mm", 4.4, True)
    c.setLineWidth(0.35)
    c.line(16, h - 34, w - 16, h - 34)
    cfg = g.config
    x, y, u, v = g.blank.bounds
    text(
        16,
        h - 42,
        f"Stock {u - x:.2f} x {v - y:.2f} x {cfg['thickness_mm']:g} mm      Cutter {cfg['bit_mm']:g} mm      Bushing OD {cfg['bushing_od_mm']:g} mm      Offset {g.offset:g} mm",
    )
    text(
        16,
        h - 49,
        f"Four registration holes, diameter {cfg['registration_mm']:g} mm. Follow solid lines for the template only.",
    )
    if y + oy > 82:
        ax, ay, bx, by = g.opening.bounds
        text(
            30,
            y + oy - 9,
            f"Guide opening {bx - ax:.2f} x {by - ay:.2f} mm    /    allowance {cfg['clearance_mm']:g} mm per side",
            3.2,
            True,
        )
    c.setLineWidth(0.2)
    c.lines([(*a, *b) for a, b in contours(g)])
    for x, y in g.pins:
        a, b = x + ox, y + oy
        c.circle(a, b, cfg["registration_mm"] / 2)
        c.line(a - 2.5, b, a + 2.5, b)
        c.line(a, b - 2.5, a, b + 2.5)
    c.setStrokeColor(teal)
    c.setFillColor(teal)
    c.setLineWidth(0.4)
    c.lines([(*a, *b) for a, b in bars()])
    for x in range(32, 133, 10):
        c.line(x, 44, x, 48)
    for y in range(68, 169, 10):
        c.line(14, y, 18, y)
    text(136, 45, "100 mm / X", 3.2, True)
    c.saveState()
    c.translate(22, 107)
    c.rotate(90)
    text(0, 0, "100 mm / Y", 3.2, True)
    c.restoreState()
    text(16, 32, "PRINT AT ACTUAL SIZE   /   100%", 3.5, True)
    c.setFillColor(navy)
    text(
        16,
        24,
        "Measure both 100 mm bars. Reject a scaled print. Verify the bushing fit and registration on scrap.",
    )
    text(
        16,
        17,
        "Review guide.csv and the pocket preview before fabrication. The center contour is the bushing aperture.",
    )
    c.showPage()
    c.save()
    verify_pdf(path, g)


def verify_pdf(path, g):
    w, h, *_ = positions(g)
    pdf = PdfReader(path)
    texts = pdf_texts(path)
    require(len(pdf.pages) == 1 and len(texts) == 1, "Expected one template sheet")
    page = pdf.pages[0]
    require(
        page.user_unit == 1
        and not page.rotation
        and all(
            dist([float(a) / mm for a in box], (0, 0, w, h)) < 0.01
            for box in (page.mediabox, page.cropbox)
        ),
        "Guide page scale mismatch",
    )
    text = " ".join(texts[0].split())
    require(
        all(t in text for t in ("100 mm / X", "100 mm / Y", "ACTUAL SIZE")),
        "Missing scale instructions",
    )
    lines = list(segments(page))
    expected = bars() + list(contours(g))
    require(len(lines) >= len(expected), "Template geometry missing")
    # ReportLab writes each line independently. Verify both endpoints in page mm.
    for a, b in expected:
        require(
            any(dist(a, x) < 0.002 and dist(b, y) < 0.002 for x, y in lines),
            "Missing or rescaled guide mark",
        )
    ops = Counter(op for _, op in iter_ops(page))
    require(ops[b"c"] == 16, "Missing registration circles")


def svg(path, g):
    x, y, u, v = g.blank.bounds
    scale = min(595 / (u - x), 356 / (v - y))

    def plot(a, b):
        return 346 + scale * (a - (x + u) / 2), 267 - scale * (b - (y + v) / 2)

    def points(shape):
        return " ".join(
            f"{a:.3f},{b:.3f}" for a, b in (plot(*p) for p in shape.exterior.coords)
        )

    c = g.config
    start = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 520" font-family="DejaVu Sans, sans-serif" fill="#193047">
<rect width="960" height="520" rx="12" fill="#f6f9fb"/>
<text x="34" y="42" font-size="23" font-weight="bold">Pocket guide</text>
<text x="915" y="40" text-anchor="end" font-size="16">TOP VIEW  /  mm</text>
<polygon points="{points(g.blank)}" fill="#d8e4ec" stroke="#18394f" stroke-width="2.4"/>
<polygon points="{points(g.opening)}" fill="#ffffff" stroke="#047e76" stroke-width="3.2"/>
<polygon points="{points(g.pocket)}" fill="#ffedd0" stroke="#a34d0c" stroke-dasharray="8 4" stroke-width="2.2"/>"""
    elements = [start]
    for xy in g.pins:
        a, b = plot(*xy)
        elements.append(
            f'<circle cx="{a}" cy="{b}" r="{scale * c["registration_mm"] / 2}" fill="#fff" stroke="#193047" stroke-width="2"/>'
        )
    for i, (label, value) in enumerate(
        (
            ("Guide OD", c["bushing_od_mm"]),
            ("Bit diameter", c["bit_mm"]),
            ("Radial offset", g.offset),
            ("Side allowance", c["clearance_mm"]),
        )
    ):
        py = 115 + i * 85
        elements.append(
            f'<text x="690" y="{py}" font-size="17">{label}</text><text x="690" y="{py + 34}" font-size="25" font-weight="bold">{value:g} mm</text>'
        )
    elements.append(
        '<path d="M34 487h40" stroke="#047e76" stroke-width="4"/><text x="86" y="493" font-size="16">Guide aperture</text><path d="M254 487h40" stroke="#a34d0c" stroke-width="3" stroke-dasharray="8 4"/><text x="306" y="493" font-size="16">Resulting pocket</text><text x="920" y="493" font-size="15" text-anchor="end">Print the 1:1 PDF for scale</text></svg>'
    )
    path.write_text("".join(elements), encoding="utf8")
