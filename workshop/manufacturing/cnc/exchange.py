"""Model the proposed remaining stock and fixtures. Read back every CAD layer."""

from math import dist, isclose, pi

import ezdxf
from build123d import (
    Axis,
    Color,
    ColorIndex,
    Compound,
    Edge,
    ExportDXF,
    Face,
    GeomType,
    Pos,
    Solid,
    Wire,
    export_step,
    extrude,
)

from ...parts.catalog import require
from ...review.delta import step_solid, step_solids

EPS = 0.001


def _box(x, y, z, w, d, h):
    return Pos(x, y, z) * Solid.make_box(w, d, h)


def _rectangle(x, y, w, d):
    return Pos(x + w / 2, y + d / 2) * Wire.make_rect(w, d)


def _rim(hole, z):
    return (hole.x, hole.y, z, hole.diameter / 2)


def _check_rims(block, holes, levels):
    rings = [
        (*e.arc_center, e.radius)
        for e in block.edges()
        if e.geom_type == GeomType.CIRCLE and e.is_closed
    ]
    for hole in holes:
        for z in levels:
            require(
                any(dist(_rim(hole, z), r) < EPS for r in rings),
                "STEP bore placement or depth changed",
            )


def _nominal(source, s):
    shape = Pos(*s.translation) * step_solid((source / "model.step").read_bytes())
    box = shape.bounding_box()
    w, d, h = s.stock
    x, y = (w - s.part.width) / 2, (d - s.part.depth) / 2
    require(
        dist((*box.min, *box.max), (x, y, -h, w - x, d - y, 0)) < EPS
        and isclose(shape.volume, s.part.volume, abs_tol=EPS, rel_tol=1e-7),
        "Nominal STEP does not match the design",
    )
    _check_rims(shape, s.holes, (0, -h))
    top = shape.faces().sort_by(Axis.Z)[-1]
    require(
        len(top.inner_wires()) == len(s.holes)
        and isclose(top.area * h, shape.volume, abs_tol=EPS, rel_tol=1e-7),
        "Expected only vertical through features in the nominal solid",
    )
    return top.outer_wire()


def _bounds(shape):
    box = shape.bounding_box()
    return (*box.min, *box.max)


def _step(path, s, c, slot, removed, bore_area):
    w, d, h = s.stock
    over, t = c["clamp_overhang_mm"], c["backing_mm"]
    blank = _box(0, 0, -h, w, d, h)
    back = _box(-over, 0, -h - t, w + 2 * over, d, t)
    if s.holes:
        cuts = [
            Pos(v.x, v.y, -s.bore_depth)
            * Solid.make_cylinder(v.diameter / 2, s.bore_depth + 1)
            for v in s.holes
        ]
        blank = blank.cut(*cuts)
        back = back.cut(*cuts)
    blank = blank.cut(slot)
    blocks = [blank, back]
    expected = [
        w * d * h - removed,
        (w + 2 * over) * d * t - bore_area * c["breakthrough_mm"],
    ]
    for x, y, a, b in s.clamps:
        blocks.append(_box(x, y, 0, a, b, c["clamp_height_mm"]))
        expected.append(a * b * c["clamp_height_mm"])
    for shape, label, color in zip(
        blocks,
        ("Retained stock", "Sacrificial backing", "Left clamp", "Right clamp"),
        ("#4B96A0", "#C1B8A4", "#ED984A", "#ED984A"),
        strict=True,
    ):
        shape.label = label
        shape.color = Color(color)
    assembly = Compound(children=blocks, label="Flat milling setup")
    require(
        export_step(assembly, path, write_pcurves=False),
        "CNC setup STEP export failed",
    )
    solids = list(step_solids(path.read_bytes()))
    require(len(solids) == 4, "Expected stock, backing and two clamp solids")
    for index, (shape, volume) in enumerate(zip(blocks, expected, strict=True)):
        item = next(
            (obj for obj in solids if dist(_bounds(shape), _bounds(obj)) < EPS), None
        )
        require(
            item is not None
            and isclose(item.volume, volume, abs_tol=EPS, rel_tol=1e-7),
            "CNC setup STEP envelope or analytical volume mismatch",
        )
        solids.remove(item)
        if index == 0:
            _check_rims(item, s.holes, (0, -h))
            require(
                any(
                    abs(f.center().Z + s.perimeter_depth) < EPS
                    and isclose(
                        f.area,
                        slot.volume / s.perimeter_depth,
                        abs_tol=EPS,
                        rel_tol=1e-7,
                    )
                    for f in item.faces()
                ),
                "Perimeter floor missing in the exported STEP",
            )
        elif index == 1:
            _check_rims(item, s.holes, (-h, -s.bore_depth))


def _same(entity, edge):
    if edge.geom_type == GeomType.LINE:
        if entity.dxftype() != "LINE":
            return False
        a, b = entity.dxf.start, entity.dxf.end
    else:
        if (
            entity.dxftype() not in ("CIRCLE", "ARC")
            or dist(entity.dxf.center, edge.arc_center) > EPS
            or abs(entity.dxf.radius - edge.radius) > EPS
        ):
            return False
        if edge.is_closed:
            return entity.dxftype() == "CIRCLE"
        if entity.dxftype() != "ARC":
            return False
        a, mid, b = entity.vertices(entity.angles(3))
        if dist(mid, edge @ 0.5) > EPS:
            return False
    return any(
        dist(u, edge @ 0) < EPS and dist(v, edge @ 1) < EPS for u, v in ((a, b), (b, a))
    )


def _dxf(path, s, c, outer, groove):
    w, d, _ = s.stock
    over = c["clamp_overhang_mm"]
    doc = ExportDXF()
    expected = []
    for key, color, wires in (
        ("BACKING", ColorIndex.GRAY, [_rectangle(-over, 0, w + 2 * over, d)]),
        ("STOCK", ColorIndex.BLACK, [_rectangle(0, 0, w, d)]),
        ("CLAMP", ColorIndex.RED, [_rectangle(*r) for r in s.clamps]),
        ("PROFILE", ColorIndex.GREEN, [outer]),
        ("GROOVE_LIMIT", ColorIndex.MAGENTA, [groove]),
        (
            "BORES",
            ColorIndex.CYAN,
            [Pos(v.x, v.y) * Edge.make_circle(v.diameter / 2) for v in s.holes],
        ),
    ):
        doc.add_layer(key, color=color)
        for wire in wires:
            doc.add_shape(wire, layer=key)
            expected.extend((key, e) for e in wire.edges())
    doc.write(path)
    reopened = ezdxf.readfile(path)
    entities = list(reopened.modelspace())
    require(
        reopened.units == ezdxf.units.MM and len(entities) == len(expected),
        "Incorrect setup DXF units or count",
    )
    for (layer, edge), entity in zip(expected, entities, strict=True):
        require(
            entity.dxf.layer == layer and _same(entity, edge),
            f"DXF geometry mismatch on {layer}",
        )


def export(output, source, s, c):
    outer = _nominal(source, s)
    tool = c["tool_diameter_mm"]
    groove = outer.offset_2d(tool)
    if isinstance(groove, Edge):
        groove = Wire([groove])
    slot = extrude(Face(groove, [outer]), amount=s.perimeter_depth, dir=(0, 0, -1))
    # Steiner's formula for a convex outline offset with round joins.
    groove_area = outer.length * tool + pi * tool**2
    bore_area = sum(pi * (h.diameter / 2) ** 2 for h in s.holes)
    removed = groove_area * s.perimeter_depth + bore_area * s.part.height
    require(
        isclose(
            slot.volume, groove_area * s.perimeter_depth, abs_tol=EPS, rel_tol=1e-7
        ),
        "Offset geometry differs from the expected convex groove",
    )
    _step(output / "setup.step", s, c, slot, removed, bore_area)
    _dxf(output / "setup.dxf", s, c, outer, groove)
    return removed
