"""A common distance axis for the independent beam and local finite-element results."""

from html import escape

import numpy as np

from .calculix import load_vector, locations, mises

INK = "#133b3a"
TEAL = "#137564"
AMBER = "#b95318"
MUTED = "#48635f"


def plot(case, stations, levels):
    x, u, s = stations
    length = x[-1]
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="840" height="538" viewBox="0 0 840 538" font-family="Arial, sans-serif">'
    ]
    add = svg.append

    def text(px, py, value, size=17, color=INK, anchor="start", weight=400):
        add(
            f'<text x="{px}" y="{py}" font-size="{size}" fill="{color}" text-anchor="{anchor}" font-weight="{weight}">{escape(str(value))}</text>'
        )

    def line(x1, y1, x2, y2, color="#cbdcd8", weight=1):
        add(
            f'<path d="M{x1} {y1} L{x2} {y2}" fill="none" stroke="{color}" stroke-width="{weight}"/>'
        )

    add('<rect width="840" height="538" fill="#fff"/>')
    text(22, 32, "Cantilever response", 26, weight=600)
    text(
        815,
        32,
        f"{case['load_n']:g} N along {case['direction'].upper()}   /   {length:g} mm span",
        18,
        MUTED,
        "end",
    )
    line(22, 62, 58, 62, TEAL, 4)
    text(69, 68, "Gross rectangular section", 17, TEAL)
    bands = [None, None]
    if levels:
        text(814, 68, "●   Fine mesh   /   Local peaks in 40 bins", 17, AMBER, "end")
        fine = levels[-1]
        x0 = case["bounds"][0][0]
        disp = fine.displacement @ (load_vector(case) / case["load_n"])
        bands = [
            (fine.grid.points[:, 0] - x0, disp),
            (locations(fine.grid)[:, :, 0].ravel() - x0, mises(fine.stress).ravel()),
        ]

    for j, (label, curve) in enumerate(
        (("Displacement along load  /  mm", u), ("Normal stress  /  MPa", s))
    ):
        y0 = 252 + 205 * j
        peak = curve.max()
        if levels:
            peak = max(peak, bands[j][1].max())
            if j:
                label = "Stress  /  MPa    ·    Gross normal and local von Mises"
        text(22, y0 - 144, label, 18, weight=600)
        for i in range(3):
            y = y0 - 60 * i
            line(110, y, 798, y)
            text(99, y + 5, f"{i * peak / 2:.3g}", 15, MUTED, "end")
        for i in range(5):
            px = 110 + 172 * i
            line(px, y0, px, y0 - 120)
            if j:
                text(px, y0 + 24, f"{i * length / 4:.4g}", 16, MUTED, "middle")
        points = " ".join(
            f"{110 + 688 * xx / length:.2f},{y0 - 120 * v / peak:.2f}"
            for xx, v in zip(x, curve)
        )
        add(f'<polygon points="110,{y0} {points} 798,{y0}" fill="#e5f3ee"/>')
        add(
            f'<polyline points="{points}" fill="none" stroke="{TEAL}" stroke-width="3"/>'
        )
        if levels:
            xx, yy = bands[j]
            bins = np.clip(np.floor(xx * 40 / length), 0, 39)
            for i in range(40):
                keep = np.flatnonzero(bins == i)
                if len(keep):
                    idx = keep[np.argmax(yy[keep])]
                    if yy[idx] >= 0:
                        add(
                            f'<circle cx="{110 + 688 * xx[idx] / length:.2f}" cy="{y0 - 120 * yy[idx] / peak:.2f}" r="4" fill="{AMBER}" stroke="white"/>'
                        )
    text(456, 518, "Distance from fixed end (mm)", 17, MUTED, "middle")
    add("</svg>")
    return "\n".join(svg).encode("utf8")
