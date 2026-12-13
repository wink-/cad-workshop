"""Standalone flow plots in physical coordinates."""

from html import escape


def plot(flow, bore, r, u, simulation):
    ink = "#113748"
    teal = "#00766b"
    muted = "#4e6973"
    mark = "#b95821"
    svg = [
        '<svg width="1200" height="650" viewBox="0 0 1200 650" xmlns="http://www.w3.org/2000/svg">',
        '<rect width="1200" height="650" fill="#f0f5f4"/>',
        '<rect x="38" y="108" width="610" height="360" rx="8" fill="white"/>',
        '<rect x="664" y="108" width="498" height="360" rx="8" fill="white"/>',
        '<rect x="38" y="488" width="1124" height="104" rx="8" fill="#113748"/>',
    ]

    def text(x, y, value, size=15, color=muted, align="start", weight=500):
        svg.append(
            f'<text x="{x}" y="{y}" fill="{color}" text-anchor="{align}" font-size="{size}" font-family="Open Sans,Arial,sans-serif" font-weight="{weight}">{escape(str(value))}</text>'
        )

    def line(d, color=teal, width=2):
        svg.append(
            f'<path d="{d}" stroke="{color}" stroke-width="{width}" fill="none"/>'
        )

    def dot(x, y):
        svg.append(
            f'<circle cx="{x}" cy="{y}" r="3.8" fill="white" stroke="{mark}" stroke-width="1.8"/>'
        )

    text(38, 38, "CAD WORKSHOP   /   AIRFLOW", 15, teal, weight=700)
    text(
        38,
        80,
        f"Bore {bore['bore_id']}   ·   Ø {bore['diameter_mm']:g} × {bore['length_mm']:g} mm",
        29,
        ink,
        weight=700,
    )
    line("M723,66 h38", teal, 3)
    text(772, 71, "Analytic", 16)
    dot(887, 66)
    text(900, 71, "OpenFOAM" if simulation else "Radial finite volumes", 16)

    def axis(left, right, scale, ymax, title, caption, ticks):
        text(left - 61, 151, title, 19, ink, weight=700)
        for i in range(5):
            y = 398 - i * 51
            line(f"M{left},{y} H{right}", "#ccdbd8", 1)
            text(left - 10, y + 5, f"{i * ymax / 4:.3g}", 13, muted, "end")
        for x in ticks:
            text(scale(x), 422, f"{x:.4g}", 14, ink, "middle")
        text((left + right) / 2, 449, caption, 15, muted, "middle")

    radius = flow.radius * 1000
    length = flow.length * 1000

    def speed_x(x):
        return 371 + 238 * x / radius

    def pressure_x(x):
        return 758 + 368 * x / length

    axis(
        133,
        609,
        speed_x,
        2 * flow.speed,
        "Axial speed  /  m/s",
        "Across the bore (mm)",
        [-radius, -radius / 2, 0, radius / 2, radius],
    )
    axis(
        758,
        1126,
        pressure_x,
        flow.dp,
        "Pressure above outlet  /  Pa",
        "Distance along +Z (mm)",
        [0, length / 4, length / 2, 0.75 * length, length],
    )
    line("M371,194 V398", "#ccdbd8", 1)
    line("M133,398 Q371,-10 609,398", teal, 3)
    line("M758,194 L1126,398", teal, 3)
    positions = simulation["r_m"] if simulation else r[::4]
    speeds = simulation["u_m_s"] if simulation else u[::4]
    for x, y in zip(positions, speeds, strict=True):
        for sign in (-1, 1):
            dot(speed_x(sign * x * 1000), 398 - 204 * y / (2 * flow.speed))
    if simulation:
        for x, y in zip(simulation["z_m"], simulation["p_pa"], strict=True):
            dot(pressure_x(x * 1000), 398 - 204 * y / flow.dp)
    cards = [
        ("PRESSURE DROP", f"{flow.dp:g} Pa"),
        ("MEAN SPEED", f"{flow.speed:.4g} m/s"),
        ("REYNOLDS NUMBER", f"{flow.reynolds:.4g}"),
        ("ANALYTIC FLOW", f"{60000 * flow.rate:.4g} L/min"),
    ]
    for i, (label, value) in enumerate(cards):
        x = 70 + i * 274
        text(x, 526, label, 14, "#94e4d5", weight=700)
        text(x, 564, value, 24, "white", weight=600)
    text(
        38,
        627,
        "Fully developed laminar reference. Real inlet and outlet losses, surface texture and obstructions are excluded.",
        16,
    )
    return "\n".join(svg + ["</svg>"])
