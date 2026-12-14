"""Full-size model-space entities and independent CAD read-back checks."""

import math

import ezdxf
from ezdxf import units, zoom
from ezdxf.enums import TextEntityAlignment
from shapely import Polygon

from .model import check

LAYERS = {
    "A-WALL": (7, 35),
    "A-DOOR": (3, 25),
    "A-GLAZ": (4, 18),
    "A-DIMS": (2, 13),
    "A-ROOM": (7, 18),
    "A-TAGS": (3, 18),
}


def write(path, plan, notes):
    doc = ezdxf.new("R2010", setup=["dimstyles"], units=units.MM)
    doc.header["$MEASUREMENT"] = 1
    m = doc.modelspace()
    s = plan.scale
    for layer, (color, weight) in LAYERS.items():
        doc.layers.add(layer, color=color, lineweight=weight)

    def text(label, p, size, layer):
        m.add_text(label, height=size * s, dxfattribs={"layer": layer}).set_placement(
            p, align=TextEntityAlignment.MIDDLE_CENTER
        )

    for poly in getattr(plan.solid, "geoms", [plan.solid]):
        for ring in [poly.exterior, *poly.interiors]:
            m.add_lwpolyline(
                list(ring.coords)[:-1], close=True, dxfattribs={"layer": "A-WALL"}
            )
    for op in plan.openings:
        attr = {"layer": "A-DOOR" if op.hinge else "A-GLAZ"}
        for a, b in op.lines:
            m.add_line(a, b, dxfattribs=attr)
        if op.hinge:
            pivot, start, end = op.arc
            m.add_arc(pivot, op.width, start, end, dxfattribs=attr)
        text(op.id, notes.tags[op.id], 2, "A-TAGS")
    for (x, y), lines in notes.labels:
        for i, label in enumerate(lines):
            text(
                label,
                (x, y + (3 - 4 * i if len(lines) > 1 else 0) * s),
                2.7 if not i else 2,
                "A-ROOM",
            )
    for d in notes.dimensions:
        obj = m.add_linear_dim(
            base=d.line[0],
            p1=d.start,
            p2=d.end,
            text=plan.length(d.length),
            angle=0 if d.axis == "x" else 90,
            dimstyle="EZDXF",
            dxfattribs={"layer": "A-DIMS"},
            override={
                "dimtxt": 2 * s,
                "dimasz": s,
                "dimtsz": 0.75 * s,
                "dimgap": 0.8 * s,
                "dimexo": s,
                "dimexe": s,
                "dimscale": 1,
                "dimlfac": 1,
            },
        )
        obj.render()
    xmin, ymin, xmax, ymax = notes.bounds
    pad = 3.5 * s
    xmin -= pad
    ymin -= pad
    xmax += pad
    ymax += pad
    cx = (xmin + xmax) / 2
    cy = (ymin + ymax) / 2
    hw = (xmax - xmin) * 1.15 / 2
    hh = (ymax - ymin) * 1.15 / 2
    zoom.window(m, (cx - hw, cy - hh), (cx + hw, cy + hh))
    doc.saveas(path)


def verify(path, plan, notes):
    doc = ezdxf.readfile(path)
    check(
        doc.units == units.MM and not doc.audit().has_errors,
        "Invalid DXF or model units",
    )
    m = doc.modelspace()
    check(all(name in doc.layers for name in LAYERS), "Missing drafting layer")
    rings = []
    for lw in m.query('LWPOLYLINE[layer=="A-WALL"]'):
        check(lw.closed, "Unclosed DXF wall outline")
        rings.append(Polygon(lw.get_points("xy")))
    check(rings, "No DXF walls")
    # Nested rings are empty space. XOR recovers the filled wall faces.
    area = Polygon()
    for ring in rings:
        area = area.symmetric_difference(ring)
    check(
        area.symmetric_difference(plan.solid).area < 0.01,
        "DXF wall outlines do not match openings",
    )

    def same(a, b):
        return math.dist(tuple(a)[:2], b) < 0.001

    for key, doors in (("A-DOOR", True), ("A-GLAZ", False)):
        expected = [
            pair for op in plan.openings if bool(op.hinge) == doors for pair in op.lines
        ]
        actual = list(m.query(f'LINE[layer=="{key}"]'))
        check(
            len(expected) == len(actual)
            and all(
                same(line.dxf.start, a) and same(line.dxf.end, b)
                for line, (a, b) in zip(actual, expected)
            ),
            f"Incorrect {key} lines",
        )
    doors = [o for o in plan.openings if o.hinge]
    arcs = list(m.query('ARC[layer=="A-DOOR"]'))
    check(len(doors) == len(arcs), "Incorrect door swing count")
    for door, arc in zip(doors, arcs):
        center, start, end = door.arc
        a = arc.dxf
        check(
            same(a.center, center)
            and abs(a.radius - door.width) < 0.001
            and abs(a.start_angle - start) < 0.001
            and abs(a.end_angle - end) < 0.001,
            f"Incorrect swing geometry on {door.id}",
        )
    dims = list(m.query('DIMENSION[layer=="A-DIMS"]'))
    check(len(dims) == len(notes.dimensions), "Missing DXF dimensions")
    for actual, expected in zip(dims, notes.dimensions):
        check(
            abs(actual.get_measurement() - expected.length) < 0.001
            and actual.dxf.text == plan.length(expected.length),
            "DXF dimension mismatch",
        )
    check(
        [t.dxf.text for t in m.query('TEXT[layer=="A-TAGS"]')] == list(notes.tags),
        "Missing or incorrect opening tags",
    )
    return {
        "units": "mm",
        "dimensions": len(dims),
        "swings": len(arcs),
        "wall_rings": len(rings),
    }
