"""A self-contained temperature profile for the largest wall assembly."""

from html import escape


def draw(path, section, settings, area, total, u):
    """Film spans are symbolic. Solid layer widths are to scale."""
    colors = {"Substrate": "#fae7cd", "Insulation": "#dff0e9"}
    layers = section["layers"]
    thickness = sum(layer["mm"] for layer in layers)
    temps = [settings.inside_air_c, *section["temperatures_c"], settings.outside_air_c]
    span = max(max(temps) - min(temps), 2)
    mid = (max(temps) + min(temps)) / 2
    low, high = mid - span * 0.55, mid + span * 0.55
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 524" role="img">',
        "<title>Steady opaque-wall heat transfer and air-to-air temperature profile</title>",
        '<rect width="900" height="524" fill="#f8faf9"/>',
        '<g font-family="system-ui,sans-serif" fill="#183746">',
    ]

    def label(x, y, text, size=14, weight=400, anchor="start"):
        svg.append(
            f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}">{escape(text)}</text>'
        )

    def y(t):
        return 415 - 207 * (t - low) / (high - low)

    label(32, 34, "THERMAL   /   OPAQUE EXTERIOR WALLS", 14, 700)
    for x, key, value in (
        (32, "Net wall area", f"{area:,.2f} m²"),
        (318, "Area-weighted U", f"{u:.3g} W/(m² K)"),
        (607, "Outward heat flow", f"{total:,.5g} W"),
    ):
        label(x, 70, key)
        label(x, 99, value, 24, 650)
    svg.append('<path d="M32 119 H868" stroke="#bfcecc"/>')
    label(32, 148, "Temperature profile", 19, 650)
    label(
        868,
        148,
        f"{section['id']}   /   {section['area_m2']:,.2f} m²   /   {thickness:g} mm",
        14,
        500,
        "end",
    )
    left = 189
    xs = [90, left]
    for layer in layers:
        width = 538 * layer["mm"] / thickness
        svg.append(
            f'<rect x="{left}" y="208" width="{width}" height="207" fill="{colors[layer["name"]]}"/>'
        )
        left += width
        xs.append(left)
    xs.append(830)
    for i in range(5):
        value = low + (high - low) * i / 4
        svg.append(
            f'<path stroke="#afc6c5" stroke-opacity=".7" d="M82 {y(value)} H846"/>'
        )
        label(70, y(value) + 4, f"{value:.1f}°", 12, 400, "end")
    for i in range(len(xs) - 1):
        dashed = 'stroke-dasharray="6 5"' if i == 0 or i == len(xs) - 2 else ""
        svg.append(
            f'<path d="M{xs[i]} {y(temps[i])} L{xs[i + 1]} {y(temps[i + 1])}" stroke="#0f5d69" stroke-width="3" {dashed}/>'
        )
    for x, t in zip(xs, temps, strict=True):
        svg.append(f'<circle cx="{x}" cy="{y(t)}" r="4.5" fill="#0f5d69"/>')
    label(90, 188, f"Indoor air {temps[0]:g} °C", 13, 600)
    label(830, 188, f"Outdoor air {temps[-1]:g} °C", 13, 600, "end")
    for i, layer in enumerate(layers):
        x = 90 + 380 * i
        svg.append(
            f'<rect x="{x}" y="440" width="17" height="17" fill="{colors[layer["name"]]}" stroke="#abc2be"/>'
        )
        label(
            x + 27,
            454,
            f"{layer['name']}  ·  {layer['mm']:g} mm  ·  {temps[i + 1]:.2f} to {temps[i + 2]:.2f} °C",
            14,
            550,
        )
    label(
        32,
        498,
        "Solid layers follow the measured wall depth. Dashed spans show the two surface films schematically.",
        13,
    )
    svg.append("</g></svg>")
    path.write_text("\n".join(svg) + "\n", encoding="utf8", newline="\n")
