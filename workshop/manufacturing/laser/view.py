"""Scaled review of the compensated paths and first sheet, using DXF coordinates."""

from html import escape
from xml.etree import ElementTree

from ...parts.catalog import require

INK = "#173242"
MUTED = "#4b6976"
OUTER = "#b4492e"
INNER = "#007973"


def _text(x, y, text, size=15, color=INK, weight=400, anchor="start"):
    return (
        f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
        f'text-anchor="{anchor}" fill="{color}">{escape(text)}</text>'
    )


def _drawing(bounds, viewport, shapes, margin=None):
    xmin, ymin, xmax, ymax = bounds
    x, y, w, h = viewport
    scale = min(w / (xmax - xmin), h / (ymax - ymin))

    def point(a, b):
        return x + w / 2 + scale * (a - (xmin + xmax) / 2), y + h / 2 - scale * (
            b - (ymin + ymax) / 2
        )

    def rectangle(bounds, radius=0):
        a, b, c, d = bounds
        l, t = point(a, d)
        return (
            f'<rect x="{l}" y="{t}" width="{(c - a) * scale}" '
            f'height="{(d - b) * scale}" rx="{radius * scale}"/>'
        )

    def draw(loop):
        if loop.circle:
            cx, cy = point(*loop.points[0])
            return f'<circle cx="{cx}" cy="{cy}" r="{scale * loop.radius}"/>'
        if loop.radius:
            return rectangle(loop.bounds, loop.radius)
        pts = " ".join(f"{x},{y}" for x, y in (point(*xy) for xy in loop.points))
        return f'<polygon points="{pts}"/>'

    group = []
    stroke = 2.5
    if margin is not None:
        stroke = 1.15
        inset = (xmin + margin, ymin + margin, xmax - margin, ymax - margin)
        group.extend(
            [
                f'<g fill="#f4f8f8" stroke="#506e7a">{rectangle(bounds)}</g>',
                f'<g fill="none" stroke="#8fa9ae" stroke-dasharray="3 4">{rectangle(inset)}</g>',
            ]
        )
    for holes, outline in shapes:
        group.extend(
            [
                f'<g stroke="{OUTER}" stroke-width="{stroke}" fill="#f9eee4">{draw(outline)}</g>',
                f'<g stroke="{INNER}" stroke-width="{stroke}" fill="white">',
                *(draw(h) for h in holes),
                "</g>",
            ]
        )
    return "".join(group)


def _size(loop):
    a, b, c, d = loop.bounds
    return f"{c - a:.6g} × {d - b:.6g} mm"


def _diameters(shape):
    if not shape.holes:
        return "None"
    values = [h.radius * 2 for h in shape.holes]
    lo, hi = min(values), max(values)
    return f"{lo:.6g}–{hi:.6g} mm" if hi - lo > 1e-7 else f"{lo:.6g} mm"


def preview(path, part, cut, config, first, count, length, utilization):
    width, height = config["sheet_mm"]
    kerf = config["kerf_mm"]
    margin = config["edge_margin_mm"]
    spacing = config["spacing_mm"]
    qty = config["quantity"]
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1060" height="832" viewBox="0 0 1060 832" font-family="Arial, sans-serif">',
        "<title>Laser layout review of compensated contours and first stock sheet</title>",
        '<rect width="1060" height="832" fill="#edf3f3"/>',
        f'<rect width="1060" height="96" fill="{INK}"/>',
        _text(32, 39, "LASER   /   FLAT PROFILES", 14, "#9be2d6", 700),
        _text(32, 73, "Cut geometry", 27, "white", 700),
        _text(
            1026,
            42,
            f"{qty} piece{'s' if qty != 1 else ''}   /   {count} sheet{'s' if count != 1 else ''}   /   {length:.4g} m of cut",
            20,
            "white",
            700,
            "end",
        ),
        _text(
            1026,
            70,
            "Scaled preview     ·     DXF model space 1:1 in mm",
            15,
            "#d3e1e4",
            400,
            "end",
        ),
    ]
    for y in (116, 456):
        parts.append(
            f'<rect x="20" y="{y}" width="1020" height="320" rx="10" fill="white"/>'
        )
        parts.append(f'<path d="M615 {y + 22} v276" stroke="#d2dfe2"/>')
    parts.extend(
        [
            _text(46, 151, "Compensated centerlines", 19, INK, 700),
            _text(
                46,
                175,
                f"Finished size   {_size(part.outside)}     ·     Thickness   {part.thickness:.6g} mm",
                14,
                MUTED,
            ),
            _drawing(
                cut.outside.bounds, (50, 199, 533, 212), [(cut.holes, cut.outside)]
            ),
            _text(645, 151, "Kerf allowance", 19, INK, 700),
            _text(645, 175, f"Full width   {kerf:.6g} mm", 14, MUTED),
            _text(645, 211, f"OUTSIDE     +{kerf / 2:.6g} mm", 14, OUTER, 700),
            _text(645, 307, f"BORES     −{kerf / 2:.6g} mm", 14, INNER, 700),
            _text(46, 491, f"Sheet 1 of {count}", 19, INK, 700),
            _text(
                46,
                515,
                f"{width:.6g} × {height:.6g} mm     ·     {len(first)} on this sheet     ·     Dashed edge margin",
                14,
                MUTED,
            ),
            _drawing((0, 0, width, height), (50, 534, 533, 221), first, margin),
            _text(645, 491, "Stock plan", 19, INK, 700),
            _text(645, 515, "All sheets combined   /   net finished area", 14, MUTED),
            _text(645, 561, f"{utilization:.1f}% utilization", 27, INNER, 700),
            '<rect x="645" y="579" width="360" height="8" rx="4" fill="#e2eeee"/>',
            f'<rect x="645" y="579" width="{3.6 * utilization}" height="8" rx="4" fill="{INNER}"/>',
            _text(
                32,
                810,
                "Review only    /    Sheet DXFs already include compensation. Verify kerf and stock before use.",
                15,
                MUTED,
            ),
        ]
    )
    for y, label, value in [
        (239, "Nominal span", _size(part.outside)),
        (265, "Path span", _size(cut.outside)),
        (335, "Nominal Ø", _diameters(part)),
        (361, "Path Ø", _diameters(cut)),
        (400, "Contours per piece", str(len(cut.paths))),
        (626, "Clear edge margin", f"{margin:.6g} mm"),
        (663, "Clear spacing", f"{spacing:.6g} mm"),
        (700, "Minimum web", f"{config['min_web_mm']:.6g} mm"),
        (737, "Quarter turns", "Allowed" if config["rotate"] else "Locked"),
    ]:
        parts.extend(
            [
                _text(645, y, label, 15, MUTED),
                _text(1006, y, value, 15, INK, 700, "end"),
            ]
        )
    path.write_text("".join(parts) + "</svg>", encoding="utf-8")
    root = ElementTree.parse(path).getroot()
    require(root.tag == "{http://www.w3.org/2000/svg}svg", "Invalid laser preview")
