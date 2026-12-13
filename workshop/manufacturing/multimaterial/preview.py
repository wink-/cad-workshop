"""Depth-tested exploded illustration and vector section from the checked bodies."""

from base64 import b64encode
from html import escape

import cv2
import numpy as np
import shapely

from ...parts.catalog import require
from .partition import normals


def render(rows, meshes):
    """Orthographic projection with a gap only in this illustration."""
    az, el = np.radians([27, 26])
    a, b = np.cos(az), np.sin(az)
    c, d = np.cos(el), np.sin(el)
    basis = np.array([[a, b, 0], [b * d, -a * d, -c], [b * c, -a * c, d]])
    width, height = 1344, 736
    t = np.concatenate(meshes)
    n = normals(t)
    n /= np.linalg.norm(n, axis=1)[:, None]
    palette = [np.frombuffer(bytes.fromhex(row["color"][1:]), np.uint8) for row in rows]
    colors = np.repeat(palette, [len(m) for m in meshes], axis=0)
    light = 0.58 + 0.48 * np.maximum(0, n @ [-0.25, -0.46, 0.85])
    # Reflected highlights keep facets visible even for black filament.
    highlight = np.maximum(0, 1 - colors.max(axis=1) / 50) * (light - 0.52) * 65
    rgb = np.clip(colors * light[:, None] + highlight[:, None], 0, 255).astype(np.uint8)
    projected = t @ basis.T
    # Set the same physical scale on all axes. Offset only the upper body.
    span = np.ptp(projected[:, :, :2], axis=(0, 1))
    scale = min((width - 70) / span[0], (height - 205) / span[1])
    projected *= scale
    projected[len(meshes[0]) :, :, 1] -= 145
    xy = projected[:, :, :2]
    xy += ([width, height - 10] - xy.max(axis=(0, 1)) - xy.min(axis=(0, 1))) / 2
    canvas = np.full((height, width, 3), 255, np.uint8)
    depth = np.full((height, width), -1e15)
    # The camera looks down the local Z axis. Barycentric interpolation handles
    # concave profiles, through holes and hidden surfaces inside a tray.
    for index in np.flatnonzero((n @ basis[2]) > 1e-10):
        tri = projected[index]
        x0, y0 = np.ceil(tri[:, :2].min(0) - 1e-8).astype(int)
        x1, y1 = np.floor(tri[:, :2].max(0) + 1e-8).astype(int) + 1
        if x1 <= x0 or y1 <= y0:
            continue
        p, q, r = tri
        u, v = q - p, r - p
        det = u[0] * v[1] - u[1] * v[0]
        if abs(det) < 1e-10:
            continue
        x = np.arange(x0, x1) - p[0]
        y = np.arange(y0, y1)[:, None] - p[1]
        l1 = (x * v[1] - y * v[0]) / det
        l2 = (y * u[0] - x * u[1]) / det
        z = p[2] + u[2] * l1 + v[2] * l2
        prior = depth[y0:y1, x0:x1]
        mask = (l1 >= -1e-8) & (l2 >= -1e-8) & (l1 + l2 <= 1 + 1e-8) & (z > prior)
        prior[mask] = z[mask]
        canvas[y0:y1, x0:x1][mask] = rgb[index]
    # Trace depth breaks so even white stock stands out on a white sheet.
    outline = (depth > -1e15) & (
        depth - cv2.erode(depth, np.ones((3, 3), np.uint8)) > 7
    )
    canvas[outline] = canvas[outline] * 0.58
    reduced = cv2.resize(
        canvas, (width // 2, height // 2), interpolation=cv2.INTER_AREA
    )
    ok, png = cv2.imencode(".png", cv2.cvtColor(reduced, cv2.COLOR_RGB2BGR))
    require(ok, "Failed to encode the exploded view")
    return b64encode(png).decode("ascii")


def preview(rows, meshes, span, section):
    ink, muted, teal = "#123645", "#496976", "#14706B"
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="1280" height="770" viewBox="0 0 1280 770">',
        "<title>Two material print and shared contact surface</title>",
        '<rect width="1280" height="770" fill="#edf3f2"/>',
        '<rect x="34" y="110" width="718" height="440" rx="10" fill="white"/>',
        '<rect x="770" y="110" width="476" height="440" rx="10" fill="white"/>',
    ]

    def label(x, y, value, size=16, color=muted, weight=500, anchor="start"):
        out.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="Open Sans,Arial,sans-serif" font-weight="{weight}" font-size="{size}" fill="{color}">{escape(str(value))}</text>'
        )

    label(35, 39, "CAD WORKSHOP    /    MULTI-MATERIAL", 15, teal, 700)
    label(34, 81, "Two materials, one print", 32, ink, 700)
    label(1245, 45, "PRINT ENVELOPE", 14, teal, 700, "end")
    label(1245, 79, " × ".join(f"{v:.5g}" for v in span) + " mm", 25, ink, 650, "end")
    label(63, 151, "Exploded view", 21, ink, 700)
    label(724, 151, "Gap shown for clarity", 16, muted, 500, "end")
    out.append(
        f'<image x="57" y="167" width="672" height="368" xlink:href="data:image/png;base64,{render(rows, meshes)}"/>'
    )
    label(798, 151, "Contact face", 21, ink, 700)
    label(1217, 151, f"Z = {rows[1]['z_min_mm']:.5g} mm", 17, teal, 700, "end")
    x0, y0, x1, y1 = section.bounds
    scale = min(386 / (x1 - x0), 236 / (y1 - y0))

    def point(x, y):
        return f"{1008 + (x - (x0 + x1) / 2) * scale:.3f},{316 - (y - (y0 + y1) / 2) * scale:.3f}"

    paths = []
    for polygon in shapely.get_parts(section):
        for ring in (polygon.exterior, *polygon.interiors):
            paths.append("M" + " ".join(point(x, y) for x, y in ring.coords) + "Z")
    out.append(
        f'<path d="{" ".join(paths)}" fill="#d5ece9" stroke="{teal}" stroke-width="1.5" fill-rule="evenodd"/>'
    )
    label(1008, 485, f"{section.area:,.2f} mm² shared area", 20, ink, 700, "middle")
    label(
        1008, 518, "Looking down   ·   +X right   ·   +Y up", 15, muted, 500, "middle"
    )
    for x, row in zip((34, 649), rows, strict=True):
        out.append(
            f'<rect x="{x}" y="568" width="597" height="143" rx="10" fill="white"/>'
        )
        out.append(
            f'<rect x="{x + 22}" y="587" width="26" height="26" rx="5" stroke="#9bb1b9" fill="{row["color"]}"/>'
        )
        if len(row["name"]) + len(row["polymer"]) > 16:
            label(x + 61, 600, f"{row['body']}   ·   {row['polymer']}", 17, ink, 700)
            label(x + 61, 621, row["name"], 15, muted, 500)
        else:
            label(
                x + 61,
                607,
                f"{row['body']}   ·   {row['name']}   {row['polymer']}",
                17,
                ink,
                700,
            )
        label(
            x + 574,
            607,
            f"Z {row['z_min_mm']:.5g}–{row['z_max_mm']:.5g} mm",
            15,
            muted,
            500,
            "end",
        )
        cost = row["solid_cost"]
        price = f"{cost:.2f}" if cost < 100000 else f"{cost:.4g}"
        cells = [
            ("SOLID MASS", f"{row['solid_g']:.4g} g"),
            ("FILAMENT", f"{row['solid_filament_m']:.4g} m"),
            ("STOCK COST", f"{row['currency']} {price}"),
        ]
        for i, (title, value) in enumerate(cells):
            label(x + 23 + i * 182, 647, title, 14, teal, 700)
            label(
                x + 23 + i * 182, 686, value, 23 if len(value) <= 12 else 18, ink, 650
            )
    label(
        35,
        747,
        "Solid equivalents only. Check material mapping, actual layer boundaries, infill, supports and purge in your slicer.",
        16,
    )
    return "\n".join(out + ["</svg>"])
