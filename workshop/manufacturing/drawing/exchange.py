"""Editable, true-size drawing geometry with native linear dimensions."""

from math import dist

import ezdxf
from ezdxf import units, zoom
from ezdxf.enums import TextEntityAlignment

from ...parts.catalog import require
from .model import outline, section


def write(path, p, s, page):
    doc = ezdxf.new("R2013", units=units.MM)
    for name, color in {
        "PROFILE": 7,
        "THRU": 4,
        "CENTERS": 5,
        "DIMS": 3,
        "LABELS": 4,
        "CUT": 7,
        "HATCH": 8,
    }.items():
        doc.layers.add(name, color=color)
    m = doc.modelspace()
    k = s.factor

    def model(xy):
        return tuple((a - b) / k for a, b in zip(xy, page.center))

    def line(a, b, layer):
        m.add_line(a, b, dxfattribs={"layer": layer})

    def label(xy, text):
        m.add_text(text, height=2.15 / k, dxfattribs={"layer": "LABELS"}).set_placement(
            xy, align=TextEntityAlignment.MIDDLE_CENTER
        )

    lines, arcs = outline(p)
    for a, b in lines:
        line(a, b, "PROFILE")
    for center, r, start, end in arcs:
        if end - start == 360:
            m.add_circle(center, r, dxfattribs={"layer": "PROFILE"})
        else:
            m.add_arc(center, r, start, end, dxfattribs={"layer": "PROFILE"})
    for hole in p.holes:
        x, y, r = hole.x, hole.y, hole.diameter / 2
        m.add_circle((x, y), r, dxfattribs={"layer": "THRU"})
        a = r + 1.2 / k
        line((x - a, y), (x + a, y), "CENTERS")
        line((x, y - a), (x, y + a), "CENTERS")
    for text, point in page.hole_labels:
        label(model(point), text)
    for a, b, notes in page.leaders:
        line(model(a), model(b), "LABELS")
        line(model(b), model((b[0] + 4, b[1])), "LABELS")
        for i, note in enumerate(notes):
            m.add_text(
                note, height=2.1 / k, dxfattribs={"layer": "LABELS"}
            ).set_placement(
                model((b[0] + 5, b[1] - 5 * i)), align=TextEntityAlignment.MIDDLE_LEFT
            )
    _, spans = section(p)
    z = model((0, page.section_base))[1]
    for a, b in spans:
        m.add_lwpolyline(
            [(a, z), (b, z), (b, z + p.height), (a, z + p.height)],
            close=True,
            dxfattribs={"layer": "CUT"},
        )
    for a, b in page.hatches:
        line(model(a), model(b), "HATCH")
    cut = p.holes[0].y
    label((0, z + p.height + 7 / k), f"SECTION A-A    Y = {cut:.5g} mm")
    for x in (-p.width / 2 - 7 / k, p.width / 2 + 7 / k):
        label((x, cut + 3.3 / k), "A")
        line((x, cut - 5 / k), (x, cut), "CENTERS")
    for a, b, d, callout, angle, _ in page.dimensions:
        style = m.add_linear_dim(
            base=model(d),
            p1=model(a),
            p2=model(b),
            text=callout,
            angle=angle,
            dxfattribs={"layer": "DIMS"},
            override={
                "dimtxt": 2.3 / k,
                "dimexo": 0.9 / k,
                "dimexe": 1.5 / k,
                "dimasz": 2 / k,
                "dimtad": 1,
                "dimgap": 0.85 / k,
                "dimdec": 5,
            },
        )
        style.render()
    zoom.extents(m, factor=1.08)
    doc.saveas(path)
    return z


def verify(path, p, page, z):
    doc = ezdxf.readfile(path)
    require(
        doc.units == units.MM and not doc.audit().has_errors,
        "Invalid manufacturing DXF",
    )
    m = doc.modelspace()
    bores = list(m.query('CIRCLE[layer=="THRU"]'))
    require(len(bores) == len(p.holes), "DXF bore count mismatch")
    for e, hole in zip(bores, p.holes):
        require(
            dist(e.dxf.center, (hole.x, hole.y, 0)) < 1e-6
            and abs(2 * e.dxf.radius - hole.diameter) < 1e-6,
            "DXF bore location or diameter mismatch",
        )
    lines, arcs = outline(p)
    profile = list(m.query('*[layer=="PROFILE"]'))
    require(len(profile) == len(lines) + len(arcs), "DXF profile count mismatch")
    for e, (a, b) in zip(profile, lines):
        require(
            e.dxftype() == "LINE"
            and dist(e.dxf.start, (*a, 0)) < 1e-6
            and dist(e.dxf.end, (*b, 0)) < 1e-6,
            "DXF boundary line mismatch",
        )
    for e, (center, r, start, end) in zip(profile[len(lines) :], arcs):
        require(
            dist(e.dxf.center, (*center, 0)) < 1e-6 and abs(e.dxf.radius - r) < 1e-6,
            "DXF external radius mismatch",
        )
        if end - start == 360:
            require(e.dxftype() == "CIRCLE", "Expected full circle")
        else:
            require(
                e.dxftype() == "ARC"
                and e.dxf.start_angle == start
                and e.dxf.end_angle == end,
                "DXF corner arc mismatch",
            )
    ribs = list(m.query('LWPOLYLINE[layer=="CUT"]'))
    _, spans = section(p)
    require(len(ribs) == len(spans), "DXF cut span count mismatch")
    for e, (a, b) in zip(ribs, spans):
        expected = [(a, z), (b, z), (b, z + p.height), (a, z + p.height)]
        require(
            e.closed
            and len(e) == 4
            and all(dist(x, y) < 1e-6 for x, y in zip(e.get_points("xy"), expected)),
            "DXF cut span mismatch",
        )
    dims = list(m.query("DIMENSION"))
    require(len(dims) == len(page.dimensions), "DXF dimension count mismatch")
    for e, (_, _, _, label, _, target) in zip(dims, page.dimensions):
        require(
            e.dxf.text == label and abs(e.get_measurement() - target) < 1e-6,
            "DXF dimension measurement or callout mismatch",
        )
