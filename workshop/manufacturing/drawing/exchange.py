"""Editable, true-size drawing geometry with native linear dimensions."""

from math import dist, inf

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
    min_x = min_y = inf
    max_x = max_y = -inf

    def track(x, y, px=0.0, py=0.0):
        nonlocal min_x, min_y, max_x, max_y
        if x - px < min_x:
            min_x = x - px
        if y - py < min_y:
            min_y = y - py
        if x + px > max_x:
            max_x = x + px
        if y + py > max_y:
            max_y = y + py

    def model(xy):
        return tuple((a - b) / k for a, b in zip(xy, page.center))

    def line(a, b, layer):
        track(a[0], a[1])
        track(b[0], b[1])
        m.add_line(a, b, dxfattribs={"layer": layer})

    def label(xy, text):
        track(xy[0], xy[1], max(1.5, len(text) * 1.1) / k, 1.5 / k)
        m.add_text(text, height=2.15 / k, dxfattribs={"layer": "LABELS"}).set_placement(
            xy, align=TextEntityAlignment.MIDDLE_CENTER
        )

    lines, arcs = outline(p)
    for a, b in lines:
        line(a, b, "PROFILE")
    for center, r, start, end in arcs:
        track(center[0], center[1], r, r)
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
            pt = model((b[0] + 5, b[1] - 5 * i))
            track(pt[0], pt[1], 0.0, 1.2 / k)
            track(pt[0] + len(note) * 1.6 / k, pt[1], 0.0, 1.2 / k)
            m.add_text(
                note, height=2.1 / k, dxfattribs={"layer": "LABELS"}
            ).set_placement(pt, align=TextEntityAlignment.MIDDLE_LEFT)
    _, spans = section(p)
    z = model((0, page.section_base))[1]
    for a, b in spans:
        track(a, z)
        track(b, z + p.height)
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
        p1 = model(a)
        p2 = model(b)
        base = model(d)
        track(p1[0], p1[1])
        track(p2[0], p2[1])
        track(base[0], base[1], 4.0 / k, 4.0 / k)
        style = m.add_linear_dim(
            base=base,
            p1=p1,
            p2=p2,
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
    if min_x <= max_x and min_y <= max_y:
        pad_x = max(2.0 / k, (max_x - min_x) * 0.04)
        pad_y = max(2.0 / k, (max_y - min_y) * 0.04)
        zoom.window(
            m, (min_x - pad_x, min_y - pad_y), (max_x + pad_x, max_y + pad_y)
        )
    else:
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
