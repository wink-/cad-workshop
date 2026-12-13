"""Portable plan and print handoff generated from the verified layouts."""

import csv
from html import escape


def measurements(layout):
    d = layout.dims
    if layout.part == "plate":
        return [
            ("Hole pattern", f"{d['pitch_x_mm']:g} × {d['pitch_y_mm']:g}"),
            ("Corner radius", f"{d['corner_mm']:g}"),
        ]
    if layout.part == "flange":
        return [
            ("Bolt circle", f"Ø {d['bolt_circle_mm']:g}"),
            ("Center bore", f"Ø {d['center_bore_mm']:g}"),
        ]
    if layout.part == "standoff":
        return [("Across flats", f"{layout.depth:g}")]
    if layout.part == "coupon":
        return [("Hole pitch", f"{d['pitch_mm']:g}"), ("Step", f"{d['step_mm']:g}")]
    return [("Outside", f"Ø {layout.width:g}")]


def drawing(name, nominal, printed, profile):
    """Draw the nominal top view. The side table distinguishes CAD from mesh targets."""
    ink, accent, muted, white = "#102e3a", "#007467", "#466572", "#ffffff"
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="660" viewBox="0 0 1200 660">',
        '<rect width="1200" height="660" fill="#f5f7f6"/>',
        '<rect x="780" y="119" width="380" height="445" rx="6" fill="white"/>',
    ]

    def text(x, y, value, size=19, color=ink, weight=400, anchor="start", extra=""):
        out.append(
            f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}" font-family="Open Sans,Arial,sans-serif" text-anchor="{anchor}" {extra}>{escape(str(value))}</text>'
        )

    def line(x, y, x2, y2, color=muted, dash=""):
        out.append(
            f'<line x1="{x}" y1="{y}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="1.4" stroke-dasharray="{dash or "none"}"/>'
        )

    def dimension(x, y, end, vertical=False):
        u, v = (x, end) if vertical else (end, y)
        line(x, y, u, v)
        for i, j in ((x, y), (u, v)):
            line(i - 5, j + 5, i + 5, j - 5)

    text(44, 60, nominal.part.capitalize(), 34, ink, 700)
    text(
        1155,
        57,
        "CAD WORKSHOP     /     NOMINAL PLAN     /     mm",
        16,
        accent,
        700,
        "end",
    )
    line(44, 88, 1156, 88)
    w, d, h = nominal.size
    cx, cy = 420, 363
    s = min(596 / w, 350 / d)
    left, top = cx - s * w / 2, cy - s * d / 2
    style = f'fill="#c1dfd9" stroke="{ink}" stroke-width="2.6"'
    if nominal.polygon:
        points = " ".join(f"{cx + x * s},{cy - y * s}" for x, y in nominal.polygon)
        out.append(f'<polygon points="{points}" {style}/>')
    elif nominal.part == "plate":
        out.append(
            f'<rect x="{left}" y="{top}" width="{w * s}" height="{d * s}" rx="{s * nominal.dims["corner_mm"]}" {style}/>'
        )
    else:
        out.append(f'<circle cx="{cx}" cy="{cy}" r="{s * w / 2}" {style}/>')
    if nominal.part == "flange":
        out.append(
            f'<circle cx="{cx}" cy="{cy}" r="{s * nominal.dims["bolt_circle_mm"] / 2}" stroke="{accent}" fill="none" stroke-dasharray="8 4 2 4"/>'
        )
    for hole in nominal.holes:
        x, y, r = cx + s * hole.x, cy - s * hole.y, s * hole.diameter / 2
        out.append(
            f'<circle cx="{x}" cy="{y}" r="{r}" fill="{white}" stroke="{ink}" stroke-width="2.4"/>'
        )
        line(x - r - 6, y, x + r + 6, y, muted, "6 3")
        line(x, y - r - 6, x, y + r + 6, muted, "6 3")
        if hole.role == "gauge":
            text(
                x, cy + s * d / 2 + 32, f"Ø {hole.diameter:.3f}", 16, ink, 600, "middle"
            )
    dimension(left, top - 28, left + w * s)
    dimension(left - 25, top, top + d * s, True)
    for x in (left, left + w * s):
        line(x, top - 39, x, top - 6)
    for y in (top, top + d * s):
        line(left - 36, y, left - 6, y)
    text(cx, top - 39, f"{w:.3f}", 18, muted, 600, "middle")
    text(
        left - 35,
        cy,
        f"{d:.3f}",
        18,
        muted,
        600,
        "middle",
        f'transform="rotate(-90 {left - 35} {cy})"',
    )
    text(
        808, 161, nominal.hardware.id + "    /    " + nominal.fit + " fit", 24, ink, 700
    )
    line(808, 179, 1131, 179)
    ref = nominal.hardware.clearance(nominal.fit)
    count = sum(hole.role == "fastener" for hole in nominal.holes)
    details = [("Height", f"{h:g}"), *measurements(nominal)]
    if count:
        details.extend(
            [
                ("Through holes", f"{count} × Ø {ref:.4f}"),
                ("Bore tolerance", f"±{nominal.tolerance:g}"),
                ("Mesh bore", f"Ø {printed.holes[-1].diameter:.4f}"),
            ]
        )
    else:
        details.extend(
            [
                ("Read from", "Clipped end"),
                ("Target center", f"Ø {ref:.4f}"),
                ("Mesh center", f"Ø {printed.holes[2].diameter:.4f}"),
            ]
        )
    details.append(("Min. mesh wall", f"{printed.min_web():.3f}"))
    for idx, (label, value) in enumerate(details):
        y = 218 + idx * 44
        text(808, y, label, 18, muted)
        text(1131, y, value, 18, ink, 600, "end")
    text(
        808,
        537,
        f"Print correction   {profile.hole_correction_mm:+.3f} mm",
        18,
        accent,
        600,
    )
    line(44, 588, 1156, 588)
    text(44, 628, name, 16, ink, 600)
    text(
        1156,
        628,
        "Z up    /    Base on bed    /    Do not scale from screen",
        16,
        muted,
        400,
        "end",
    )
    return "\n".join(out + ["</svg>"])


def write_files(folder, name, nominal, printed, profile, profile_name):
    (folder / "review.svg").write_text(
        drawing(name, nominal, printed, profile), encoding="utf8"
    )
    with (folder / "bores.csv").open("w", encoding="utf8", newline="") as stream:
        csvout = csv.writer(stream)
        csvout.writerow(
            [
                "id",
                "purpose",
                "x_mm",
                "y_mm",
                "target_mm",
                "mesh_mm",
                "lower_mm",
                "upper_mm",
                "hardware",
            ]
        )
        for i, (a, b) in enumerate(zip(nominal.holes, printed.holes, strict=True), 1):
            limits = ["", ""]
            if a.role == "fastener":
                limits = [round(a.diameter + x * nominal.tolerance, 6) for x in (-1, 1)]
            csvout.writerow(
                [
                    i,
                    a.role,
                    round(a.x, 6),
                    round(a.y, 6),
                    a.diameter,
                    b.diameter,
                    *limits,
                    nominal.hardware.id if a.role != "center" else "",
                ]
            )
    notes = [
        f"# Print review for {name}",
        "",
        f"Profile `{profile_name}` · {profile.printer} · {profile.material}",
        f"Nozzle {profile.nozzle_mm:g} mm · line width {profile.line_width_mm:g} mm · layer height {profile.layer_mm:g} mm",
        "",
        "1. Confirm the actual machine, available bed, material and slicer preset. The bundled generic profile contains example values.",
        "2. Load print.3mf as geometry at 100%. Use print.stl in millimeters only as a fallback.",
        f"3. Put the flat base at Z = 0, bores vertical. Check the envelope of {' × '.join(f'{x:.3f}' for x in printed.size)} mm.",
        f"4. The mesh already includes {profile.hole_correction_mm:+.3f} mm on fastener or gauge diameters. Avoid applying the same correction again.",
        f"5. Review first layer, seams, hole perimeters, bed exclusion zones, brim and toolpath. The wall check uses {profile.wall_lines} lines and {profile.min_layers} layers as minimum design limits.",
        "6. Check a cooled test print against bores.csv before a batch. The STEP file and review drawing use the design targets.",
        "",
    ]
    if printed.part == "coupon":
        notes += [
            "Read holes from the clipped end, smallest to largest. Measure all five bores under identical conditions. Record measured diameters in that order with cad calibrate."
        ]
    else:
        notes += [
            "Use the hardware ID to select the actual mating part. Check thread, head seating, length, engagement and service loads separately. The clearance holes are unthreaded."
        ]
    (folder / "print.md").write_text("\n".join(notes) + "\n", encoding="utf8")
