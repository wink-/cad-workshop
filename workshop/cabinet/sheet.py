"""Dimensioned cabinet elevations and flat-stock key for the review sheet."""

from html import escape

INK = "#163c40"
MUTED = "#41666a"
PIN = "#04736a"
SCREW = "#b7451a"
WOOD = "#e6ba83"


def mm(n):
    return f"{n:.3f}".rstrip("0").rstrip(".")


def sheet(job):
    data = job.data
    w, d, h = job.size
    t = data["thickness_mm"]
    back = data["back_mm"]
    n = data["shelves"]
    spec = data["drilling"]
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1320 860" width="1320" height="860" font-family="Arial, sans-serif">'
    ]
    add = svg.append

    def text(x, y, content, size=16, color=INK, anchor="start", weight=400, rotate=0):
        add(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}" font-weight="{weight}" transform="rotate({rotate} {x} {y})">{escape(str(content))}</text>'
        )

    def box(x, y, width, height, color, stroke="none"):
        add(
            f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="{color}" stroke="{stroke}"/>'
        )

    def line(x, y, x2, y2, color="#cddad6"):
        add(f'<path d="M{x} {y} L{x2} {y2}" stroke="{color}"/>')

    def measure(x, y, length, value, vertical=False):
        add(f'<g transform="translate({x} {y}) rotate({-90 if vertical else 0})">')
        line(0, 0, length, 0, MUTED)
        for end in (0, length):
            line(end, -8, end, 24, MUTED)
            line(end - 4, 4, end + 4, -4, MUTED)
        text(length / 2, -9, mm(value), 16, INK, "middle", 600)
        add("</g>")

    box(0, 0, 1320, 860, "#fbfaf6")
    box(0, 0, 1320, 112, INK)
    text(40, 37, "CAD WORKSHOP    /    CASEWORK     01", 15, "#acd7cb", weight=600)
    text(40, 84, data["name"], min(36, 820 / len(data["name"])), "#fff", weight=600)
    text(
        1280, 44, "  ×  ".join(mm(x) for x in job.size) + " mm", 23, "white", "end", 600
    )
    text(
        1280,
        78,
        f"Width  ×  depth  ×  height     /     {job.mass:.2f} kg in panels (est.)",
        16,
        "#c8ddd6",
        "end",
    )

    # Same scale in both views. Coordinates use the floor as datum.
    s = min(654 / (w + d), 478 / h)
    x = 100 + (654 - s * (w + d)) / 2
    side = x + w * s + 72
    floor = 463 + h * s / 2
    top = floor - h * s
    measure(x, top - 28, w * s, w)
    measure(side, top - 28, d * s, d)
    measure(x - 28, floor, h * s, h, vertical=True)
    line(40, floor + 1, 850, floor + 1, MUTED)
    if back:
        box(x, top, w * s, h * s, "#dcebe7")
        box(side + (d - back) * s, top, back * s, h * s, "#87b5af", INK)
    for panel in job.panels:
        if panel.id == "back":
            continue
        a, _, z = panel.origin
        width, _, height = panel.size
        box(x + a * s, floor - (z + height) * s, width * s, height * s, WOOD, INK)
    z = t
    for clear in job.openings:
        if clear * s > 25 and (w - 2 * t) * s > 120:
            text(
                x + w * s / 2,
                floor - (z + clear / 2) * s + 5,
                mm(clear) + " clear",
                15,
                MUTED,
                "middle",
            )
        z += t + clear
    left = job.panels[0]
    box(side, top, (d - back) * s, h * s, "#f6e3cb", INK)
    for hole in left.holes:
        cx = side + hole.y * s
        cy = floor - hole.z * s
        color = SCREW if hole.through else PIN
        add(
            f'<circle cx="{cx}" cy="{cy}" r="{max(3, hole.diameter * s / 2)}" fill="{color}"/>'
        )
    text(x + w * s / 2, 745, "Front", 17, INK, "middle", 600)
    text(side + d * s / 2, 745, "Left side", 17, INK, "middle", 600)
    text(43, 787, "Clear span   " + mm(w - 2 * t) + " mm", 17, MUTED)
    text(845, 787, "Inside face up    /    Front edge to left", 16, MUTED, "end")

    box(876, 140, 408, 658, "white", "#d3deda")
    text(902, 178, "Panel cuts", 23, weight=600)
    text(1258, 178, str(len(job.panels)) + " pieces", 16, MUTED, "end")
    text(902, 209, "GROUP", 13, MUTED)
    text(1019, 209, "QTY", 13, MUTED, "middle")
    text(1258, 209, "W  ×  H  ×  T   /   mm", 13, MUTED, "end")
    line(902, 221, 1258, 221)
    rows = [("Sides", 2, job.panels[0]), ("Top + base", 2, job.panels[2])]
    if n:
        rows.append(("Shelves", n, job.panels[4]))
    if back:
        rows.append(("Back", 1, job.panels[-1]))
    for i, (name, count, panel) in enumerate(rows):
        y = 250 + i * 36
        text(902, y, name)
        text(1019, y, count, 16, MUTED, "middle")
        lengths = " × ".join(mm(x) for x in panel.stock)
        text(1258, y, lengths, min(17, 340 / len(lengths)), INK, "end", 600)
    for label, key, y in (("Case", "material", 402), ("Back", "back_material", 430)):
        material = data[key] if back or key == "material" else "open"
        text(902, y, label, 15, MUTED)
        text(1258, y, material, min(16, 346 / len(material)), INK, "end")
    line(902, 455, 1258, 455)
    text(902, 492, "Side drilling", 22, weight=600)
    text(1258, 492, "Both panels", 16, MUTED, "end")
    text(902, 524, mm(spec["edge_offset_mm"]) + " mm from front and rear edges")
    text(
        902,
        560,
        "●   8 through   /   Ø" + mm(spec["screw_clearance_mm"]) + " mm",
        16,
        SCREW,
        weight=600,
    )
    if n:
        text(
            902,
            592,
            f"●   {4 * n} blind   /   Ø{mm(spec['pin_diameter_mm'])} × {mm(spec['pin_depth_mm'])} deep",
            16,
            PIN,
            weight=600,
        )
        text(
            902,
            623,
            "Pin centers " + mm(spec["pin_drop_mm"]) + " below shelf undersides",
            15,
            MUTED,
        )
    line(902, 645, 1258, 645)
    text(902, 682, "Assembly", 22, weight=600)
    text(902, 714, "Top and bottom butt between sides")
    if n:
        text(902, 742, f"Shelves   /   {mm(data['side_gap_mm'])} side gap each")
        text(902, 770, f"Setback   /   {mm(data['shelf_setback_mm'])} front and rear")
    line(40, 816, 1284, 816)
    text(
        40,
        843,
        "Review only    /    All dimensions in mm    /    Hole markers enlarged",
        15,
        MUTED,
    )
    text(
        1284,
        843,
        "Check shelf loads, fasteners and wall restraint",
        15,
        SCREW,
        "end",
        600,
    )
    add("</svg>")
    return "\n".join(svg).encode("utf8")
