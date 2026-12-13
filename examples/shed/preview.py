"""A review sheet for this rectangular pilot, drawn from the DXF and 3MF files."""

import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import ezdxf
import numpy as np


def review(out: Path):
    result = json.loads((out / "checks.json").read_text())
    cad = ezdxf.readfile(out / "plan-mm.dxf").modelspace()
    w, d, gap, window = [i.get_measurement() for i in cad.query("DIMENSION")]
    ink, mint, grey = "#122e3a", "#007969", "#536c77"
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="660" viewBox="0 0 1280 660">',
        '<rect width="1280" height="660" fill="#f7f8f5"/>',
    ]

    def txt(x, y, value, size=18, color=ink, bold=500, anchor="middle", extra=""):
        svg.append(
            f'<text x="{x}" y="{y}" fill="{color}" font-family="Open Sans,Arial,sans-serif" font-size="{size}" font-weight="{bold}" text-anchor="{anchor}" {extra}>{value}</text>'
        )

    def line(x, y, u, v, col=grey, t=1.5):
        svg.append(f'<path d="M{x} {y} L{u} {v}" stroke="{col}" stroke-width="{t}"/>')

    def poly(points, col, stroke="none", t=0):
        xy = " ".join(f"{x:.3f},{y:.3f}" for x, y in points)
        svg.append(
            f'<polygon points="{xy}" fill="{col}" stroke="{stroke}" stroke-width="{t}" stroke-linejoin="round"/>'
        )

    txt(55, 59, "Shed shell", 36, ink, 700, "start")
    txt(
        1224,
        56,
        "CAD PILOT    /    GEOMETRY REVIEW",
        16,
        mint,
        700,
        "end",
        'letter-spacing="2"',
    )
    line(55, 85, 1225, 85, ink, 2)
    line(604, 110, 604, 564, "#cbd6d6")
    txt(55, 130, "01    Floor plan", 22, ink, 700, "start")
    txt(553, 130, "DXF   /   full size", 17, grey, 500, "end")
    txt(653, 130, "02    Open-top model", 22, ink, 700, "start")
    txt(1225, 130, f"3MF   /   1:{result['miniature_scale']}", 17, grey, 500, "end")
    s = min(320 / d, 342 / w)
    left, top = 310 - w * s / 2, 355 - d * s / 2
    right, bottom = left + w * s, top + d * s

    def plan(x, y):
        return left + s * x, bottom - s * y

    for lw in cad.query("LWPOLYLINE"):
        poly([plan(x, y) for x, y in lw.get_points("xy")], ink)
    for ln in cad.query('LINE[layer=="WINDOW"]'):
        line(
            *plan(ln.dxf.start.x, ln.dxf.start.y),
            *plan(ln.dxf.end.x, ln.dxf.end.y),
            mint,
            2,
        )

    def hdim(x1, x2, y, label, col, above):
        line(x1, y, x2, y, col)
        for x in (x1, x2):
            line(x - 5, y + 5, x + 5, y - 5, col, 2)
            line(x, y - 10, x, y + 10, col, 1)
        txt((x1 + x2) / 2, y + (-8 if above else 24), label, 17, col, 700)

    hdim(left, right, top - 16, f"{w / 304.8:g} ft", grey, True)
    hdim(
        310 - s * gap / 2,
        310 + s * gap / 2,
        bottom + 16,
        f"{gap / 304.8:g} ft",
        mint,
        False,
    )
    line(left - 19, top, left - 19, bottom)
    for y in (top, bottom):
        line(left - 29, y, left - 9, y)
        line(left - 24, y + 5, left - 14, y - 5, grey, 2)
    txt(
        left - 28,
        355,
        f"{d / 304.8:g} ft",
        17,
        grey,
        700,
        extra=f'transform="rotate(-90 {left - 28} 355)"',
    )
    txt(310, 354, f"{result['footprint_sq_ft']:g} ft²", 24, ink, 700)
    txt(310, 380, "footprint", 16, grey)
    line(310 - s * gap / 2, bottom, 310 + s * gap / 2, bottom, mint, 4)
    with ZipFile(out / "miniature.3mf") as z:
        doc = ET.fromstring(z.read("3D/3dmodel.model"))
    pts = np.array(
        [[float(v.get(a)) for a in "xyz"] for v in doc.iterfind(".//{*}vertex")]
    )
    span = pts.max(axis=0)
    # Orthographic camera from the front right. The shell has only axis-aligned faces.
    proj = pts @ np.array([[0.8, 0.30], [0.6, -0.40], [0, -0.8660254]])
    proj -= (proj.max(axis=0) + proj.min(axis=0)) / 2
    proj *= min(500 / np.ptp(proj[:, 0]), 397 / np.ptp(proj[:, 1]))
    proj += [941, 357]
    faces = []
    for tri in doc.iterfind(".//{*}triangle"):
        ids = [int(tri.get(attr)) for attr in ("v1", "v2", "v3")]
        r, u, v = pts[ids]
        normal = np.cross(u - r, v - r)
        if normal @ [0.6, -0.8, 0.58] <= 0:
            continue
        # Floor, interior, sills and jambs, exterior, wall tops.
        if normal[2] > 0:
            if r[2] == span[2]:
                order, col = 6, "#bce9dc"
            elif r[2] < span[2] * 0.2:
                order, col = 0, "#f1ddbd"
            else:
                order, col = 3, "#ade4d4"
        elif normal[0] > 0:
            if r[0] == span[0]:
                order, col = 5, "#407785"
            elif r[0] < span[0] * 0.1:
                order, col = 1, "#598996"
            else:
                order, col = 3, "#31626c"
        else:
            if r[1] == 0:
                order, col = 5, "#71acac"
            elif r[1] > span[1] * 0.9:
                order, col = 1, "#8dc6be"
            else:
                order, col = 3, "#538782"
        faces.append((order, col, ids))
    for layer in range(7):
        edges = set()
        for order, col, ids in faces:
            if order != layer:
                continue
            poly(proj[ids], col, col, 1)
            for i, j in zip(ids, ids[1:] + ids[:1]):
                edges.symmetric_difference_update({(col, *sorted((i, j)))})
        for _, i, j in sorted(edges):
            line(*proj[i], *proj[j], ink, 1.6)
    line(55, 586, 1225, 586, "#acbfc1")
    txt(55, 627, "Front opening", 18, ink, 700, "start")
    txt(238, 627, f"{gap:,.1f} mm full size", 18, mint, 700, "start")
    txt(
        548,
        627,
        f"{result['miniature_opening_mm']:g} mm at 1:{result['miniature_scale']}",
        18,
        mint,
        700,
        "start",
    )
    txt(1225, 627, "Concept only  /  Not for construction", 17, grey, 500, "end")
    (out / "review.svg").write_text("\n".join(svg + ["</svg>"]), encoding="utf-8")
