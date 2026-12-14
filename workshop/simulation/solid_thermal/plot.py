"""SVG temperature profile comparing 1D screening, temperature limit and 3D FEM."""

from html import escape

import numpy as np

INK = "#133b3a"
TEAL = "#137564"
AMBER = "#b95318"
MUTED = "#48635f"


def plot(case, profile, levels=()):
    """Return UTF-8 SVG bytes showing temperature along X and the max_temp_c limit."""
    x = np.asarray(profile["x_mm"], dtype=float)
    t = np.asarray(profile["temp_c"], dtype=float)
    length = float(x[-1])
    t_max = float(case["max_temp_c"])
    t_amb = float(case["ambient_c"])
    candidates = [float(t.min()), float(t.max()), t_max, t_amb]
    if levels:
        fine = levels[-1]
        candidates.extend([float(fine.temperature.min()), float(fine.temperature.max())])
    raw_lo = min(candidates)
    raw_hi = max(candidates)
    span_t = max(raw_hi - raw_lo, 2.0)
    lo = raw_lo - 0.08 * span_t
    hi = raw_hi + 0.12 * span_t

    left, right = 110.0, 798.0
    top, bottom = 128.0, 358.0
    width = right - left
    height = bottom - top

    def py(temp):
        return bottom - height * (temp - lo) / (hi - lo)

    def px(dist):
        return left + width * dist / length

    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="840" height="440" viewBox="0 0 840 440" font-family="Arial, sans-serif">'
    ]
    add = svg.append

    def text(x_pos, y_pos, value, size=16, color=INK, anchor="start", weight=400):
        add(
            f'<text x="{x_pos:.2f}" y="{y_pos:.2f}" font-size="{size}" fill="{color}" text-anchor="{anchor}" font-weight="{weight}">{escape(str(value))}</text>'
        )

    def line(x1, y1, x2, y2, color="#cbdcd8", weight=1.0, dash=""):
        extra = f' stroke-dasharray="{dash}"' if dash else ""
        add(
            f'<path d="M{x1:.2f} {y1:.2f} L{x2:.2f} {y2:.2f}" fill="none" stroke="{color}" stroke-width="{weight}"{extra}/>'
        )

    add('<rect width="840" height="440" fill="#fff"/>')
    text(22, 34, "Steady-state thermal profile", 25, weight=600)
    text(
        815,
        34,
        f"{case['heat_load_w']:g} W at X-min  /  h = {case['convection_w_m2k']:g} W/(m²·K)  /  {length:g} mm",
        16,
        MUTED,
        "end",
    )
    line(22, 64, 58, 64, TEAL, 4)
    text(68, 70, "1D conduction–convection", 16, TEAL)
    line(310, 64, 346, 64, AMBER, 2.4, "7 5")
    text(356, 70, f"Limit ({t_max:g} °C)", 16, AMBER)
    if levels:
        text(814, 70, "●   Fine 3D mesh (40 bins)", 16, AMBER, "end")

    text(22, 108, "Temperature (°C)", 18, weight=600)
    for i in range(5):
        val = lo + (hi - lo) * i / 4.0
        y_line = py(val)
        line(left, y_line, right, y_line)
        text(98, y_line + 5, f"{val:.4g}", 14, MUTED, "end")
    for i in range(5):
        x_line = left + width * i / 4.0
        line(x_line, bottom, x_line, top)
        text(x_line, bottom + 26, f"{i * length / 4.0:.4g}", 15, MUTED, "middle")

    pts = " ".join(f"{px(xx):.2f},{py(tt):.2f}" for xx, tt in zip(x, t, strict=True))
    add(f'<polygon points="{left:.2f},{bottom:.2f} {pts} {right:.2f},{bottom:.2f}" fill="#e5f3ee"/>')
    add(f'<polyline points="{pts}" fill="none" stroke="{TEAL}" stroke-width="3"/>')

    y_limit = py(t_max)
    line(left, y_limit, right, y_limit, AMBER, 2.2, "7 5")
    text(right - 6, y_limit - 8, f"Max limit {t_max:g} °C", 13, AMBER, "end", 600)

    if levels:
        fine = levels[-1]
        x0 = float(case["bounds"][0][0])
        xx = fine.grid.points[:, 0] - x0
        yy = fine.temperature
        bins = np.clip(np.floor(xx * 40.0 / length), 0, 39)
        for i in range(40):
            keep = np.flatnonzero(bins == i)
            if len(keep):
                idx = keep[np.argmax(yy[keep])]
                add(
                    f'<circle cx="{px(xx[idx]):.2f}" cy="{py(yy[idx]):.2f}" r="3.8" fill="{AMBER}" stroke="white"/>'
                )

    text(454, 418, "Distance from heated X-min face (mm)", 16, MUTED, "middle")
    add("</svg>")
    return ("\n".join(svg) + "\n").encode("utf8")
