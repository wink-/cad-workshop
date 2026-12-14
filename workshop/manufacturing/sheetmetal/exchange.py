"""STEP and DXF exchange, including reopening geometry for inspection."""

import json
import math

import ezdxf
import numpy as np
from build123d import Edge, Face, GeomType, Plane, Solid, Wire, export_step, import_step

from ...buildings import viewer
from ...parts.catalog import require
from ...parts.inspection import CAD_EPS
from ...review.assembly import Item
from ...review.model import mesh


def formed_leg(p, b):
    """Extrude the true annular sector between two tangent straights along X."""

    def point(y, z):
        return (-p.span / 2, b.side * (p.tangent + y), z)

    r, ro = p.radius, p.outer
    q = math.sqrt(0.5)
    a = point(-p.landing, 0)
    toe = point(0, 0)
    knee = point(ro, ro)
    top = point(ro, ro + b.leg)
    inner_top = point(r, ro + b.leg)
    inner_knee = point(r, ro)
    inner_toe = point(0, p.t)
    end = point(-p.landing, p.t)
    edges = [
        Edge.make_line(a, toe),
        Edge.make_three_point_arc(toe, point(ro * q, ro * (1 - q)), knee),
        Edge.make_line(knee, top),
        Edge.make_line(top, inner_top),
        Edge.make_line(inner_top, inner_knee),
        Edge.make_three_point_arc(inner_knee, point(r * q, ro - r * q), inner_toe),
        Edge.make_line(inner_toe, end),
        Edge.make_line(end, a),
    ]
    return Solid.extrude(Face(Wire(edges)), (p.span, 0, 0))


def flat_leg(p, b):
    extent = p.landing + p.allowance + b.leg
    y = p.web.depth / 2 if b.side == 1 else -p.web.depth / 2 - extent
    return Solid.make_box(p.span, extent, p.t, Plane(origin=(-p.span / 2, y, 0)))


def close(actual, expected):
    return np.allclose(actual, expected, atol=CAD_EPS, rtol=0)


def inspect_step(path, p, folded):
    shape = import_step(path)
    require(
        shape.is_valid and len(shape.solids()) == 1, "Expected one valid sheet solid"
    )
    box = shape.bounding_box()
    lo, hi = p.limits(folded)
    width = p.web.width
    top = p.height if folded else p.t
    require(
        close([*box.min, *box.max], [-width / 2, lo, 0, width / 2, hi, top]),
        "Sheet STEP dimensions or origin changed",
    )
    require(
        math.isclose(shape.volume, p.volume(folded), abs_tol=0.001, rel_tol=1e-7),
        "Sheet STEP volume mismatch",
    )
    circles = [edge for edge in shape.edges() if edge.geom_type == GeomType.CIRCLE]
    rings = [(*edge.arc_center, 2 * edge.radius) for edge in circles if edge.is_closed]
    expected = [(h.x, h.y, z, h.diameter) for h in p.web.holes for z in (0, p.t)]
    require(
        len(rings) == len(expected)
        and all(any(close(r, e) for r in rings) for e in expected),
        "Sheet STEP lost a through bore",
    )
    if folded:
        arcs = [(*e.arc_center, e.radius, e.length) for e in circles if not e.is_closed]
        vertices = [tuple(v) for v in shape.vertices()]
        for b in p.bends:
            for x in (-p.span / 2, p.span / 2):
                for r in (p.radius, p.outer):
                    target = (x, b.side * p.tangent, p.outer, r, r * math.pi / 2)
                    require(
                        any(close(a, target) for a in arcs),
                        "Missing 90 degree bend radius",
                    )
                require(
                    any(
                        close(v, (x, b.side * (p.tangent + p.outer), b.leg + p.outer))
                        for v in vertices
                    ),
                    "Formed leg height mismatch",
                )
    return shape.solids()[0]


def solids(source, output, p):
    base = import_step(source / "model.step").solids()[0]
    for name, make_leg, folded in [
        ("flat", flat_leg, False),
        ("folded", formed_leg, True),
    ]:
        shape = base.fuse(*(make_leg(p, b) for b in p.bends)).clean()
        shape.label = f"Plate - {name}"
        path = output / f"{name}.step"
        require(
            export_step(shape, path, write_pcurves=False), "Sheet STEP export failed"
        )
        checked = inspect_step(path, p, folded)
        if folded:
            member = mesh(Item("Folded plate", checked, "model"))
            size = " × ".join(
                f"{d:.2f}" for d in (p.web.width, p.depth(True), p.height)
            )
            (output / "folded.html").write_text(
                viewer.page(
                    json.dumps([[member]], separators=(",", ":")),
                    "Folded plate",
                    f"{size} mm   /   {len(p.bends)} bends   /   inside radius {p.radius:g} mm",
                ),
                encoding="utf8",
            )


def inspect_cut(border, holes, p):
    """Integrate actual DXF arcs and lines independently of the vertex list."""
    area = length = 0.0
    for item in border.virtual_entities():
        if item.dxftype() == "ARC":
            a, b = item.start_point, item.end_point
            r = item.dxf.radius
            angle = math.radians((item.dxf.end_angle - item.dxf.start_angle) % 360)
            area += r**2 * (angle - math.sin(angle)) / 2
            length += r * angle
        else:
            a, b = item.dxf.start, item.dxf.end
            length += a.distance(b)
        area += (a.x * b.y - a.y * b.x) / 2
    for hole in holes:
        area -= math.pi * hole.dxf.radius**2
        length += 2 * math.pi * hole.dxf.radius
    require(
        close(area, p.volume(False) / p.t) and close(length, p.cut_length),
        "DXF net area or total path length differs from development",
    )


def inspect_dxf(path, p, show_lines):
    doc = ezdxf.readfile(path)
    items = list(doc.modelspace())
    n = len(p.web.holes)
    require(
        doc.units == ezdxf.units.MM
        and len(items) == 1 + n + (len(p.bends) if show_lines else 0),
        "DXF units or entity count changed",
    )
    border = items[0]
    require(
        border.dxftype() == "LWPOLYLINE"
        and border.dxf.layer == "CUT"
        and border.closed
        and not border.has_width
        and len(border) == len(p.outline())
        and close(border.dxf.elevation, 0)
        and close(border.dxf.extrusion, (0, 0, 1))
        and close(list(border.get_points("xyb")), p.outline()),
        "DXF outline mismatch",
    )
    for item, h in zip(items[1 : n + 1], p.web.holes, strict=True):
        require(
            item.dxftype() == "CIRCLE"
            and item.dxf.layer == "CUT"
            and close(item.dxf.extrusion, (0, 0, 1))
            and close(
                (*item.dxf.center, item.dxf.radius * 2), (h.x, h.y, 0, h.diameter)
            ),
            "DXF bore mismatch",
        )
    inspect_cut(border, items[1 : n + 1], p)
    if show_lines:
        for item, b in zip(items[n + 1 :], p.bends, strict=True):
            y = b.side * p.line
            require(
                item.dxftype() == "LINE"
                and item.dxf.layer == "BEND_UP"
                and close(
                    (*item.dxf.start, *item.dxf.end),
                    (-p.span / 2, y, 0, p.span / 2, y, 0),
                ),
                "DXF bend line mismatch",
            )


def drawings(output, p):
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    model = doc.modelspace()
    doc.layers.add("CUT", color=7)
    model.add_lwpolyline(
        p.outline(), format="xyb", close=True, dxfattribs={"layer": "CUT"}
    )
    for h in p.web.holes:
        model.add_circle((h.x, h.y), h.diameter / 2, dxfattribs={"layer": "CUT"})
    doc.saveas(output / "cut.dxf")
    inspect_dxf(output / "cut.dxf", p, False)
    doc.linetypes.add("BENDREF", pattern=[5.0, 3.5, -1.5], description="Bend reference")
    doc.layers.add("BEND_UP", color=1, linetype="BENDREF")
    for b in p.bends:
        y = b.side * p.line
        model.add_line(
            (-p.span / 2, y), (p.span / 2, y), dxfattribs={"layer": "BEND_UP"}
        )
    doc.saveas(output / "flat.dxf")
    inspect_dxf(output / "flat.dxf", p, True)
