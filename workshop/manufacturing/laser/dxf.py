"""Write flat DXF geometry only, then reopen and verify full-size geometry."""

from math import dist, isclose, pi, radians

import ezdxf

from ...parts.catalog import require
from .geometry import EPS, read


def _verify(entity, loop, layer):
    require(
        entity.dxf.layer == layer and tuple(entity.dxf.extrusion) == (0.0, 0.0, 1.0),
        "DXF layer or plane mismatch",
    )
    if loop.circle:
        require(
            entity.dxftype() == "CIRCLE"
            and dist(entity.dxf.center, (*loop.points[0], 0)) < EPS
            and abs(entity.dxf.radius - loop.radius) < EPS,
            "DXF circle mismatch",
        )
        length = 2 * pi * entity.dxf.radius
    else:
        expect = loop.vertices()
        require(
            entity.dxftype() == "LWPOLYLINE"
            and entity.closed
            and not entity.has_width
            and abs(entity.dxf.elevation) < EPS
            and len(entity) == len(expect)
            and all(
                dist(p, q) < EPS
                for p, q in zip(entity.get_points("xyb"), expect, strict=True)
            ),
            "DXF outline closure, placement or bulge mismatch",
        )
        length = 0.0
        for edge in entity.virtual_entities():
            if edge.dxftype() == "ARC":
                length += edge.dxf.radius * radians(
                    (edge.dxf.end_angle - edge.dxf.start_angle) % 360
                )
            else:
                length += dist(edge.dxf.start, edge.dxf.end)
    require(
        isclose(length, loop.length, abs_tol=1e-6, rel_tol=1e-8),
        "DXF perimeter mismatch",
    )


def write(path, patterns):
    require(
        not path.exists() and not path.is_symlink(), "DXF destination already exists"
    )
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    doc.layers.add("CUT_INNER", color=4)
    doc.layers.add("CUT_OUTER", color=1)
    model = doc.modelspace()
    rows = [("CUT_INNER", hole) for holes, _ in patterns for hole in holes]
    rows.extend(("CUT_OUTER", outside) for _, outside in patterns)
    for layer, loop in rows:
        if loop.circle:
            model.add_circle(loop.points[0], loop.radius, dxfattribs={"layer": layer})
        else:
            model.add_lwpolyline(
                loop.vertices(), format="xyb", close=True, dxfattribs={"layer": layer}
            )
    doc.saveas(path)
    checked = ezdxf.readfile(path)
    entities = list(checked.modelspace())
    require(
        checked.units == ezdxf.units.MM and len(rows) == len(entities),
        "DXF count or units mismatch",
    )
    for entity, (layer, loop) in zip(entities, rows, strict=True):
        _verify(entity, loop, layer)


def nominal_dxf(source, path):
    """Publish a checked full-size flat reference at the original STEP origin."""
    part = read(source)
    write(path, [(part.holes, part.outside)])
