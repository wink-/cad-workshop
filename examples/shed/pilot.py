"""Rebuild a small CAD exchange test. This is a geometric shell only."""

import json
import math
import xml.etree.ElementTree as ET
from collections import Counter
from zipfile import ZipFile

import ezdxf
from build123d import Align, Box, Mesher, Pos, export_step, import_step
from ezdxf import units

from workshop.exchange import write_3mf

from .preview import review

INCH = 25.4
LOW = (Align.MIN,) * 3


def check(ok, message):
    if not ok:
        raise ValueError(message)


def near(a, b, tol=0.01):
    check(math.isclose(a, b, abs_tol=tol), f"Expected {b}, got {a}")


def inspect_mesh(path, span, gap, expected_volume):
    """Read the actual triangles. Check paired edges, size, opening and volume."""
    with ZipFile(path) as z:
        xml = ET.fromstring(z.read("3D/3dmodel.model"))
    check(xml.get("unit", "millimeter") == "millimeter", "Wrong 3MF unit")
    points = [
        tuple(float(v.get(k)) for k in "xyz") for v in xml.iterfind(".//{*}vertex")
    ]
    axes = list(zip(*points))
    for axis, target in zip(axes, span):
        near(min(axis), 0)
        near(max(axis), target)
    jambs = sorted(
        {x for x, y, z in points if abs(y) < 0.001 and 0.01 < x < span[0] - 0.01}
    )
    check(len(jambs) == 2, "Expected two front jambs")
    near(jambs[1] - jambs[0], gap)
    edges, volume = Counter(), 0.0
    for tri in xml.iterfind(".//{*}triangle"):
        i, j, k = (int(tri.get(n)) for n in ("v1", "v2", "v3"))
        edges.update([(i, j), (j, k), (k, i)])
        (a, b, c), (d, e, f), (g, h, z3) = points[i], points[j], points[k]
        volume += (
            a * (e * z3 - f * h) + b * (f * g - d * z3) + c * (d * h - e * g)
        ) / 6
    check(
        edges and all(n == 1 and edges[v, u] == 1 for (u, v), n in edges.items()),
        "3MF has open edges, duplicate faces or inconsistent winding",
    )
    near(volume, expected_volume, tol=expected_volume * 0.00001)
    return round(jambs[1] - jambs[0], 4)


def build(
    out,
    *,
    width,
    depth,
    wall,
    height,
    floor,
    opening,
    opening_height,
    window,
    sill,
    window_height,
    scale,
):
    check(0 < wall and 0 < floor and scale > 0, "Invalid thickness or scale")
    check(
        0 < opening < width - 2 * wall and 0 < opening_height < height,
        "Opening must fit between corners and below wall top",
    )
    check(
        0 < window < depth - 2 * wall
        and 0 < sill
        and 0 < window_height < height - sill,
        "Window must fit within right wall",
    )
    out.mkdir(parents=True, exist_ok=True)
    W, D, T, H, F, G, J, V, S, R = [
        x * INCH
        for x in (
            width,
            depth,
            wall,
            height,
            floor,
            opening,
            opening_height,
            window,
            sill,
            window_height,
        )
    ]
    a, b = (W - G) / 2, (W + G) / 2
    p, q = (D - V) / 2, (D + V) / 2
    volume = W * D * F + (W * D - (W - 2 * T) * (D - 2 * T)) * H - T * (G * J + V * R)
    shell = Box(W, D, H + F, align=LOW)
    shell -= Pos(T, T, F) * Box(W - 2 * T, D - 2 * T, H + 1, align=LOW)
    shell -= Pos(a, -1, F) * Box(G, T + 2, J, align=LOW)
    shell -= Pos(W - T - 1, p, F + S) * Box(T + 2, V, R, align=LOW)
    check(len(shell.solids()) == 1, "Expected one solid")
    shell = shell.solids()[0]
    shell.label = "Concept shell"
    step = out / "shell.step"
    check(export_step(shell, step), "STEP export failed")
    readback = import_step(step)
    check(readback.is_valid and len(readback.solids()) == 1, "Invalid STEP")
    near(readback.volume, volume, tol=1.0)
    for x, y in zip(readback.bounding_box().size, (W, D, H + F)):
        near(x, y)
    front = sorted(
        {
            round(v.X, 5)
            for v in readback.vertices()
            if abs(v.Y) < 0.001 and 0.01 < v.X < W - 0.01
        }
    )
    check(len(front) == 2, "STEP jambs missing")
    near(front[1] - front[0], G)

    mesh = Mesher()
    mesh.add_shape(shell.scale(1 / scale))
    miniature = out / "miniature.3mf"
    write_3mf(mesh, miniature)
    mesh_gap = inspect_mesh(
        miniature, [x / scale for x in (W, D, H + F)], G / scale, volume / scale**3
    )

    # Horizontal slice through both openings, at a height inside the window.
    check(S < J, "No common plan cut through openings")
    doc = ezdxf.new("R2010", setup=True, units=units.MM)
    model = doc.modelspace()
    for name, color in (("WALL", 7), ("WINDOW", 4), ("DIM", 3)):
        doc.layers.add(name, color=color)
    paths = [
        [
            (a, 0),
            (0, 0),
            (0, D),
            (W, D),
            (W, q),
            (W - T, q),
            (W - T, D - T),
            (T, D - T),
            (T, T),
            (a, T),
        ],
        [(b, 0), (W, 0), (W, p), (W - T, p), (W - T, T), (b, T)],
    ]
    for path in paths:
        model.add_lwpolyline(path, close=True, dxfattribs={"layer": "WALL"})
    for offset in (0.4, 0.6):
        x = W - offset * T
        model.add_line((x, p), (x, q), dxfattribs={"layer": "WINDOW"})
    for first, last, base, angle in [
        ((0, D), (W, D), (0, D + 340), 0),
        ((0, 0), (0, D), (-340, 0), 90),
        ((a, 0), (b, 0), (a, -300), 0),
        ((W, p), (W, q), (W + 300, p), 90),
    ]:
        dim = model.add_linear_dim(
            base=base,
            p1=first,
            p2=last,
            angle=angle,
            dimstyle="EZDXF",
            override={
                "dimtxt": 85,
                "dimasz": 65,
                "dimgap": 25,
                "dimdec": 1,
                "dimlfac": 1,
                "dimscale": 1,
            },
            dxfattribs={"layer": "DIM"},
        )
        dim.render()
    dxf = out / "plan-mm.dxf"
    doc.saveas(dxf)
    reopened = ezdxf.readfile(dxf)
    check(
        reopened.units == units.MM and not reopened.audit().has_errors,
        "DXF audit failed",
    )
    walls = reopened.modelspace().query('LWPOLYLINE[layer=="WALL"]')
    edges = sorted(
        x for path in walls for x, y in path.get_points("xy") if abs(y) < 0.001
    )
    check(len(edges) == 4, "DXF front edges missing")
    near(edges[2] - edges[1], G)
    near(edges[3] - edges[0], W)
    for dim, target in zip(
        reopened.modelspace().query("DIMENSION"), (W, D, G, V), strict=True
    ):
        near(dim.get_measurement(), target)

    results = {
        "step_opening_mm": round(front[1] - front[0], 4),
        "dxf_opening_mm": round(float(edges[2] - edges[1]), 4),
        "miniature_opening_mm": mesh_gap,
        "miniature_scale": scale,
        "miniature_extents_mm": [round(x / scale, 4) for x in (W, D, H + F)],
        "footprint_sq_ft": width * depth / 144,
        "step_solids": len(readback.solids()),
        "step_volume_mm3": round(readback.volume, 3),
        "edge_pairing": "passed",
    }
    (out / "checks.json").write_text(
        json.dumps(results, indent=2) + "\n", encoding="utf8"
    )
    review(out)
    return results
