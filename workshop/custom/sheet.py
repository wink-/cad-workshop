"""Three hidden-line projections of the actual solid, with nominal dimensions."""

from html import escape


def paths(body, eye, up, cx, cy, width, height, hidden=False):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line

    visible, obscured = body.project_to_viewport(eye, viewport_up=up, look_at=(0, 0, 0))

    def sample(edges):
        for edge in edges:
            curve = BRepAdaptor_Curve(edge.wrapped)
            u0, u1 = curve.FirstParameter(), curve.LastParameter()
            count = 1 if curve.GetType() == GeomAbs_Line else 24
            pts = []
            for i in range(count + 1):
                pt = curve.Value(u0 + (u1 - u0) * i / count)
                pts.append((pt.X(), pt.Y()))
            yield pts

    front = list(sample(visible))
    points = [p for line in front for p in line]
    xmin = min(p[0] for p in points)
    xmax = max(p[0] for p in points)
    ymin = min(p[1] for p in points)
    ymax = max(p[1] for p in points)
    scale = min(width / (xmax - xmin), height / (ymax - ymin))
    w, h = (xmax - xmin) * scale, (ymax - ymin) * scale
    x0, y0 = cx - w / 2 - xmin * scale, cy - h / 2 + ymax * scale

    def path(lines):
        return " ".join(
            "M"
            + " ".join(f"{x0 + px * scale:.2f},{y0 - py * scale:.2f}" for px, py in line)
            for line in lines
        )

    return path(front), path(sample(obscured)) if hidden else "", w, h


def sheet(design):
    ink, muted, accent = "#102e3a", "#496572", "#007567"
    result = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="840" viewBox="0 0 1200 840">',
        '<rect width="1200" height="840" fill="#f1f5f4"/>',
        '<rect x="40" y="98" width="596" height="566" rx="8" fill="white"/>',
        '<rect x="652" y="98" width="508" height="328" rx="8" fill="#102e3a"/>',
        '<rect x="652" y="442" width="508" height="222" rx="8" fill="white"/>',
    ]
    info = design.info
    width, depth, height = info["envelope_mm"]

    def text(x, y, label, size=15, color=muted, anchor="start", weight=600, angle=0):
        result.append(
            f'<text x="{x}" y="{y}" font-family="Open Sans,Arial,sans-serif" font-weight="{weight}" font-size="{size}" fill="{color}" text-anchor="{anchor}" transform="rotate({angle} {x} {y})">{escape(str(label))}</text>'
        )

    def line(d, color, width, dash="none"):
        if d:
            result.append(
                f'<path d="{d}" fill="none" stroke="{color}" stroke-dasharray="{dash}" stroke-linecap="round" stroke-linejoin="round" stroke-width="{width}"/>'
            )

    def dim(x, y, length, value, vertical=False):
        result.append(
            f'<g transform="translate({x},{y}) rotate({-90 if vertical else 0})">'
        )
        line(
            f"M0,-10 V26 M0,0 H{length} M{length},-10 V26 M-5,5 l10,-10 M{length - 5},5 l10,-10",
            accent,
            1.2,
        )
        text(length / 2, -10, f"{value:g}", 17, accent, "middle")
        result.append("</g>")

    text(40, 34, "CAD WORKSHOP    /    CUSTOM PART", 14, accent)
    name = info["name"]
    text(40, 76, name, min(32, 900 / len(name)), ink, weight=700)
    text(1160, 40, "NOMINAL GEOMETRY    /    mm", 15, accent, "end")
    text(
        1160,
        73,
        f"{len(info['features'])} features    ·    {width:g} × {depth:g} × {height:g} mm",
        19,
        ink,
        "end",
    )

    text(66, 132, "01   TOP", 14, accent)
    top, _, w, h = paths(design.body, (0, 0, 1), (0, 1, 0), 360, 380, 478, 354)
    line(top, ink, 2)
    dim(360 - w / 2, 380 - h / 2 - 32, w, width)
    dim(360 - w / 2 - 32, 380 + h / 2, h, depth, True)
    holes = info["through_bores"]
    for hole in holes.values():
        xy = hole["xy"]
        low = design.body.bounding_box().min
        x = 360 - w / 2 + (xy[0] - low.X) * w / width
        y = 380 + h / 2 - (xy[1] - low.Y) * h / depth
        r = hole["diameter"] / 2 * w / width + 6
        line(f"M{x - r},{y} h{2 * r} M{x},{y - r} v{2 * r}", accent, 1, "6 2")
    diameters = {hole["diameter"] for hole in holes.values()}
    bore_detail = (
        f"{len(holes)} × Ø {next(iter(diameters)):g} mm"
        if len(diameters) == 1
        else str(len(holes))
    )
    text(66, 608, f"Vertical through bores     {bore_detail}", 18, ink)
    text(66, 638, f"Volume     {info['volume_mm3'] / 1000:.3f} cm³", 17)
    text(678, 132, "02   AXONOMETRIC", 14, "#8ce6d5")
    iso, *_ = paths(design.body, (1, -1.4, 1.2), (0, 0, 1), 906, 274, 442, 254)
    line(iso, "#d1fff8", 1.65)
    text(678, 476, "03   FRONT", 14, accent)
    front, hidden, w, h = paths(
        design.body, (0, -1, 0), (0, 0, 1), 928, 562, 388, 146, True
    )
    line(hidden, "#82a19e", 1.2, "5 4")
    line(front, ink, 1.8)
    dim(928 - w / 2 - 32, 562 + h / 2, h, height, True)

    e = info["estimate"]
    text(40, 709, "PRINT ESTIMATE", 14, accent)
    text(1160, 709, info["profile"], 15, muted, "end")
    line("M40,724 H1160", "#bed1cd", 1)
    items = [
        ("Part", f"{e['part_mass_g']:g} g"),
        ("Filament", f"{e['filament_g']:g} g"),
        ("Duration", f"{e['time_min']:g} min"),
        ("Total", f"{e['currency']} {e['total_cost']:.2f}"),
    ]
    for i, (label, value) in enumerate(items):
        x = 40 + i * 284
        text(x, 756, label)
        text(x, 785, value, min(23, 310 / len(value)), ink)
    text(
        40,
        821,
        "Views are independently fitted. Verify walls, fits, supports, material use and time in your slicer.",
        15,
    )
    return "\n".join(result + ["</svg>"])
