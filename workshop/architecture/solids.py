"""Named, measurable STEP bodies and independent intersection checks."""

from math import dist, isclose

from shapely import STRtree

from ..parts.catalog import require
from ..review.delta import volume

PALETTE = {
    "wall": "#f2eade",
    "partition": "#dfdacb",
    "door": "#d38448",
    "window": "#5f9eb1",
    "overhead-door": "#648b93",
    "slab": "#aaa7a1",
    "foundation": "#79858c",
    "roof": "#285e63",
    "roof-infill": "#dfcba9",
    "porch-roof": "#317c79",
    "deck": "#bd8954",
    "porch": "#c39363",
    "handrail": "#814726",
    "guard": "#8ab9b2",
    "electrical-fixture": "#f19224",
    "electrical-route": "#c46a17",
    "plumbing-fixture": "#1674bc",
    "plumbing-route": "#077ab4",
    "terrain": "#b9caa3",
}


def solid(element):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt, gp_Vec
    from build123d import Color, Solid

    poly = BRepBuilderAPI_MakePolygon()
    for pt in element.bottom:
        poly.Add(gp_Pnt(*pt))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire(), True)
    prism = BRepPrimAPI_MakePrism(face.Face(), gp_Vec(*element.vector))
    body = Solid(prism.Shape())
    body.label = element.id
    body.color = Color(int(PALETTE.get(element.role, "#c49163")[1:], 16))
    return body


def write(path, model):
    from build123d import Compound, export_step

    shapes = [solid(e) for e in model.elements]
    require(
        export_step(
            Compound(children=shapes, label="Architecture"), path, write_pcurves=False
        ),
        "STEP export failed",
    )


def clashes(elements, parts):
    """Find positive common volume. Bounding-box contact alone is allowed."""
    import numpy as np

    def _sat(e):
        pts = np.asarray(e.points, dtype=float)
        bot = pts[: len(e.bottom)]
        vec = np.asarray(e.vector, dtype=float)
        edges = np.roll(bot, -1, axis=0) - bot
        raw = np.vstack((np.asarray(e.area_vector, dtype=float)[None, :], np.cross(edges, vec)))
        norms = np.linalg.norm(raw, axis=1)
        axes = []
        for row, norm in zip(raw, norms):
            if norm <= 1e-12:
                continue
            u = row / norm
            if all(abs(float(u @ v)) < 1.0 - 1e-12 for v in axes):
                axes.append(u)
        return pts, (np.array(axes, dtype=float) if axes else np.empty((0, 3), dtype=float))

    candidates = STRtree([p.footprint for p in elements])
    sat_cache = [None] * len(elements)
    conflicts = []
    for i, p in enumerate(elements):
        for j in candidates.query(p.footprint):
            if j <= i:
                continue
            q = elements[j]
            if any(
                min(p.bounds[k + 3], q.bounds[k + 3]) - max(p.bounds[k], q.bounds[k])
                < 1e-5
                for k in range(3)
            ):
                continue
            if p.footprint.intersection(q.footprint).area < 1e-5:
                continue
            if sat_cache[i] is None:
                sat_cache[i] = _sat(p)
            if sat_cache[j] is None:
                sat_cache[j] = _sat(q)
            pts_p, axes_p = sat_cache[i]
            pts_q, axes_q = sat_cache[j]
            if len(axes_p) and len(axes_q):
                axes = np.vstack((axes_p, axes_q))
            else:
                axes = axes_p if len(axes_p) else axes_q
            if len(axes):
                pp = pts_p @ axes.T
                qq = pts_q @ axes.T
                if np.any(
                    (pp.max(axis=0) <= qq.min(axis=0) + 1e-5)
                    | (qq.max(axis=0) <= pp.min(axis=0) + 1e-5)
                ):
                    continue
            overlap = volume(parts[p.id].intersect(parts[q.id]))
            if overlap > 0.01:
                conflicts.append(f"{p.id} / {q.id} ({overlap:.2f} mm³)")
                if len(conflicts) >= 12:
                    return conflicts
    return conflicts


def verify(path, model):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape
    from build123d import import_step

    root = import_step(path)
    parts = {p.label: p for p in root.children}
    require(
        len(root.solids()) == len(parts) == len(model.elements)
        and set(parts) == {e.id for e in model.elements},
        "STEP element identity or count mismatch",
    )
    for element in model.elements:
        item = parts[element.id]
        require(
            item.is_valid
            and len(item.solids()) == 1
            and isclose(item.volume, element.volume, rel_tol=1e-7, abs_tol=0.01),
            f"STEP volume or shape mismatch at {element.id}",
        )
        vmap = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(item.wrapped, TopAbs_VERTEX, vmap)
        actual = []
        for i in range(1, vmap.Extent() + 1):
            pnt = BRep_Tool.Pnt_s(TopoDS.Vertex_s(vmap.FindKey(i)))
            actual.append((pnt.X(), pnt.Y(), pnt.Z()))
        expected = element.points
        require(
            len(expected) == len(actual)
            and all(min(dist(a, b) for b in actual) < 0.001 for a in expected),
            f"STEP location mismatch at {element.id}",
        )
    conflicts = clashes(model.elements, parts)
    require(not conflicts, "Intersecting components: " + ", ".join(conflicts))
    return {"step_solids": len(parts), "clashes": 0}
