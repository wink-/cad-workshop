"""Named panel solids with exact through and blind side holes."""

import json
import math

from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape
from build123d import (
    Color,
    Compound,
    Plane,
    Pos,
    Solid,
    export_step,
    import_step,
)

from ..buildings import viewer
from ..parts.catalog import require
from ..review.assembly import Item
from ..review.model import mesh
from .sheet import mm

_BOX_FACES = (
    (0, 3, 2),
    (0, 2, 1),
    (4, 5, 6),
    (4, 6, 7),
    (0, 1, 5),
    (0, 5, 4),
    (2, 3, 7),
    (2, 7, 6),
    (0, 4, 7),
    (0, 7, 3),
    (1, 2, 6),
    (1, 6, 5),
)
_BOX_EDGES = (
    (0, 1),
    (1, 2),
    (2, 3),
    (3, 0),
    (4, 5),
    (5, 6),
    (6, 7),
    (7, 4),
    (0, 4),
    (1, 5),
    (2, 6),
    (3, 7),
)


def body(panel):
    solid = Pos(*panel.origin) * Solid.make_box(*panel.size)
    cutters = []
    for hole in panel.holes:
        start, axis = panel.axis(hole)
        # Start just outside the inside face, then stop precisely at the blind floor.
        plane = Plane(origin=(start[0] - axis[0], *start[1:]), z_dir=axis)
        length = hole.depth + (2 if hole.through else 1)
        cutters.append(Solid.make_cylinder(hole.diameter / 2, length, plane))
    if cutters:
        solid = solid.cut(*cutters)
    require(solid.is_valid and len(solid.solids()) == 1, "Invalid panel geometry")
    solid.label = panel.id
    solid.color = Color(
        {"left": "burlywood", "right": "burlywood", "back": "cadetblue"}.get(
            panel.id, "wheat"
        )
    )
    return solid


def write(folder, job):
    shapes = [body(panel) for panel in job.panels]
    require(
        export_step(
            Compound(children=shapes, label="Cabinet"),
            folder / "model.step",
            write_pcurves=False,
        ),
        "Could not export cabinet STEP",
    )
    models = []
    width, depth, height = job.size
    spread = max(width, height, depth) * 0.14
    for panel, shape in zip(job.panels, shapes):
        role = {"back": "model", "left": "joist", "right": "joist"}.get(
            panel.id, "gable"
        )
        if not panel.holes:
            x0, y0, z0 = panel.origin
            sx, sy, sz = panel.size
            rx0, ry0, rz0 = round(x0, 6), round(y0, 6), round(z0, 6)
            rx1, ry1, rz1 = round(x0 + sx, 6), round(y0 + sy, 6), round(z0 + sz, 6)
            data = {
                "id": panel.id,
                "points": [
                    [rx0, ry0, rz0],
                    [rx1, ry0, rz0],
                    [rx1, ry1, rz0],
                    [rx0, ry1, rz0],
                    [rx0, ry0, rz1],
                    [rx1, ry0, rz1],
                    [rx1, ry1, rz1],
                    [rx0, ry1, rz1],
                ],
                "faces": [list(tri) for tri in _BOX_FACES],
                "edges": [list(edge) for edge in _BOX_EDGES],
                "role": role,
            }
        else:
            data = mesh(Item(panel.id, shape, role))
            # Sharp panel outlines and bore rims make the small clearances legible.
            emap = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(shape.wrapped, TopAbs_EDGE, emap)
            for idx in range(1, emap.Extent() + 1):
                curve = BRepAdaptor_Curve(TopoDS.Edge_s(emap.FindKey(idx)))
                kind = curve.GetType()
                u0 = curve.FirstParameter()
                u1 = curve.LastParameter()
                if kind == GeomAbs_Circle:
                    n = 16
                    start = len(data["points"])
                    step = (u1 - u0) / n
                    for i in range(n + 1):
                        pt = curve.Value(u0 + step * i)
                        data["points"].append(
                            [round(pt.X(), 6), round(pt.Y(), 6), round(pt.Z(), 6)]
                        )
                    data["edges"].extend([k, k + 1] for k in range(start, start + n))
                elif kind == GeomAbs_Line:
                    p1 = curve.Value(u0)
                    p2 = curve.Value(u1)
                    if (
                        0 < 0.5 * (p1.Y() + p2.Y()) < panel.size[1]
                        and 0 < 0.5 * (p1.Z() + p2.Z()) < panel.size[2]
                    ):
                        continue  # Do not draw the seam on a cylindrical wall.
                    start = len(data["points"])
                    data["points"].append(
                        [round(p1.X(), 6), round(p1.Y(), 6), round(p1.Z(), 6)]
                    )
                    data["points"].append(
                        [round(p2.X(), 6), round(p2.Y(), 6), round(p2.Z(), 6)]
                    )
                    data["edges"].append([start, start + 1])
        data["detail"] = (
            f"{panel.id}  /  {panel.material}    •    "
            + " × ".join(mm(n) for n in panel.stock)
            + " mm"
        )
        data["offset"] = {
            "left": [-spread, 0, 0],
            "right": [spread, 0, 0],
            "back": [0, spread, 0],
            "top": [0, 0, spread],
            "bottom": [0, 0, -spread],
        }.get(panel.id, [0, -spread, 0])
        models.append(data)
    info = f"{mm(width)} × {mm(depth)} × {mm(height)} mm   /   {len(models)} panels   /   {job.mass:.2f} kg estimated"
    page = viewer.page(
        json.dumps([models], separators=(",", ":")),
        job.data["name"],
        info,
        default_units="mm",
    )
    (folder / "model.html").write_text(
        page.replace("Open building.step or framing.step", "Open model.step"),
        encoding="utf8",
    )


def verify(path, job):
    model = import_step(path)
    parts = {obj.label: obj for obj in model.children}
    require(
        model.is_valid and len(model.solids()) == len(parts) == len(job.panels),
        "Incorrect cabinet assembly in STEP",
    )
    require(
        math.dist(model.bounding_box().size, job.size) < 0.001,
        "Incorrect outside size of cabinet",
    )
    hole_count = 0
    for p in job.panels:
        part = parts.get(p.id)
        require(part is not None and len(part.solids()) == 1, f"Missing panel {p.id}")
        bounds = part.bounding_box()
        require(
            math.dist(bounds.min, p.origin) < 0.001
            and math.dist(bounds.size, p.size) < 0.001,
            f"Incorrect placement or size for {p.id}",
        )
        require(
            math.isclose(part.volume, p.volume, rel_tol=1e-8, abs_tol=0.001),
            f"Wrong volume for {p.id}",
        )
        emap = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(part.wrapped, TopAbs_EDGE, emap)
        rims = []
        for idx in range(1, emap.Extent() + 1):
            curve = BRepAdaptor_Curve(TopoDS.Edge_s(emap.FindKey(idx)))
            if (
                curve.GetType() == GeomAbs_Circle
                and abs(
                    abs(curve.LastParameter() - curve.FirstParameter()) - 2 * math.pi
                )
                < 1e-6
            ):
                circ = curve.Circle()
                loc = circ.Location()
                rims.append((loc.X(), loc.Y(), loc.Z(), 2 * circ.Radius()))
        require(len(rims) == 2 * len(p.holes), f"Unexpected drilling on {p.id}")
        for hole in p.holes:
            (x, y, z), axis = p.axis(hole)
            for end in (x, x + axis[0] * hole.depth):
                require(
                    any(math.dist(r, (end, y, z, hole.diameter)) < 0.001 for r in rims),
                    f"Incorrect bore position or depth on {p.id}",
                )
            hole_count += 1
    require(hole_count == 8 + 4 * job.data["shelves"], "Wrong number of fasteners")
    return {"step_solids": len(parts), "verified_bores": hole_count}
