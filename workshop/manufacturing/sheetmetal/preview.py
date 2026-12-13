"""Dimensioned blank and true YZ section through the center of the web."""

from html import escape

INK = "#143739"
GREEN = "#006c65"
GRAY = "#506566"
GUIDE = "#9eb4b0"
ORANGE = "#ac4516"


def preview(p):
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="754" viewBox="0 0 1120 754" font-family="Arial,sans-serif">',
        "<title>Flat development and folded section in millimeters</title>",
        '<rect width="1120" height="754" fill="white"/>',
    ]
    add = svg.append

    def text(x, y, value, size=17, color=INK, weight=400, anchor="start", rotate=False):
        transform = f' transform="rotate(-90 {x} {y})"' if rotate else ""
        add(
            f'<text x="{x}" y="{y}"{transform} text-anchor="{anchor}" font-size="{size}" font-weight="{weight}" fill="{color}">{escape(str(value))}</text>'
        )

    def line(x, y, u, v, color=GUIDE, w=1, dash=""):
        style = f' stroke-dasharray="{dash}"' if dash else ""
        add(
            f'<path d="M{x},{y} L{u},{v}" fill="none" stroke="{color}" stroke-width="{w}"{style}/>'
        )

    def horizontal(x1, x2, y, dim):
        line(x1, y, x2, y)
        for x in (x1, x2):
            line(x, y - 7, x, y + 7)
            line(x - 4, y + 4, x + 4, y - 4, INK, 1.5)
        text((x1 + x2) / 2, y - 8, f"{dim:.2f}", 17, INK, 600, "middle")

    def vertical(x, y1, y2, dim):
        line(x, y1, x, y2)
        for y in (y1, y2):
            line(x - 7, y, x + 7, y)
            line(x - 4, y + 4, x + 4, y - 4, INK, 1.5)
        text(x - 9, (y1 + y2) / 2, f"{dim:.2f}", 17, INK, 600, "middle", True)

    text(34, 47, "Sheet metal", 30, INK, 700)
    text(
        1086,
        44,
        f"{len(p.bends)} × 90° UP     /     {p.t:g} mm stock     /     All dimensions in mm",
        18,
        GREEN,
        600,
        "end",
    )
    line(34, 71, 1086, 71)
    line(552, 92, 552, 640)
    text(34, 110, "01    Flat pattern", 21, INK, 600)
    text(519, 108, "XY   /   +Y up", 16, GRAY, 400, "end")
    low, high = p.limits()
    s = min(334 / p.web.width, 402 / p.depth())

    def X(x):
        return 273 + s * x

    def Y(y):
        return 372 - s * (y - (high + low) / 2)

    left, right = X(-p.web.width / 2), X(p.web.width / 2)
    horizontal(left, right, Y(high) - 25, p.web.width)
    vertical(left - 28, Y(high), Y(low), p.depth())
    # Show the exact DXF contour including the four rounded shoulders.
    outline = p.outline()
    segments = [f"M{X(outline[0][0])},{Y(outline[0][1])}"]
    radius = p.web.dims["corner_mm"] * s
    for (x, y, _), (_, _, q) in zip(outline[1:] + outline[:1], outline, strict=True):
        prefix = f"A{radius} {radius} 0 0 0 " if q else "L"
        segments.append(f"{prefix}{X(x)},{Y(y)}")
    path = " ".join(segments) + " Z"
    add(
        f'<path d="{path}" fill="#e4f4f0" stroke="{GREEN}" stroke-width="2.4" stroke-linejoin="round"/>'
    )
    a, b = X(-p.span / 2), X(p.span / 2)
    for bend in p.bends:
        y = Y(bend.side * p.line)
        add(
            f'<rect x="{a}" y="{y - s * p.allowance / 2}" width="{b - a}" height="{s * p.allowance}" fill="#ffdab2"/>'
        )
        line(a, y, b + 23, y, ORANGE, 2, "8 5")
        text(b + 30, y + 5, bend.name, 16, ORANGE, 600)
    for h in p.web.holes:
        x, y = X(h.x), Y(h.y)
        r = h.diameter * s / 2
        add(
            f'<circle cx="{x}" cy="{y}" r="{r}" fill="white" stroke="{GREEN}" stroke-width="2"/>'
        )
        line(x - r - 4, y, x + r + 4, y, GRAY)
        line(x, y - r - 4, x, y + r + 4, GRAY)
    line(X(0) - 10, Y(0), X(0) + 10, Y(0), GREEN, 1.6)
    line(X(0), Y(0) - 10, X(0), Y(0) + 10, GREEN, 1.6)
    text(
        273,
        611,
        f"{len(p.web.holes)} × Ø{p.web.holes[0].diameter:g} through     /     {p.web.dims['pitch_x_mm']:g} × {p.web.dims['pitch_y_mm']:g} pitch",
        17,
        INK,
        600,
        "middle",
    )
    text(
        273,
        637,
        "Origin at web center   ·   X right   ·   +Z toward viewer",
        15,
        GRAY,
        400,
        "middle",
    )

    text(586, 110, "02    Folded section", 21, INK, 600)
    text(1086, 108, "YZ   /   +Z up", 16, GRAY, 400, "end")
    low, high = p.limits(True)
    s = min(348 / p.depth(True), 160 / p.height)

    def H(y):
        return 815 + s * (y - (low + high) / 2)

    def V(z):
        return 232 - s * (z - p.height / 2)

    def at(y, z):
        return f"{H(y)},{V(z)}"

    def arc(r, sweep, y, z):
        return f"A{r * s} {r * s} 0 0 {sweep} {at(y, z)}"

    ro, r = p.outer, p.radius
    legs = {b.side: b.leg for b in p.bends}
    neg = low + ro if -1 in legs else low
    pos = high - ro if 1 in legs else high
    outline = [f"M{at(neg, 0)} L{at(pos, 0)}"]
    if 1 in legs:
        top = ro + legs[1]
        outline.extend(
            [
                arc(ro, 0, high, ro),
                f"L{at(high, top)} L{at(pos + r, top)} L{at(pos + r, ro)}",
                arc(r, 1, pos, p.t),
            ]
        )
    else:
        outline.append(f"L{at(pos, p.t)}")
    outline.append(f"L{at(neg, p.t)}")
    if -1 in legs:
        top = ro + legs[-1]
        outline.extend(
            [
                arc(r, 1, neg - r, ro),
                f"L{at(neg - r, top)} L{at(low, top)} L{at(low, ro)}",
                arc(ro, 0, neg, 0),
            ]
        )
    path = " ".join(outline) + " Z"
    add(
        f'<path d="{path}" fill="#97d9cc" stroke="{GREEN}" stroke-width="2.1" stroke-linejoin="round"/>'
    )
    horizontal(H(low), H(high), V(0) + 33, p.depth(True))
    vertical(H(high) + 42, V(p.height), V(0), p.height)
    text(586, 381, "03    Bend schedule", 21, INK, 600)
    positions = [586, 780, 922, 1084]

    def row(y, values, color=INK, size=17):
        for i, (x, label) in enumerate(zip(positions, values, strict=True)):
            text(x, y, label, size, color, 600, "end" if i else "start")

    row(416, ["END", "LINE Y", "LEG", "HEIGHT"], GRAY, 14)
    line(586, 427, 1086, 427)
    for i, bend in enumerate(p.bends):
        row(
            451 + i * 31,
            [
                bend.name,
                f"{bend.side * p.line:+.3f}",
                f"{bend.leg:.2f}",
                f"{p.outer + bend.leg:.2f}",
            ],
        )
    line(586, 495, 1086, 495)
    text(
        586,
        524,
        f"Inside R{p.radius:g}   ·   K {p.k:g}   ·   Bend length {p.span:g} mm",
        17,
        GREEN,
        600,
    )
    text(
        586,
        554,
        f"Allowance {p.allowance:.3f}   /   Deduction {p.deduction:.3f} per bend",
    )
    text(586, 584, f"Minimum hole edge to tangent   {min(map(p.gap, p.web.holes)):.3f}")
    text(
        586,
        614,
        "Leg starts at the vertical tangent. Height starts at Z = 0.",
        15,
        GRAY,
    )
    text(586, 637, "Line Y is measured from the original web center.", 15, GRAY)
    line(34, 662, 1086, 662)
    line(35, 696, 73, 696, GREEN, 3)
    text(83, 702, "Cut contour", 17, GREEN, 600)
    line(241, 696, 288, 696, ORANGE, 2, "8 4")
    text(298, 702, "Bend up", 17, ORANGE, 600)
    add('<rect x="448" y="687" width="40" height="16" fill="#ffdab2"/>')
    text(499, 702, "Bend zone", 17, INK, 600)
    text(
        1086,
        702,
        "Separate view scales   /   Do not scale drawing",
        16,
        GRAY,
        400,
        "end",
    )
    text(
        34,
        735,
        "Review only. Use cut.dxf for the developed contour. Check material, tool access and bend coupons before fabrication.",
        16,
        GRAY,
    )
    add("</svg>")
    return "\n".join(svg)
