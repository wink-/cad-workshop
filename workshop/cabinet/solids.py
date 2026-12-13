"""Named panel solids with exact through and blind side holes."""

import json
import math

from build123d import (
    Color,
    Compound,
    GeomType,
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
        export_step(Compound(children=shapes, label="Cabinet"), folder / "model.step"),
        "Could not export cabinet STEP",
    )
    models = []
    width, depth, height = job.size
    spread = max(width, height, depth) * 0.14
    for panel, shape in zip(job.panels, shapes):
        role = {"back": "model", "left": "joist", "right": "joist"}.get(
            panel.id, "gable"
        )
        data = mesh(Item(panel.id, shape, role))
        # Sharp panel outlines and bore rims make the small clearances legible.
        for edge in shape.edges():
            n = 32 if edge.geom_type == GeomType.CIRCLE else 1
            if n == 1 and panel.holes:
                c = edge.center()
                if 0 < c.Y < panel.size[1] and 0 < c.Z < panel.size[2]:
                    continue  # Do not draw the seam on a cylindrical wall.
            start = len(data["points"])
            data["points"].extend(
                [round(v, 6) for v in edge.position_at(i / n)] for i in range(n + 1)
            )
            data["edges"].extend([k, k + 1] for k in range(start, start + n))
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
        json.dumps([models], separators=(",", ":")), job.data["name"], info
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
        rims = [
            (*e.arc_center, 2 * e.radius)
            for e in part.edges()
            if e.geom_type == GeomType.CIRCLE and e.is_closed
        ]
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
