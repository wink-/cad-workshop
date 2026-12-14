"""Stacked 1:1 DXF storeys in a common world frame and a portable plan overview."""

from dataclasses import dataclass
from html import escape
from math import dist, inf

import ezdxf
from ezdxf import units, zoom
from ezdxf.enums import TextEntityAlignment
from shapely import Polygon, union_all

from ..parts.catalog import require
from ..plans.model import Opening, Wall
from . import site

APP = "CADWORKSHOP"
LAYERS = {
    "WALL": 7,
    "OPEN": 4,
    "STAIR": 32,
    "DECK": 34,
    "GUARD": 9,
    "FLOOR": 8,
    "ROOF": 3,
    "ELECTRIC": 30,
    "WATER": 5,
    "SITE": 94,
    "LIMIT": 1,
    "LABEL": 6,
    "DIM": 252,
}
HIDDEN = {"FLOOR", "ROOF", "ELECTRIC", "WATER", "SITE", "LIMIT"}


@dataclass
class Mark:
    group: str
    key: str
    coords: tuple
    closed: bool = False
    text: str = ""


def plan(m, level):
    lev = m.levels[level]
    yield Mark("FLOOR", level, lev.outline, True)
    for p in m.elements:
        if p.level != level:
            continue
        if p.role in ("wall", "partition"):
            if p.bounds[2] > lev.z + 0.0001 or p.id.endswith("-under"):
                continue
            group = "WALL"
        elif p.role in ("deck", "porch", "porch-post"):
            group = "DECK"
        elif p.role in ("guard", "handrail"):
            group = "GUARD"
        elif p.role == "stair-tread":
            group = "STAIR"
        elif p.role == "porch-roof":
            group = "ROOF"
        elif p.role.startswith("electrical-"):
            group = "ELECTRIC"
        elif p.role.startswith("plumbing-"):
            group = "WATER"
        else:
            continue
        ring = p.footprint
        if ring.geom_type == "Polygon":
            yield Mark(group, p.id, tuple(ring.exterior.coords)[:-1], True)
    for r in m.tables.get("roof-edges.csv", []):
        if r["level"] == level:
            yield Mark(
                "ROOF", r["id"], ((r["x1_mm"], r["y1_mm"]), (r["x2_mm"], r["y2_mm"]))
            )
    walls = {r["id"]: r for r in m.tables["walls.csv"]}
    for r in m.tables["openings.csv"]:
        if r["level"] != level:
            continue
        a = walls[r["wall"]]
        w = Wall(
            a["id"],
            (a["x1_mm"], a["y1_mm"]),
            (a["x2_mm"], a["y2_mm"]),
            a["thickness_mm"],
        )
        if a["kind"] == "exterior":
            w = Wall(
                w.id,
                w.at(0, w.thickness / 2),
                w.at(w.axis.length, w.thickness / 2),
                w.thickness,
            )
        isdoor = r["kind"] == "door"
        o = Opening(
            r["id"],
            w,
            r["offset_mm"],
            r["width_mm"],
            r["height_mm"],
            r["sill_mm"],
            r["hinge"] if isdoor else "",
            r["swing"] if isdoor else "",
        )
        for line in o.lines:
            yield Mark("OPEN", o.id, line)
        if isdoor:
            pivot, front, tip = o.leaf
            from math import cos, pi, sin

            arc = tuple(
                tuple(
                    p + (u - p) * cos(i * pi / 48) + (v - p) * sin(i * pi / 48)
                    for p, u, v in zip(pivot, front, tip)
                )
                for i in range(25)
            )
            yield Mark("OPEN", o.id, arc)
        yield Mark(
            "LABEL",
            o.id,
            (w.at(o.offset + o.width / 2, -w.thickness / 2 - 190),),
            text=o.id,
        )
    for r in m.tables["fixtures.csv"]:
        if r["level"] == level:
            yield Mark(
                "ELECTRIC" if r["trade"].lower().startswith("elec") else "WATER",
                r["id"],
                ((r["x_mm"] + 120, r["y_mm"] + 110),),
                text=r["id"],
            )
    for r in m.tables["stairs.csv"]:
        if r["to"] == level:
            import json

            yield Mark(
                "STAIR",
                r["id"] + "-void",
                tuple(map(tuple, json.loads(r["hole_xy_mm"]))),
                True,
            )
    x, y, u, v = lev.polygon.bounds
    for p, q, offset in [
        ((x, y - 600), (u, y - 600), (0, 155)),
        ((x - 800, y), (x - 800, v), (-280, 0)),
    ]:
        yield Mark("DIM", level, (p, q))
        for a, b in (p, q):
            yield Mark("DIM", level, ((a - 75, b - 75), (a + 75, b + 75)))
        yield Mark(
            "DIM",
            level,
            (((p[0] + q[0]) / 2 + offset[0], (p[1] + q[1]) / 2 + offset[1]),),
            text=f"{dist(p, q):.2f}".rstrip("0").rstrip("."),
        )
    yield Mark(
        "LABEL", level, (((x + u) / 2, v + 540),), text=f"{level}  /  Z {lev.z:g} mm"
    )
    if lev == next(iter(m.levels.values())) and (data := site.plan(m)):
        for key, category in (("boundary", "SITE"), ("buildable", "LIMIT")):
            g = data[key]
            for poly in getattr(g, "geoms", [g]):
                if poly.geom_type == "Polygon" and not poly.is_empty:
                    yield Mark(category, key, tuple(poly.exterior.coords)[:-1], True)


def marks(m):
    for i, level in enumerate(m.levels, 1):
        for mark in plan(m, level):
            yield f"{i:02d}-{level}-{mark.group}", i > 1 or mark.group in HIDDEN, mark


def write(path, m):
    doc = ezdxf.new("R2013", units=units.MM)
    doc.appids.add(APP)
    space = doc.modelspace()
    min_x = min_y = inf
    max_x = max_y = -inf
    for name, hidden, r in marks(m):
        if name not in doc.layers:
            layer = doc.layers.add(name, color=LAYERS[r.group])
            if hidden:
                layer.off()
        attrs = {"layer": name}
        if r.text:
            x, y = r.coords[0][:2]
            half_w = max(125.0, len(r.text) * 65.0)
            half_h = 80.0
            min_x = min(min_x, x - half_w)
            min_y = min(min_y, y - half_h)
            max_x = max(max_x, x + half_w)
            max_y = max(max_y, y + half_h)
            item = space.add_text(r.text, height=125, dxfattribs=attrs)
            item.set_placement(r.coords[0], align=TextEntityAlignment.MIDDLE_CENTER)
        else:
            for pt in r.coords:
                x, y = pt[0], pt[1]
                min_x = min(min_x, x)
                min_y = min(min_y, y)
                max_x = max(max_x, x)
                max_y = max(max_y, y)
            item = space.add_lwpolyline(r.coords, close=r.closed, dxfattribs=attrs)
        item.set_xdata(APP, [(1000, r.key)])
    if min_x <= max_x and min_y <= max_y:
        pad_x = max(100.0, (max_x - min_x) * 0.025)
        pad_y = max(100.0, (max_y - min_y) * 0.025)
        zoom.window(
            space, (min_x - pad_x, min_y - pad_y), (max_x + pad_x, max_y + pad_y)
        )
    else:
        zoom.extents(space, factor=1.05)
    doc.saveas(path)


def verify(path, m):
    doc = ezdxf.readfile(path)
    require(
        doc.units == units.MM and not doc.audit().has_errors,
        "Invalid architecture DXF or units",
    )
    space = doc.modelspace()
    expected = list(marks(m))
    require(len(expected) == len(space), "DXF entity count mismatch")
    for (name, hidden, r), item in zip(expected, space, strict=True):
        require(
            item.dxf.layer == name
            and doc.layers.get(name).is_off() == hidden
            and item.has_xdata(APP)
            and item.get_xdata(APP)[0].value == r.key,
            "DXF layer or component mismatch",
        )
        if r.text:
            require(
                item.dxftype() == "TEXT" and item.dxf.text == r.text,
                "DXF annotation mismatch",
            )
            coords = [tuple(item.dxf.align_point)[:2]]
        else:
            require(
                item.dxftype() == "LWPOLYLINE"
                and item.closed == r.closed
                and not item.has_arc
                and abs(item.dxf.elevation) < 1e-6,
                "DXF line type or elevation mismatch",
            )
            coords = item.get_points("xy")
        require(
            len(coords) == len(r.coords)
            and all(dist(a, b) < 0.0001 for a, b in zip(coords, r.coords)),
            f"DXF positions changed at {r.key}",
        )
    return {"dxf_units": "mm", "dxf_entities": len(space), "dxf_storeys": len(m.levels)}


def preview(m):
    levels = list(m.levels)
    shown = levels[:4]
    n = len(shown)
    scope = f"First {n} of {m.level_label}   /   " if n < len(levels) else ""
    w = 1160
    cols = min(n, 2)
    h = 160 + 530 * ((n + 1) // 2)
    title = escape(m.data.get("title", m.data["name"]))
    net = sum(r["net_m2"] for r in m.tables["levels.csv"])
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" font-family="Arial,sans-serif">',
        f'<rect width="{w}" height="{h}" fill="#f8f8f1"/><rect width="{w}" height="98" fill="#153b40"/>',
        '<text x="28" y="31" font-size="15" fill="#a4e3cf" letter-spacing="2">CAD WORKSHOP   /   ARCHITECTURE</text>',
        f'<text x="28" y="71" font-size="{min(28, 1190 / len(title)):.1f}" font-weight="bold" fill="white">{title}</text>',
        f'<text x="1130" y="67" font-size="20" text-anchor="end" fill="white">{m.level_label}   /   {net:.2f} m² net</text>',
    ]
    for i, key in enumerate(shown):
        items = [r for r in plan(m, key) if r.group not in HIDDEN | {"DIM", "LABEL"}]
        lev = m.levels[key]
        a, b, c, d = union_all(
            [lev.polygon] + [Polygon(r.coords) for r in items if r.closed]
        ).bounds
        width = w / cols
        cx = width * (0.5 + i % cols)
        cy = 106 + 530 * (i // cols)
        s = min((width - 90) / (c - a), 416 / (d - b))
        svg.append(
            f'<text x="{cx - width / 2 + 30}" y="{cy + 32}" font-size="21" fill="#006860" font-weight="bold">{escape(key)}   /   {lev.z:+g} mm</text>'
        )
        svg.append(
            f'<text x="{cx + width / 2 - 30}" y="{cy + 32}" text-anchor="end" font-size="16" fill="#436261">{m.tables["levels.csv"][i]["net_m2"]:.2f} m²</text>'
        )
        for r in items:
            points = " ".join(
                f"{cx + (x - (a + c) / 2) * s:.3f},{cy + 271 - (y - (b + d) / 2) * s:.3f}"
                for x, y in r.coords
            )
            fill = {
                "WALL": "#153b40",
                "DECK": "#e0bd8e",
                "GUARD": "#b58f61",
                "STAIR": "#beded7",
            }.get(r.group, "none")
            tag = "polygon" if r.closed else "polyline"
            stroke = "#00766b" if r.group == "OPEN" else "#23444a"
            svg.append(
                f'<{tag} points="{points}" fill="{fill}" stroke="{stroke}" stroke-width="1.25"><title>{escape(r.key)}</title></{tag}>'
            )
        svg.append(
            f'<text x="{cx}" y="{cy + 512}" text-anchor="middle" font-size="17" fill="#47636b">{c - a:g} × {d - b:g} mm including platforms</text>'
        )
    svg.append(
        f'<text x="28" y="{h - 17}" fill="#526568" font-size="15">Concept review   /   {scope}Refer to drawings.pdf for dimensions and plotted scale.</text></svg>'
    )
    return "".join(svg).encode()
