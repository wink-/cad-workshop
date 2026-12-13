"""Dimensioned plan and coordinate schedule in the design's actual XY datum."""

from html import escape


def sheet(plate):
    dark, muted, accent = "#123541", "#466471", "#00746a"
    info = plate.info
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="800" viewBox="0 0 1200 800">',
        '<rect width="1200" height="800" fill="#eff5f3"/>',
        '<rect x="40" y="102" width="700" height="595" rx="8" fill="white"/>',
        f'<rect x="760" y="102" width="400" height="595" rx="8" fill="{dark}"/>',
    ]

    def text(x, y, value, size=15, color=dark, align="start", weight=500):
        svg.append(
            f'<text x="{x}" y="{y}" fill="{color}" text-anchor="{align}" font-family="Open Sans,Arial,sans-serif" font-weight="{weight}" font-size="{size}">{escape(str(value))}</text>'
        )

    def stroke(path, color=accent, width=1.2):
        svg.append(
            f'<path fill="none" stroke="{color}" stroke-width="{width}" d="{path}"/>'
        )

    def dimension(x, y, length, value, angle=0):
        svg.append(f'<g transform="translate({x},{y}) rotate({angle})">')
        stroke(
            f"M0,-9 V25 M0,0 H{length} M{length},-9 V25 M-4,4 l8,-8 M{length - 4},4 l8,-8"
        )
        text(length / 2, -11, f"{value:.3f}", 17, accent, "middle", 600)
        svg.append("</g>")

    text(40, 37, "CAD WORKSHOP    /    FLAT PROFILE", 15, accent, weight=700)
    text(40, 76, info["name"], min(32, 780 / len(info["name"])), dark, weight=700)
    text(1160, 38, "NOMINAL GEOMETRY    /    mm", 15, accent, "end", 700)
    text(
        1160,
        74,
        f"{plate.width:g} × {plate.depth:g} × {plate.height:g} mm",
        21,
        dark,
        "end",
        600,
    )
    text(66, 136, "01   TOP", 14, accent, weight=700)
    left = min(x for x, y in plate.polygon)
    bottom = min(y for x, y in plate.polygon)
    factor = min(566 / plate.width, 358 / plate.depth)
    w, h = plate.width * factor, plate.depth * factor
    x0, y0 = 410 - w / 2, 389 + h / 2

    def point(x, y):
        return x0 + (x - left) * factor, y0 - (y - bottom) * factor

    coords = " ".join(
        f"{a:.3f},{b:.3f}" for a, b in (point(x, y) for x, y in plate.polygon)
    )
    svg.append(
        f'<polygon points="{coords}" fill="#cbe9e3" stroke="{dark}" stroke-width="2.3" stroke-linejoin="round"/>'
    )
    dimension(x0, y0 - h - 31, w, plate.width)
    dimension(x0 - 31, y0, h, plate.depth, -90)
    for i, hole in enumerate(plate.holes, 1):
        x, y = point(hole.x, hole.y)
        r = hole.diameter * factor / 2
        svg.append(
            f'<circle cx="{x}" cy="{y}" r="{r}" fill="white" stroke="{dark}" stroke-width="1.8"/>'
        )
        if r >= 13 and i <= 10:
            text(x, y + 5, i, 15, accent, "middle", 700)
        else:
            stroke(
                f"M{x - r - 4},{y} h{2 * r + 8} M{x},{y - r - 4} v{2 * r + 8}", width=1
            )
    stroke("M66,608 H714", "#ccdbd8")
    text(
        66,
        642,
        f"{len(plate.polygon)} vertices   ·   XY scale {info['scale']:g}   ·   Area {info['area_mm2']:.2f} mm²",
        17,
        dark,
        weight=600,
    )
    text(
        66,
        673,
        f"Lower left of bounds   ({left:g}, {bottom:g}) mm     /     +X right, +Y up",
        15,
        muted,
    )
    pale = "#91e3d3"
    text(
        786, 136, f"02   THROUGH HOLES    /    {len(plate.holes)}", 14, pale, weight=700
    )
    cols = (814, 914, 1014, 1130)
    for x, key in zip(cols, ["ID", "X", "Y", "Ø mm"], strict=True):
        text(x, 180, key, 15, pale, "end", 700)
    stroke("M786,194 H1134", "#496875")
    if not plate.holes:
        text(786, 226, "No through holes", 18, "white")
    for i, hole in enumerate(plate.holes[:10], 1):
        for x, val in zip(
            cols,
            [i, *[f"{n:.3f}" for n in (hole.x, hole.y, hole.diameter)]],
            strict=True,
        ):
            text(x, 188 + i * 34, val, 16, "white", "end")
    if len(plate.holes) > 10:
        text(786, 558, "Full schedule in checks.json", 15, pale)
    if 0 < len(plate.holes) <= 7:
        stroke("M786,475 H1134", "#496875")
        text(786, 507, "HOLE WEB", 14, pale, weight=700)
        text(
            786,
            543,
            f"{info['min_hole_web_mm']:.3f} mm minimum    /    {info['required_wall_mm']:g} required",
            16,
            "white",
        )
    stroke("M786,578 H1134", "#496875")
    text(786, 614, "THICKNESS", 14, pale, weight=700)
    text(786, 660, f"{plate.height:g} mm", 30, "white", weight=700)
    text(40, 738, "Before fabrication", 17, accent, weight=700)
    text(
        40,
        772,
        "Confirm the scale, thickness, contour and each bore against measurements. Use profile.dxf for full-size coordinates.",
        16,
        muted,
    )
    return "\n".join(svg + ["</svg>"])
