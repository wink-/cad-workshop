"""Draw the time response and plan trajectory from the same checked samples."""

import math
from html import escape


def render(path, leaf, case, samples, records, tips):
    duration, angle, speed = samples[-1]
    plot = [
        """<svg xmlns="http://www.w3.org/2000/svg" width="1180" height="640" viewBox="0 0 1180 640" font-family="DejaVu Sans, sans-serif" fill="#173845">
    <title>Door motion and edge path</title>
    <rect width="1180" height="640" fill="#f2f6f6"/>
    <path fill="#ffffff" d="M36 136H703V532H36Z M723 136H1144V532H723Z"/>
    """
    ]

    def label(x, y, text, size=16, align="start", color="#173845", bold=False):
        weight = 700 if bold else 400
        plot.append(
            f'<text x="{x:g}" y="{y:g}" font-size="{size}" text-anchor="{align}" fill="{color}" font-weight="{weight}">{escape(str(text))}</text>'
        )

    def line(points, color, stroke=2, dash=False):
        coords = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
        extra = 'stroke-dasharray="6 6"' if dash else ""
        plot.append(
            f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="{stroke}" stroke-linejoin="round" {extra}/>'
        )

    def dot(x, y, r, fill):
        plot.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="{fill}"/>')

    teal = "#00736a"
    orange = "#bd641b"
    grey = "#526c78"
    label(38, 40, "CAD WORKSHOP    /    MOTION", 14, color=teal, bold=True)
    label(36, 89, "Hinged door", 34, bold=True)
    label(36, 116, leaf["id"], 17, color=grey)
    for x, key, value in (
        (604, "TARGET", f"{math.degrees(angle):g}°"),
        (805, "ELAPSED", f"{duration:.4g} s"),
        (1007, "EDGE SPEED", f"{speed * case['width_m']:.4g} m/s"),
    ):
        label(x, 60, key, 14, "middle", grey, True)
        label(x, 99, value, 26, "middle", teal, True)

    label(64, 176, "Opening angle (deg)", 18, bold=True)
    label(748, 176, "Free edge in plan", 18, bold=True)
    line([(379, 170), (407, 170)], teal, 3)
    label(416, 175, "Analytical", 14, color=grey)
    if records:
        dot(551, 170, 4, orange)
        label(562, 175, "PyChrono", 14, color=grey)

    def chart(t, a):
        return 112 + 545 * t / duration, 448 - 220 * a / angle

    for i in range(5):
        x, y = chart(duration * i / 4, angle * i / 4)
        line([(112, y), (657, y)], "#d8e4e4", 1)
        line([(x, 228), (x, 448)], "#e6eeee", 1)
        label(
            101,
            y + 5,
            f"{math.degrees(angle) * i / 4:.2f}".rstrip("0").rstrip("."),
            14,
            "end",
            grey,
        )
        label(x, 474, f"{duration * i / 4:.3g}", 14, "middle", grey)
    line([chart(t, a) for t, a, _ in samples], teal, 3)
    if records:
        for t, a, _, _ in records[::20]:
            dot(*chart(t, a), 4, orange)
    label(385, 508, "Time (s)", 15, "middle", grey)

    pivot = leaf["pivot_xy_mm"]
    xs, ys = zip(pivot, *tips)
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    scale = min(310 / (max(xs) - min(xs)), 226 / (max(ys) - min(ys)))

    def plan(xy):
        return 933 + (xy[0] - cx) * scale, 329 - (xy[1] - cy) * scale

    curve = [plan(p) for p in tips]
    p0 = plan(pivot)
    plot.append(
        '<polygon points="'
        + " ".join(f"{x:.2f},{y:.2f}" for x, y in [p0, *curve])
        + '" fill="#e0f1ec"/>'
    )
    line([p0, curve[0]], grey, 3, True)
    line(curve, orange, 2)
    line([p0, curve[-1]], teal, 5)
    dot(*p0, 6, "#173845")
    dot(*curve[-1], 5, orange)
    label(1107, 213, "N ↑", 14, "end", grey, True)
    line([(781, 481), (810, 481)], grey, 2, True)
    label(819, 486, "Closed", 14, color=grey)
    line([(909, 481), (938, 481)], teal, 4)
    label(947, 486, "Open", 14, color=grey)
    dot(1034, 481, 5, "#173845")
    label(1045, 486, "Hinge", 14, color=grey)
    label(
        38,
        574,
        f"Leaf   {leaf['width_mm']:g} × {leaf['height_mm']:g} × {leaf['thickness_mm']:g} mm       /       Driving torque   {case['drive_torque_nm']:g} N m       /       Drag   {case['drag_nm_s_per_rad']:g} N m s/rad",
        17,
        bold=True,
    )
    label(
        38,
        607,
        "Free rotation from rest. Verify leaf mass and swing clearance independently. No latch, stop or contact is modeled.",
        16,
        color=grey,
    )
    path.write_text("".join(plot) + "</svg>", encoding="utf8")
