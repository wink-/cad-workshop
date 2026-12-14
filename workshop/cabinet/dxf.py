"""Full-scale panel outlines, with each side drawn inside face up."""

from math import dist

import ezdxf
from ezdxf import units, zoom

from ..parts.catalog import require
from .sheet import mm


def panels(job):
    x = 0
    for panel in job.panels:
        w, h, t = panel.stock
        corners = [(x, 0), (x + w, 0), (x + w, h), (x, h)]
        label = f"{panel.id}   {mm(w)} x {mm(h)} x {mm(t)} mm   grain {panel.grain}"
        if panel.holes:
            label += f"   inside / front at {panel.id}"
            if job.data["shelves"]:
                label += f"   PINS {mm(job.data['drilling']['pin_depth_mm'])} deep"
        yield x, panel, corners, label
        x += w + 100


def write(path, job):
    doc = ezdxf.new("R2010", units=units.MM)
    doc.header["$MEASUREMENT"] = 1
    for name, color in (("CUT", 7), ("THROUGH", 1), ("PINS", 4), ("NOTES", 3)):
        doc.layers.add(name, color=color)
    space = doc.modelspace()
    max_x = max_h = 0.0
    for x, p, corners, label in panels(job):
        w, h, _ = p.stock
        max_x = max(max_x, x + w)
        max_h = max(max_h, h)
        space.add_lwpolyline(corners, close=True, dxfattribs={"layer": "CUT"})
        size = min(11, (w + 40) / len(label))
        space.add_text(label, height=size, dxfattribs={"layer": "NOTES"}).set_placement(
            (x, -24)
        )
        for hole in p.holes:
            space.add_circle(
                (x + p.face_u(hole), hole.z),
                radius=hole.diameter / 2,
                dxfattribs={"layer": hole.layer},
            )
    zoom.window(space, (0, -40), (max_x + 20, max_h + 20))
    doc.saveas(path)


def verify(path, job):
    doc = ezdxf.readfile(path)
    require(doc.units == units.MM, "Expected millimeters in panel DXF")
    space = doc.modelspace()
    shapes = list(space.query("LWPOLYLINE"))
    tags = list(space.query("TEXT"))
    bores = list(space.query("CIRCLE"))
    require(
        len(tags) == len(shapes) == len(job.panels), "Missing panel or label in DXF"
    )
    require(
        len(bores) == sum(len(p.holes) for p in job.panels), "Incorrect DXF hole count"
    )
    require(len(space) == len(shapes) + len(bores) + len(tags), "Unexpected DXF entity")
    i = 0
    for (x, p, corners, label), shape, tag in zip(panels(job), shapes, tags):
        require(
            shape.dxf.layer == "CUT"
            and shape.dxf.extrusion == (0, 0, 1)
            and shape.dxf.elevation == 0
            and shape.closed
            and len(shape) == 4
            and all(dist(a, b) < 0.001 for a, b in zip(corners, shape.get_points("xy")))
            and all(vertex[4] == 0 for vertex in shape),
            "Incorrect DXF cut outline",
        )
        require(
            tag.dxf.text == label
            and tag.dxf.layer == "NOTES"
            and dist(tag.dxf.insert, (x, -24, 0)) < 0.001,
            "Incorrect DXF annotation",
        )
        for hole in p.holes:
            attrs = bores[i].dxf
            require(
                attrs.layer == hole.layer
                and attrs.extrusion == (0, 0, 1)
                and abs(2 * attrs.radius - hole.diameter) < 0.001
                and dist(attrs.center, (x + p.face_u(hole), hole.z, 0)) < 0.001,
                f"Incorrect DXF drilling on {p.id}",
            )
            i += 1
    return {"dxf_panels": len(shapes), "dxf_bores": len(bores)}
