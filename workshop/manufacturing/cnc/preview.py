"""Top projection with stock dimensions, setup coordinates and depth details."""

from html import escape

from shapely import Point, Polygon, box


def draw(path, s, c):
    w, d, h = s.stock
    part = s.part
    over = c["clamp_overhang_mm"]
    scale = min(652 / (w + 2 * over), 300 / d)
    x0 = 430 - w * scale / 2
    y0 = 325 + d * scale / 2
    ink = "#153249"
    muted = "#4a6679"
    blue = "#1163a1"
    light = "#dce5e9"
    paper = "#f6f8fa"
    stock = "#e3edf0"
    back = "#b5c4ce"
    clamp = "#f2a04e"
    teal = "#96d8c7"
    groove = "#40576a"
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="810" viewBox="0 0 1200 810">',
        "<title>Flat milling fixture and feature depths in millimetres</title>",
        '<g font-family="DejaVu Sans, sans-serif">',
    ]

    def rect(x, y, a, b, fill="white", edge="none", r=0):
        svg.append(
            f'<rect x="{x}" y="{y}" width="{a}" height="{b}" fill="{fill}" stroke="{edge}" rx="{r}"/>'
        )

    def line(x, y, a, b, color=muted, width=1):
        svg.append(
            f'<path d="M{x} {y}L{a} {b}" stroke="{color}" stroke-width="{width}"/>'
        )

    def text(x, y, value, size=15, color=ink, bold=False, anchor="start", rotate=0):
        svg.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{700 if bold else 400}" fill="{color}" text-anchor="{anchor}" transform="rotate({rotate} {x} {y})">{escape(value)}</text>'
        )

    def fmt(value):
        return f"{value:.3f}".rstrip("0").rstrip(".")

    rect(0, 0, 1200, 810, paper)
    rect(0, 0, 1200, 73, ink)
    text(30, 46, "CNC    /    Flat milling setup", 26, "white", True)
    text(
        1170,
        44,
        "REVIEW ONLY      •      ALL DIMENSIONS IN mm",
        15,
        "#c0e0eb",
        True,
        "end",
    )
    rect(22, 93, 769, 461, "white", light, 10)
    text(46, 124, "01    Top view", 19, ink, True)
    text(
        767,
        123,
        "Datum on stock top    /    +X right, +Y up, +Z toward viewer",
        14,
        muted,
        False,
        "end",
    )

    # Overall stock dimensions and front-left origin.
    right = x0 + w * scale
    top = y0 - d * scale
    left = x0 - over * scale
    for x in (x0, right):
        line(x, top - 10, x, top - 26)
        line(x - 4, top - 14, x + 4, top - 22)
    line(x0, top - 18, right, top - 18)
    label = fmt(w)
    cover = len(label) * 11 + 12
    rect(430 - cover / 2, top - 30, cover, 24)
    text(430, top - 12, label, 16, ink, True, "middle")
    for y in (y0, top):
        line(left - 9, y, left - 25, y)
        line(left - 21, y + 4, left - 13, y - 4)
    line(left - 17, y0, left - 17, top)
    label = fmt(d)
    cover = len(label) * 11 + 12
    rect(left - 29, 325 - cover / 2, 24, cover)
    text(left - 12, 325, label, 16, ink, True, "middle", -90)

    rect(left, top, (w + 2 * over) * scale, d * scale, back)
    rect(x0, top, w * scale, d * scale, stock, ink)
    for x, y, width, depth in s.clamps:
        rect(
            x0 + scale * x,
            y0 - scale * (y + depth),
            width * scale,
            depth * scale,
            clamp,
            "#af6129",
        )
    dx, dy, _ = s.translation
    if part.polygon:
        vertices = [
            (x0 + (x + dx) * scale, y0 - (y + dy) * scale) for x, y in part.polygon
        ]
        footprint = Polygon(vertices)
        points = " ".join(f"{x},{y}" for x, y in vertices)
        shape = f'<polygon points="{points}"'
    else:
        a, b = part.width * scale, part.depth * scale
        radius = part.dims.get("corner_mm", part.width / 2) * scale
        if "corner_mm" in part.dims:
            footprint = box(
                430 - a / 2 + radius,
                325 - b / 2 + radius,
                430 + a / 2 - radius,
                325 + b / 2 - radius,
            ).buffer(radius)
        else:
            footprint = Point(430, 325).buffer(radius)
        shape = f'<rect x="{430 - a / 2}" y="{325 - b / 2}" width="{a}" height="{b}" rx="{radius}"'
    svg.append(
        f'{shape} fill="{teal}" stroke="{groove}" stroke-linejoin="round" stroke-width="{2 * c["tool_diameter_mm"] * scale}"/>'
    )
    svg.append(f'{shape} fill="{teal}"/>')
    circles = [
        (x0 + h.x * scale, y0 - h.y * scale, h.diameter * scale / 2) for h in s.holes
    ]
    for x, y, radius in circles:
        svg.append(
            f'<circle cx="{x}" cy="{y}" r="{radius}" fill="white" stroke="{blue}" stroke-width="1.6"/>'
        )
        if radius >= 5:
            line(x - 4, y, x + 4, y, blue)
            line(x, y - 4, x, y + 4, blue)
    # Label only the schedule excerpt. Suppress callouts that would obscure geometry.
    reserved = [Point(x, y).buffer(r + 2) for x, y, r in circles]
    for index, (x, y, r) in enumerate(circles[:4], 1):
        for left, middle in (
            (x, y - r - 13),
            (x, y + r + 13),
            (x + r + 22, y),
            (x - r - 22, y),
        ):
            cell = box(left - 17, middle - 9, left + 17, middle + 9)
            if footprint.contains(cell) and all(
                cell.disjoint(region) for region in reserved
            ):
                text(left, middle + 4, f"H{index:02d}", 12, ink, True, "middle")
                reserved.append(cell)
                break
    svg.append(f'<circle cx="{x0}" cy="{y0}" r="5" fill="{blue}"/>')
    line(x0, y0, x0, y0 + 12, blue, 1.5)
    text(x0, y0 + 29, "XYZ 0", 14, blue, True, "middle")
    for x, color, label in [
        (47, back, "Backing"),
        (166, stock, "Stock"),
        (263, clamp, "Clamps"),
        (380, teal, "Part"),
        (464, groove, "Groove"),
        (579, blue, "Bore rim"),
    ]:
        rect(x, 522, 16, 13, color)
        text(x + 23, 534, label, 14)

    rect(811, 93, 367, 461, "white", light, 10)
    text(833, 124, "02    Setup dimensions", 19, ink, True)
    details = (
        ("Stock", f"{fmt(w)} × {fmt(d)} × {fmt(h)}"),
        ("Finished XY", f"{fmt(part.width)} × {fmt(part.depth)}"),
        ("Margins X / Y", f"{fmt(c['margin_x_mm'])} / {fmt(c['margin_y_mm'])}"),
        ("Backing thickness", fmt(c["backing_mm"])),
        ("Clamp overlap", fmt(c["clamp_overlap_mm"])),
        ("Clamp height", fmt(c["clamp_height_mm"])),
        ("Clearance plane", f"Z +{fmt(c['clearance_plane_mm'])}"),
        ("Flat mill", f"Ø{fmt(c['tool_diameter_mm'])}"),
        ("Flute / stickout", f"{fmt(c['flute_mm'])} / {fmt(c['stickout_mm'])}"),
        ("Holder", f"Ø{fmt(c['holder_diameter_mm'])}"),
        ("Cutter to clamps", fmt(s.clearance["Tool to clamp X gap (mm)"])),
        ("Required clearance", fmt(c["clearance_mm"])),
    )
    for i, (label, value) in enumerate(details):
        y = 160 + i * 33
        if i in (0, 4, 7, 10):
            line(833, y - 22, 1156, y - 22, light)
        text(833, y, label, 14, muted)
        text(1156, y, value, 14, ink, True, "end")

    rect(22, 574, 769, 214, "white", light, 10)
    text(46, 607, "03    Depth details", 19, ink, True)
    text(
        767,
        606,
        "Schematic sections    /    Z decreases into stock",
        14,
        muted,
        False,
        "end",
    )
    for i in range(1 + bool(s.holes)):
        x = 47 + i * 373
        rect(x, 650, 138, 55, stock)
        rect(x, 705, 138, 29, back)
        if i == 0:
            rect(x + 68, 650, 32, 45, groove)
            rect(x, 650, 68, 55, teal)
            rect(x + 68, 695, 32, 10, clamp)
            text(x + 157, 663, "Perimeter groove", 16, ink, True)
            text(x + 157, 692, f"Bottom Z −{fmt(s.perimeter_depth)}")
            text(x + 157, 720, f"Retain {fmt(c['skin_mm'])} skin")
        else:
            rect(x + 40, 650, 58, 66, "white")
            line(x + 40, 650, x + 40, 716, blue, 2)
            line(x + 98, 650, x + 98, 716, blue, 2)
            text(x + 157, 663, "Through bores", 16, ink, True)
            text(x + 157, 692, f"Bottom Z −{fmt(s.bore_depth)}")
            text(x + 157, 720, f"Into backing {fmt(c['breakthrough_mm'])}")
    text(
        46,
        767,
        "Keep the perimeter skin intact until the part has independent support for separation.",
        14,
        muted,
    )

    rect(811, 574, 367, 214, "white", light, 10)
    text(833, 607, f"04    Bore schedule   /   {len(s.holes)}", 19, ink, True)

    def row(y, values, color):
        for x, v in zip((879, 970, 1064, 1156), values, strict=True):
            text(x, y, v, 14, color, False, "end")

    row(637, ("ID", "X", "Y", "Ø"), muted)
    line(833, 646, 1156, 646, light)
    for index, hole in enumerate(s.holes[:4], 1):
        row(
            645 + 23 * index,
            (f"H{index:02d}", fmt(hole.x), fmt(hole.y), fmt(hole.diameter)),
            ink,
        )
    text(833, 770, "Full feature list in operations.csv", 14, muted)
    svg.append("</g></svg>")
    path.write_text("\n".join(svg), encoding="utf8", newline="\n")
