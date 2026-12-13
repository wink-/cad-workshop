"""Static geometry and trade-offs for the selected print orientation."""

from html import escape

import numpy as np

from .mesh import masks, moments


def draw(path, mesh, rows, selected, best, printer, config):
    ink, muted, teal, gold, line = "#102f40", "#476273", "#087a75", "#e57727", "#d0dfe1"
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="900" viewBox="0 0 1200 900">',
        "<title>FDM orientation and first-layer review</title>",
        '<g font-family="DejaVu Sans, sans-serif">',
    ]

    def text(x, y, value, size=15, fill=ink, bold=False, anchor="start"):
        weight = 700 if bold else 400
        svg.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}" fill="{fill}">{escape(str(value))}</text>'
        )

    def rect(x, y, w, h, fill, stroke="none", radius=0):
        svg.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" stroke="{stroke}" fill="{fill}"/>'
        )

    def shape(points, fill, stroke="none", width=1):
        if not points.size:
            return
        parts = [
            "M" + " ".join(f"{x:.2f},{y:.2f}" for x, y in tri) + "Z" for tri in points
        ]
        svg.append(
            f'<path d="{"".join(parts)}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" stroke-linejoin="round"/>'
        )

    def quantity(value):
        return f"{value:.2f}" if abs(value) < 10000 else f"{value:.3g}"

    rect(0, 0, 1200, 900, "#f1f6f6")
    rect(0, 0, 1200, 112, ink)
    text(36, 38, "CAD WORKSHOP    /    FDM    /    SLICER HANDOFF", 15, "#96dace", True)
    text(34, 83, "Build orientation", 35, "white", True)
    for x, label, value in [
        (505, "EXPORT", selected["orientation"].upper()),
        (724, "FILAMENT", quantity(selected["filament_g"]) + " g"),
        (964, "LENGTH", quantity(selected["filament_m"]) + " m"),
    ]:
        text(x, 39, label, 14, "#96dace", True)
        text(x, 80, value, 26, "white", True)
    _, center, areas = moments(mesh)
    contact, over = masks(mesh, areas, config["overhang_deg"])
    bx, by, _ = printer.build_mm
    w, d, h = np.ptp(mesh, axis=(0, 1))
    for x, width, title in [
        (32, 390, "Bed contact"),
        (438, 390, "Front projection"),
        (844, 324, "Bed placement"),
    ]:
        rect(x, 137, width, 305, "white", line, 10)
        text(x + 20, 171, title, 19, ink, True)
    # Projection views are independently fitted for clarity. Center coordinates remain in bed space.
    scale = min(332 / w, 188 / d)
    xy = (mesh[:, :, :2] - [bx / 2, by / 2]) * [scale, -scale] + [227, 291]
    shape(xy[areas[:, 2] > 0], "#d3e5e7")
    shape(xy[contact], teal)
    shape(xy[over], gold, gold)
    px, py = (center[:2] - [bx / 2, by / 2]) * [scale, -scale] + [227, 291]
    svg.append(
        f'<circle cx="{px}" cy="{py}" r="6" stroke="white" stroke-width="2" fill="{ink}"/>'
    )
    text(227, 422, f"{w:g} × {d:g} mm   /   XY", 15, muted, False, "middle")
    scale = min(332 / w, 180 / h)
    xz = (mesh[:, :, [0, 2]] - [bx / 2, 0]) * [scale, -scale] + [633, 382]
    shape(xz[areas[:, 1] < 0], "#a0c9d6")
    front = (areas[:, 1] < 0) & (mesh[:, :, 1].mean(axis=1) <= by / 2)
    shape(xz[front], "#247e98")
    shape(xz[over], "none", gold, 3)
    rect(460, 382, 346, 2, ink)
    text(
        633,
        422,
        f"{h:g} mm high   /   {selected['layers']} layers",
        15,
        muted,
        False,
        "middle",
    )
    scale = min(270 / bx, 190 / by)
    x0, y0 = 1006 - bx * scale / 2, 290 - by * scale / 2
    gap = printer.margin_mm * scale
    rect(x0, y0, bx * scale, by * scale, "#dce7ea", muted)
    rect(x0 + gap, y0 + gap, bx * scale - 2 * gap, by * scale - 2 * gap, "white", line)
    for i in range(1, 10):
        rect(x0 + i * bx * scale / 10, y0, 0.6, by * scale, line)
        rect(x0, y0 + i * by * scale / 10, bx * scale, 0.6, line)
    shape(
        (mesh[areas[:, 2] > 0, :, :2] - [bx / 2, by / 2]) * [scale, -scale]
        + [1006, 290],
        teal,
    )
    text(
        1006,
        422,
        f"{bx:g} × {by:g}   /   {printer.margin_mm:g} mm margin",
        14,
        muted,
        False,
        "middle",
    )

    for x, color, label in [
        (36, teal, "Contact"),
        (160, gold, "Overhang"),
        (308, ink, "Mass center"),
    ]:
        rect(x, 463, 13, 13, color, "none", 3)
        text(x + 22, 475, label, 14)
    text(
        1166,
        475,
        f"Projection views fit independently   /   {printer.layer_mm:g} mm layer   /   {printer.nozzle_mm:g} mm nozzle",
        14,
        muted,
        False,
        "end",
    )

    rect(32, 498, 1136, 340, "white", line, 10)
    text(54, 533, "Six principal directions", 20, ink, True)
    text(
        1146,
        532,
        f"Lowest score   /   {best['orientation'].upper()}     •     Green row exported",
        15,
        teal,
        True,
        "end",
    )
    columns = [
        (54, "Orientation"),
        (242, "Z mm"),
        (390, "Contact mm²"),
        (535, "Balance mm"),
        (672, "Support g"),
        (800, "Total g"),
        (960, "Score ↓"),
    ]
    for x, label in columns:
        text(x, 571, label, 14, muted, True, "start" if x == 54 else "end")
    for i, row in enumerate(rows):
        y = 605 + 40 * i
        if row is selected:
            rect(43, y - 24, 1114, 35, "#d7f2e8", "none", 5)
        else:
            rect(50, y - 27, 1098, 1, "#e6ebee")
        label = row["orientation"].upper()
        if row["yaw_deg"]:
            label += " ↻"
        text(54, y, label, 15, teal if row is selected else ink, True)
        for (x, _), key in zip(
            columns[1:-1],
            (
                "height_mm",
                "contact_mm2",
                "balance_margin_mm",
                "support_g",
                "filament_g",
            ),
            strict=True,
        ):
            text(x, y, quantity(row[key]), 15, ink, False, "end")
        if row["exclusions"]:
            text(
                1140,
                y,
                "Excluded • " + row["exclusions"].split(" / ")[0],
                15,
                "#a24c1a",
                True,
                "end",
            )
        else:
            text(960, y, f"{row['score']:.2f}", 15, ink, True, "end")
            rect(985, y - 11, 150, 9, "#e1ebee", "none", 4)
            rect(
                985,
                y - 11,
                150 * row["score"] / 130,
                9,
                teal if row is selected else "#6b93a3",
                "none",
                4,
            )

    text(
        34,
        872,
        f"Estimates   /   {config['infill_percent']:.4g}% infill   /   {config['support_percent']:.4g}% support   /   over {config['overhang_deg']:.4g}° from vertical",
        15,
        muted,
    )
    text(
        1167,
        872,
        "Verify placement, supports and fit in the slicer.",
        15,
        ink,
        True,
        "end",
    )
    path.write_text("\n".join([*svg, "</g></svg>"]), encoding="utf8")
