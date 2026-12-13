"""Interactive local review using exact world edges and triangulated planar faces."""

import json
from itertools import pairwise

import numpy as np
from shapely import Polygon, constrained_delaunay_triangles

from ..buildings.viewer import page
from . import site
from .solids import PALETTE


def rgb(role):
    s = PALETTE.get(role, "#c89462")
    return [round(int(s[i : i + 2], 16) / 255, 4) for i in (1, 3, 5)]


def mesh(e):
    n = len(e.bottom)
    # Drop the most nearly normal axis. Map all projected triangles back to
    # source vertices, retaining actual abrupt changes of plane as pickable edges.
    xy = np.delete(np.array(e.bottom), np.argmax(abs(e.area_vector)), axis=1)
    index = {tuple(pt): i for i, pt in enumerate(xy)}
    faces = []
    edges = []
    for t in constrained_delaunay_triangles(Polygon(xy)).geoms:
        a, b, c = (index[p] for p in list(t.exterior.coords)[:3])
        faces.extend([[a, b, c], [a + n, c + n, b + n]])
    for i in range(n):
        j = (i + 1) % n
        edges.extend([[i, j], [i + n, j + n], [i, i + n]])
        faces.extend([[i, j, i + n], [i + n, j, j + n]])
    size = " × ".join(f"{e.bounds[i + 3] - e.bounds[i]:g}" for i in range(3))
    return {
        "id": e.id,
        "level": e.level,
        "role": e.role,
        "color": rgb(e.role),
        "points": e.points,
        "edges": edges,
        "faces": faces,
        "detail": f"{e.id}   /   {e.level}   /   {e.role}   /   {e.material}   ·   {size} mm",
    }


def html(model):
    meshes = [mesh(e) for e in model.elements]
    # Keep the active floor edges visible while isolating service routes.
    for level in sorted({row["level"] for row in model.tables["fixtures.csv"]}):
        lev = model.levels[level]
        pts = [(x, y, lev.z) for x, y in lev.outline]
        edges = [[i, (i + 1) % len(pts)] for i in range(len(pts))]
        for row in model.tables["walls.csv"]:
            if row["level"] == level and row["kind"] == "partition":
                edges.append([len(pts), len(pts) + 1])
                pts.extend(
                    [
                        (row["x1_mm"], row["y1_mm"], lev.z),
                        (row["x2_mm"], row["y2_mm"], lev.z),
                    ]
                )
        meshes.append(
            {
                "level": "",
                "role": "context",
                "points": pts,
                "edges": edges,
                "faces": [],
                "detail": f"{level} floor outline",
            }
        )
    triangles = site.terrain(model)
    if triangles:
        meshes.append(
            {
                "level": "",
                "role": "terrain",
                "color": rgb("terrain"),
                "points": [p for t in triangles for p in t],
                "faces": [[i, i + 1, i + 2] for i in range(0, 3 * len(triangles), 3)],
                "edges": [],
                "detail": "Terrain · interpolated from site observations",
            }
        )
    plan = site.plan(model)
    if plan:
        for k in ("boundary", "buildable"):
            g = plan[k]
            if g.is_empty:
                continue
            for shape in getattr(g, "geoms", [g]):
                if shape.geom_type != "Polygon":
                    continue
                pts = [
                    (x, y, min(l.z for l in model.levels.values()) + 2)
                    for x, y in shape.exterior.coords
                ]
                meshes.append(
                    {
                        "level": "",
                        "role": "terrain",
                        "points": pts,
                        "faces": [],
                        "edges": list(pairwise(range(len(pts)))),
                        "detail": k,
                    }
                )
    net = sum(row["net_m2"] for row in model.tables["levels.csv"])
    return page(
        json.dumps([meshes], separators=(",", ":"), allow_nan=False),
        model.data.get("title", model.data["name"]),
        f"{model.level_label}   /   {net:.2f} m² net   /   {len(model.elements)} components",
    ).encode("utf8")
