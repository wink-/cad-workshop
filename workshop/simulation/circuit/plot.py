"""Standalone SVG visualization for circuit DC power dissipation and AC Bode response."""

from __future__ import annotations

import math
from html import escape


def draw(solved: dict, *, native: dict | None = None) -> str:
    ink = "#113748"
    teal = "#00766b"
    muted = "#4e6973"
    accent = "#b95821"
    warn = "#b45309"

    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="650" viewBox="0 0 1200 650" role="img">',
        "<title>Circuit operating point, heat load and frequency response</title>",
        '<rect width="1200" height="650" fill="#f0f5f4"/>',
        '<rect x="38" y="108" width="548" height="360" rx="8" fill="white"/>',
        '<rect x="604" y="108" width="558" height="360" rx="8" fill="white"/>',
        '<rect x="38" y="488" width="1124" height="104" rx="8" fill="#113748"/>',
    ]

    def text(x, y, value, size=15, color=muted, anchor="start", weight=500):
        svg.append(
            f'<text x="{x:.2f}" y="{y:.2f}" fill="{color}" text-anchor="{anchor}" '
            f'font-size="{size}" font-family="system-ui,Arial,sans-serif" font-weight="{weight}">'
            f"{escape(str(value))}</text>"
        )

    def line(d, color=teal, width=2.0, dash="none"):
        svg.append(
            f'<path d="{d}" stroke="{color}" stroke-width="{width}" stroke-dasharray="{dash}" fill="none"/>'
        )

    text(38, 38, "CAD WORKSHOP   /   CIRCUIT SIMULATION", 14, teal, weight=700)
    subtitle = (
        f"ngspice {native['version']} + MNA"
        if native
        else "Modified Nodal Analysis (MNA)"
    )
    text(38, 78, subtitle, 28, ink, weight=700)
    text(
        1162,
        74,
        f"Total heat load (solid_thermal input): {solved['total_heat_load_w']:.4g} W",
        16,
        ink,
        "end",
        600,
    )

    # Left panel: Component power dissipation (mW)
    text(62, 146, "Dissipated Power by Component (mW)", 18, ink, weight=700)
    dissipative = [
        c for c in solved["components"] if c["type"] in ("R", "C", "L")
    ] or solved["components"]
    shown = dissipative[:8]
    max_mw = max((abs(c["power_w"]) * 1000.0 for c in shown), default=1.0)
    if max_mw <= 0:
        max_mw = 1.0
    bar_x0 = 165.0
    bar_max_w = 340.0
    row_h = min(34.0, 260.0 / max(1, len(shown)))
    for idx, comp in enumerate(shown):
        y = 182.0 + idx * row_h
        mw = abs(comp["power_w"]) * 1000.0
        w = max(2.0, bar_max_w * mw / max_mw)
        color = warn if comp.get("over_limit") else teal
        text(bar_x0 - 12, y + 15, comp["id"], 13, ink, "end", 600)
        svg.append(
            f'<rect x="{bar_x0:.2f}" y="{y:.2f}" width="{w:.2f}" height="18" rx="3" fill="{color}"/>'
        )
        text(bar_x0 + w + 8, y + 15, f"{mw:.3g} mW", 12, muted, "start", 500)

    # Right panel: AC Bode plot if reactive, else DC node voltages
    ac = solved.get("ac")
    if ac:
        text(
            628,
            146,
            f"AC Magnitude Response at {ac['output_node']} (dB)",
            18,
            ink,
            weight=700,
        )
        left, right, top, bottom = 688.0, 1124.0, 188.0, 404.0
        gains = ac["gain_db"]
        freqs = ac["frequencies_hz"]
        g_max = max(max(gains), 0.0) + 3.0
        g_min = min(min(gains), g_max - 20.0)
        if g_max - g_min < 6.0:
            g_min = g_max - 12.0
        log_f0 = math.log10(freqs[0])
        log_f1 = math.log10(freqs[-1])

        def px(f: float) -> float:
            return left + (right - left) * (math.log10(f) - log_f0) / (log_f1 - log_f0)

        def py(g: float) -> float:
            return bottom - (bottom - top) * (g - g_min) / (g_max - g_min)

        for i in range(5):
            gv = g_min + (g_max - g_min) * i / 4.0
            yy = py(gv)
            line(f"M{left:.1f},{yy:.1f} H{right:.1f}", "#d7e3e0", 1.0)
            text(left - 10, yy + 4, f"{gv:.1f}", 12, muted, "end")

        dec0 = math.ceil(log_f0)
        dec1 = math.floor(log_f1)
        for d in range(dec0, dec1 + 1):
            xx = px(10.0**d)
            line(f"M{xx:.1f},{top:.1f} V{bottom:.1f}", "#e5eeec", 1.0)
            text(xx, bottom + 20, f"1e{d}", 12, ink, "middle")
        text((left + right) / 2, bottom + 44, "Frequency (Hz, log scale)", 13, muted, "middle")

        path_pts = " ".join(
            f"{'M' if i == 0 else 'L'}{px(f):.2f},{py(g):.2f}"
            for i, (f, g) in enumerate(zip(freqs, gains, strict=True))
        )
        line(path_pts, teal, 2.8)

        bw = ac.get("bandwidth_3db_hz")
        if bw is not None and freqs[0] <= bw <= freqs[-1]:
            bx = px(bw)
            by = py(ac["peak_gain_db"] - 3.0)
            line(f"M{bx:.1f},{top:.1f} V{bottom:.1f}", accent, 1.4, "5 4")
            svg.append(
                f'<circle cx="{bx:.2f}" cy="{by:.2f}" r="4.5" fill="white" stroke="{accent}" stroke-width="2"/>'
            )
            text(bx + 6, top + 14, f"f(-3dB) = {bw:.4g} Hz", 12, accent, "start", 700)
    else:
        text(628, 146, "DC Node Voltages (V)", 18, ink, weight=700)
        nodes = [(k, v) for k, v in sorted(solved["nodes"].items()) if k != "0"][:8]
        v_max = max((abs(v) for _, v in nodes), default=1.0) or 1.0
        for idx, (nname, vval) in enumerate(nodes):
            y = 182.0 + idx * 32.0
            w = max(2.0, 320.0 * abs(vval) / v_max)
            text(725, y + 15, nname, 13, ink, "end", 600)
            svg.append(
                f'<rect x="735" y="{y:.2f}" width="{w:.2f}" height="18" rx="3" fill="{teal}"/>'
            )
            text(745 + w, y + 15, f"{vval:.4g} V", 12, muted, "start", 500)

    peak_v = max((abs(v) for v in solved["nodes"].values()), default=0.0)
    bw_label = (
        f"{ac['bandwidth_3db_hz']:.4g} Hz"
        if ac and ac.get("bandwidth_3db_hz") is not None
        else ("AC (no -3dB)" if ac else "DC resistive")
    )
    cards = [
        ("TOTAL HEAT LOAD", f"{solved['total_heat_load_w']:.4g} W"),
        ("PEAK NODE VOLTAGE", f"{peak_v:.4g} V"),
        ("POWER BALANCE ERR", f"{solved['power_balance_error_w']:.2e} W"),
        ("BANDWIDTH / MODE", bw_label),
    ]
    for i, (label, value) in enumerate(cards):
        x = 70 + i * 274
        text(x, 526, label, 13, "#94e4d5", weight=700)
        text(x, 564, value, 22, "white", weight=600)

    text(
        38,
        626,
        "Ideal linear lumped elements (V, I, R, C, L). Couple total_heat_load_w into enclosure thermal checks; verify physical rails on hardware.",
        14,
        muted,
    )
    svg.append("</svg>")
    return "\n".join(svg) + "\n"
