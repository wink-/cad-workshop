"""Scaled architectural drawing set and independent PDF read-back checks."""

import ctypes
import itertools
import json
from collections import defaultdict
from dataclasses import dataclass
from math import atan2, ceil, cos, dist, hypot, pi, sin

import pypdfium2
import pypdfium2.raw as pdfium_c
from pypdf import PdfReader
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from shapely import LineString, Point, Polygon, box, union_all
from shapely.affinity import affine_transform

from ..parts.catalog import require
from ..plans.annotations import PT
from ..plans.inspect import segments
from ..plans.model import PAPERS as PAPER
from . import sheet_views as views

INK = "#172F40"
MID = "#496273"
LITE = "#BACCD2"
PALE = "#EEF3F5"
WHITE = "#FFFFFF"
TEAL = "#006C64"
MINT = "#C3E4DC"
RUST = "#A94124"
SAND = "#FAE9CD"
BLUE = "#176FA7"
SKY = "#BEE6F2"
GOLD = "#865905"
SYSTEMS = {"power": RUST, "lighting": GOLD, "cold": BLUE, "hot": RUST, "drain": TEAL}


def fmt(value):
    if isinstance(value, (int, float)):
        return f"{value:.3f}".rstrip("0").rstrip(".") if value else "0"
    return str(value)


def table(m, name, level=None):
    return [
        r
        for r in m.tables.get(name + ".csv", [])
        if level is None or r.get("level") == level
    ]


def pieces(g):
    if g.is_empty:
        return
    if g.geom_type == "Polygon":
        yield g
    elif hasattr(g, "geoms"):
        for poly in g.geoms:
            yield from pieces(poly)


def extents(shapes):
    bounds = [p.bounds for p in shapes if not p.is_empty]
    return tuple(f(vals) for f, vals in zip((min, min, max, max), zip(*bounds)))


@dataclass
class Sheet:
    code: str
    title: str
    category: str
    draw: object
    arg: object = None


class Plate:
    """All paper distances are in mm. Keep expected geometry even without a canvas."""

    def __init__(self, model, sheet, canvas):
        self.m = model
        self.sheet = sheet
        self.c = canvas
        self.w, self.h = PAPER[model.data.get("paper", "a3")]
        self.side = self.w - 86
        self.scale = model.data.get("scale", 64)
        self.vectors = []
        self.strings = []
        self.tags = []
        self.reserved = []
        self._reserved_bounds = []
        self._reserved_geoms = []
        self._reserved_synced = 0
        self.notes = []
        self.dimensions = []
        self.opening_spans = []
        self.bar = None
        self.y = self.h - 57
        if self.c:
            self.c.scale(PT, PT)
            self.c.setLineJoin(1)

    def _reserve_box(self, x0, y0, x1, y1):
        bounds = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        self.reserved.append(box(*bounds))
        self._reserved_bounds.append(bounds)
        self._reserved_synced += 1

    def _reserve_geom(self, geom):
        self.reserved.append(geom)
        if not geom.is_empty:
            self._reserved_geoms.append((*geom.bounds, geom))
        self._reserved_synced += 1

    def text(
        self,
        x,
        y,
        value,
        size=8,
        color=INK,
        bold=False,
        align="left",
        width=None,
        vertical=False,
    ):
        s = fmt(value)
        if not s:
            return
        font = "VeraBold" if bold else "Vera"
        if width:
            size = min(size, width * PT / stringWidth(s, font, 1))
        length = stringWidth(s, font, size) / PT
        dx = {"left": 0, "right": -length, "center": -length / 2}[align]
        self.strings.append(s)
        if self.c:
            self.c.saveState()
            self.c.setFont(font, size / PT)
            self.c.setFillColor(HexColor(color))
            self.c.translate(x, y)
            if vertical:
                self.c.rotate(90)
            self.c.drawString(dx, 0, s)
            self.c.restoreState()

    def line(self, a, b, color=INK, width=0.2, dash=False):
        self.vectors.append((a, b))
        if self.c:
            self.c.setLineWidth(width)
            self.c.setStrokeColor(HexColor(color))
            self.c.setDash([1.7, 1.15] if dash else [])
            self.c.line(*a, *b)

    def rect(self, x, y, w, h, fill):
        if self.c:
            self.c.setFillColor(HexColor(fill))
            self.c.rect(x, y, w, h, stroke=0, fill=1)

    def poly(self, geom, fill, edge=INK, width=0.24, dash=False):
        for p in pieces(geom):
            if self.c:
                path = self.c.beginPath()
            for ring in (p.exterior, *p.interiors):
                pts = [self.at(point) for point in ring.coords]
                self.vectors.extend(itertools.pairwise(pts))
                if self.c:
                    path.moveTo(*pts[0])
                    for q in pts[1:]:
                        path.lineTo(*q)
                    path.close()
            if self.c:
                self.c.setDash([1.7, 1.15] if dash else [])
                self.c.setLineWidth(width)
                self.c.setStrokeColor(HexColor(edge))
                if fill:
                    self.c.setFillColor(HexColor(fill))
                self.c.drawPath(path, stroke=1, fill=int(bool(fill)), fillMode=0)

    def at(self, p):
        return self.x0 + p[0] / self.scale, self.y0 + p[1] / self.scale

    def frame(self, bounds, north=False, site=False):
        self.bounds = bounds
        a, b, c, d = bounds
        minimum = max((c - a) / (self.side - 52), (d - b) / (self.h - 58))
        if site:
            self.scale = next(
                (
                    s
                    for s in (
                        50,
                        64,
                        75,
                        100,
                        125,
                        150,
                        200,
                        250,
                        300,
                        400,
                        500,
                        750,
                        1000,
                        1500,
                        2000,
                        2500,
                        5000,
                    )
                    if s >= minimum
                ),
                ceil(minimum),
            )
        require(
            self.scale >= minimum,
            f"{self.sheet.title} does not fit {self.m.data.get('paper', 'a3')} at 1:{self.scale}. Use a larger paper or denominator of at least {ceil(minimum)}.",
        )
        self.x0 = (self.side + 6) / 2 - (a + c) / (2 * self.scale)
        self.y0 = self.h / 2 - (b + d) / (2 * self.scale)
        if north:
            x, y = 19, self.h - 29
            self.line((x, y), (x, y + 10), INK, 0.38)
            self.line((x - 2.4, y + 3), (x, y + 10), TEAL, 0.55)
            self.line((x + 2.4, y + 3), (x, y + 10), TEAL, 0.55)
            self.text(x, y + 12, "N", 8, TEAL, True, "center")

    def dims(self, bounds):
        x, y, r, t = bounds
        a, b = self.at((x, y))
        c, d = self.at((r, t))
        low = self.at(self.bounds[:2])[1] - 16
        right = self.at(self.bounds[2:])[0] + 16
        self._reserve_box(a - 2, low - 2, c + 2, low + 5)
        self._reserve_box(right - 5, b - 2, right + 2, d + 2)
        for delta, p, q, vertical in [
            (r - x, (a, low), (c, low), False),
            (t - y, (right, b), (right, d), True),
        ]:
            for i, j in (p, q):
                if vertical:
                    self.line((c + 1, j), (i + 2, j), MID, 0.13)
                else:
                    self.line((i, b - 1), (i, j - 2), MID, 0.13)
                self.line((i - 1.2, j - 1.2), (i + 1.2, j + 1.2), INK, 0.38)
            self.dimensions.append((len(self.vectors), delta))
            self.line(p, q, MID, 0.18)
            self.text(
                (p[0] + q[0]) / 2 - (1.6 if vertical else 0),
                (p[1] + q[1]) / 2 + (0 if vertical else 1.6),
                delta,
                8.5,
                INK,
                True,
                "center",
                vertical=vertical,
            )

    def arrow(self, a, b, color=TEAL):
        angle = atan2(b[1] - a[1], b[0] - a[0])
        self.line(a, b, color, 0.42)
        for f in (-0.43, 0.43):
            self.line(
                b,
                (b[0] - 2.3 * cos(angle + f), b[1] - 2.3 * sin(angle + f)),
                color,
                0.42,
            )

    def tag(self, point, value, color=TEAL, off=0, angle=pi / 2):
        self.tags.append((self.at(point), str(value), color, off, angle))

    def labels(self):
        if not self.tags:
            return
        if self._reserved_synced > len(self.reserved):
            self._reserved_bounds.clear()
            self._reserved_geoms.clear()
            self._reserved_synced = 0
        if self._reserved_synced < len(self.reserved):
            for geom in self.reserved[self._reserved_synced :]:
                if not geom.is_empty:
                    self._reserved_geoms.append((*geom.bounds, geom))
            self._reserved_synced = len(self.reserved)
        for (x, y), value, color, offset, angle in self.tags:
            size = min(7.4, 54 * PT / stringWidth(value, "VeraBold", 1))
            half = stringWidth(value, "VeraBold", size) / (2 * PT) + 1.25
            if offset:
                offset = max(offset, half * abs(cos(angle)) + 2)
            label = None
            x0 = y0 = x1 = y1 = 0.0
            for radius in (
                offset,
                offset + 6,
                offset + 12,
                offset + 19,
                offset + 28,
                offset + 41,
            ):
                for turn in (
                    0,
                    pi,
                    pi / 2,
                    -pi / 2,
                    pi / 4,
                    -pi / 4,
                    0.75 * pi,
                    -0.75 * pi,
                ):
                    u = x + radius * cos(angle + turn)
                    v = y + radius * sin(angle + turn)
                    if (
                        u - half < 10
                        or u + half > self.side - 3
                        or v < 14
                        or v > self.h - 14
                    ):
                        continue
                    x0, y0, x1, y1 = u - half - 0.6, v - 3.0, u + half + 0.6, v + 3.0
                    if any(
                        x0 <= ox1 and ox0 <= x1 and y0 <= oy1 and oy0 <= y1
                        for ox0, oy0, ox1, oy1 in self._reserved_bounds
                    ):
                        continue
                    label = None
                    blocked = False
                    for ox0, oy0, ox1, oy1, geom in self._reserved_geoms:
                        if x0 <= ox1 and ox0 <= x1 and y0 <= oy1 and oy0 <= y1:
                            if label is None:
                                label = box(x0, y0, x1, y1)
                            if label.intersects(geom):
                                blocked = True
                                break
                    if not blocked:
                        break
                else:
                    continue
                break
            else:
                raise ValueError(
                    f"No space for {value} on {self.sheet.code}. Use larger paper or space the features apart."
                )
            if radius > 0:
                self.line((x, y), (u, v), color, 0.19)
            self.rect(u - half, v - 2.4, 2 * half, 4.8, WHITE)
            self.text(u, v - 0.94, value, size, color, True, "center")
            if label is None:
                label = box(x0, y0, x1, y1)
            self.reserved.append(label)
            self._reserved_bounds.append((x0, y0, x1, y1))
            self._reserved_synced += 1

    def panel(self, title, rows):
        x = self.side + 6
        if self.y < 87:
            return
        self.text(x, self.y, title.upper(), 7.6, TEAL, True)
        self.line((x, self.y - 2.6), (self.w - 14, self.y - 2.6), LITE, 0.2)
        self.y -= 9
        for key, val in rows:
            if self.y < 78:
                self.text(x, self.y, "Further entries in CSV schedules", 7.4, MID)
                break
            self.text(x, self.y, key, 8, MID, width=32)
            self.text(self.w - 14, self.y, val, 8, INK, True, "right", 32)
            self.y -= 6.1
        self.y -= 6

    def finish(self, page, total):
        self.labels()
        w, h, x = self.w, self.h, self.side
        self.line((x, 8), (x, h - 8), INK, 0.36)
        for a, b in views.rings(((8, 8), (w - 8, 8), (w - 8, h - 8), (8, h - 8))):
            self.line(a, b, INK, 0.36)
        self.rect(x, h - 29, 78, 21, INK)
        self.rect(x, h - 29, 2.2, 21, TEAL)
        x += 6
        self.text(x, h - 16, "CAD WORKSHOP   /   ARCHITECTURE", 7.5, MINT, True)
        self.text(
            x,
            h - 24,
            self.m.data.get("title", self.m.data["name"]),
            12.8,
            WHITE,
            True,
            width=66,
        )
        self.text(x, h - 37, self.sheet.category.upper(), 7.5, MID, True)
        self.text(x, h - 45, self.sheet.title, 14, INK, True, width=66)
        y = 68
        self.line((x, y + 4), (w - 14, y + 4), TEAL, 0.32)
        for j, s in enumerate(self.notes):
            self.text(x, y - 1 - 5 * j, s, 7.6, MID, width=66)
        if self.scale:
            length = min(
                (
                    10**p * i
                    for p in range(6)
                    for i in (1, 2, 5)
                    if 10**p * i / self.scale >= 20
                ),
                default=self.scale * 40,
            )
            mm = length / self.scale
            for i in range(4):
                self.rect(x + mm * i / 4, 43, mm / 4, 1.7, INK if i % 2 == 0 else LITE)
            self.bar = (len(self.vectors), length)
            self.line((x, 43), (x + mm, 43), INK, 0.24)
            self.text(x, 46.5, "0", 7, MID)
            self.text(x + mm, 46.5, f"{fmt(length)} mm", 7, INK, True, "right")
            self.text(x, 38.2, f"Print at 100%   /   Bar {mm:.3f} mm", 7.4, TEAL, True)
        self.text(x, 32, "Concept only. Verify on site before use.", 7.6, RUST, True)
        self.line((self.side, 28), (w - 8, 28), INK, 0.3)
        self.text(x, 20, self.sheet.code, 15, INK, True)
        self.text(x, 13, f"{page:02}   /   {total:02}", 8, MID, True)
        scale = f"1:{fmt(self.scale)}" if self.scale else "NTS"
        self.text(
            w - 14,
            20,
            f"{self.m.data.get('paper', 'a3').upper()}   /   {scale}",
            10,
            TEAL,
            True,
            "right",
        )
        self.text(
            w - 14,
            13,
            f"MM    /    REV  {self.m.data.get('revision', 'A')}",
            7.5,
            MID,
            True,
            "right",
            39,
        )


def site_plan(p, _):
    from . import site

    model = p.m
    info = site.plan(model)
    spots = info["spots"]
    p.frame(
        extents([info["boundary"], info["footprint"], *(Point(v[:2]) for v in spots)]),
        True,
        True,
    )
    p.poly(info["boundary"], PALE)
    for triangle in site.terrain(model):
        for a, b in views.rings(triangle):
            p.line(p.at(a), p.at(b), LITE, 0.12)
    p.poly(info["boundary"], None, INK, 0.4)
    p.poly(info["buildable"], None, TEAL, 0.42, True)
    p.poly(info["footprint"], MINT, INK, 0.35)
    for level in model.levels.values():
        p.poly(level.polygon, None, TEAL, 0.16)
    p.poly(info["violation"], SAND, RUST, 0.5)
    for i, (x, y, z) in enumerate(spots):
        a, b = p.at((x, y))
        p.line((a - 1, b), (a + 1, b), RUST, 0.38)
        p.line((a, b - 1), (a, b + 1), RUST, 0.38)
        if len(spots) <= 24:
            p.tag((x, y), f"p{i + 1}   {fmt(z)}", RUST, 6)
    rows = table(model, "setbacks")
    if len(rows) <= 24:
        for r in rows:
            a, b = views.endpoints(r)
            p.tag(
                tuple((u + v) / 2 for u, v in zip(a, b)),
                f"{r['edge']}   {fmt(r['length_mm'])}",
                INK,
            )
    p.dims(info["boundary"].bounds)
    for row in table(model, "site"):
        p.panel(
            "Parcel and coverage",
            [
                ("Site area", f"{row['area_m2']:.2f} m²"),
                ("Buildable", f"{row['buildable_m2']:.2f} m²"),
                ("Projection", f"{row['footprint_m2']:.2f} m²"),
                ("Coverage", f"{row['coverage_percent']:.2f}%"),
                ("Setback check", row["status"]),
            ],
        )
    p.panel(
        "Setbacks",
        [("Edge   /   required", "Measured")]
        + [
            (r["edge"] + "   /   " + fmt(r["required_mm"]), fmt(r["measured_mm"]))
            for r in rows
        ],
    )
    p.notes = [
        "Dashed green line encloses buildable area.",
        "Solid fill includes eaves and projections.",
        "Orange fill marks encroachments.",
        f"{len(spots)} spot levels in local Z. Check survey.",
    ]


def draw_opening(p, r, wall, light):
    _, a, b, n = views.opening(r, wall)
    u, v = p.at(a), p.at(b)
    col = LITE if light else BLUE if r["kind"] == "window" else TEAL
    if r["kind"] == "door" and r.get("swing", "none") != "none":
        if r["hinge"] == "end":
            u, v = v, u
        dx, dy = v[0] - u[0], v[1] - u[1]
        radius = hypot(dx, dy)
        prev = v
        for j in range(1, 25):
            t = j * pi / 48
            nxt = (
                u[0] + dx * cos(t) + radius * n[0] * sin(t),
                u[1] + dy * cos(t) + radius * n[1] * sin(t),
            )
            p.line(prev, nxt, col, 0.16)
            prev = nxt
        p.opening_spans.append((len(p.vectors), r["width_mm"]))
        p.line(u, prev, col, 0.4)
        p._reserve_box(*v, *prev)
    else:
        p.opening_spans.append((len(p.vectors), r["width_mm"]))
        for ratio in (0.18, 0.5, 0.82):
            i, j = (v * wall["thickness_mm"] * ratio / p.scale for v in n)
            p.line(
                (u[0] - i, u[1] - j),
                (v[0] - i, v[1] - j),
                col,
                0.33,
                r["kind"] == "overhead-door",
            )
    if not light:
        p.tag(
            ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), r["id"], col, 7, atan2(-n[1], -n[0])
        )


def stairs(p, level):
    for row in table(p.m, "stairs"):
        if level.id not in (row["level"], row["to"]):
            continue
        up = level.id == row["level"]
        dx, dy = {"north": (0, 1), "south": (0, -1), "east": (1, 0), "west": (-1, 0)}[
            row["direction"]
        ]

        def along(q, row=row, dx=dx, dy=dy):
            return (
                row["x_mm"] + q * dx * row["run_mm"],
                row["y_mm"] + q * dy * row["run_mm"],
            )

        a, b = along(0.08), along(0.92)
        if up:
            p.arrow(p.at(a), p.at(b))
        else:
            p.arrow(p.at(b), p.at(a))
        p.tag(along(0.50), "UP" if up else "DN", TEAL)


def plan(p, arg):
    level, trade = arg
    model = p.m
    elems = [e for e in model.elements if e.level == level.id]
    parts = [
        e
        for e in elems
        if e.role
        in (
            "deck",
            "porch",
            "porch-post",
            "stair-tread",
            "guard",
            "handrail",
            "railing-post",
        )
    ]
    openings = table(model, "openings", level.id)
    walls = {r["id"]: r for r in table(model, "walls", level.id)}
    outline = level.polygon
    bounds = [outline, *[e.footprint for e in parts]]
    for r in openings:
        if r["kind"] == "door":
            _, a, b, normal = views.opening(r, walls[r["wall"]])
            for point in (a, b):
                bounds.append(
                    Point(*(val + n * r["width_mm"] for val, n in zip(point, normal)))
                )
    p.frame(extents(bounds), True)
    if not trade:
        p.poly(outline, "#FCFBF7")
        for e in parts:
            p.poly(
                e.footprint,
                SAND if e.role in ("deck", "porch", "stair-tread") else MID,
                MID,
                0.18,
            )
        for r in table(model, "stairs"):
            if r["to"] == level.id:
                poly = r["hole_xy_mm"]
                p.poly(
                    Polygon(json.loads(poly) if isinstance(poly, str) else poly),
                    PALE,
                    MID,
                    0.27,
                    True,
                )
                for e in model.elements:
                    if (
                        e.level == r["level"]
                        and e.role == "stair-tread"
                        and e.props.get("assembly") == r["id"]
                    ):
                        p.poly(e.footprint, None, LITE, 0.19)
        stairs(p, level)
        for r in table(model, "platforms", level.id):
            poly = r["footprint_xy_mm"]
            a = Polygon(json.loads(poly) if isinstance(poly, str) else poly).centroid
            p.tag((a.x, a.y), r["id"], GOLD)
    wall_shape = union_all(
        [e.footprint for e in elems if e.role in ("wall", "partition")]
    )
    p._reserve_geom(
        affine_transform(wall_shape, [1 / p.scale, 0, 0, 1 / p.scale, p.x0, p.y0])
    )
    gaps = [views.opening(r, walls[r["wall"]])[0] for r in openings]
    col = LITE if trade else INK
    p.poly(wall_shape.difference(union_all(gaps)), col, col, 0.12)
    if trade:
        for e in parts:
            p.poly(e.footprint, None, LITE, 0.15)
    for r in openings:
        draw_opening(p, r, walls[r["wall"]], bool(trade))
    p.dims(outline.bounds)
    if trade:
        services(p, level, trade)
        return
    for space in table(model, "spaces", level.id):
        p.tag(
            (space["x_mm"], space["y_mm"]),
            f"{space['id']}   /   {space['net_m2']:.2f} m²",
            MID,
        )
    for r in walls.values():
        a, b = views.endpoints(r)
        if r["kind"] == "partition":
            p.tag(a, r["id"], MID, 8)
            continue
        t = atan2(b[1] - a[1], b[0] - a[0]) - pi / 2
        p.tag(tuple(x * 0.84 + y * 0.16 for x, y in zip(a, b)), r["id"], MID, 7, t)
    a, b, c, d = p.bounds
    for name, axis, coord in views.cuts(model):
        if not (a <= coord <= c if axis == 0 else b <= coord <= d):
            continue
        if axis == 1:
            u, v = (a, coord), (c, coord)
        else:
            u, v = (coord, b), (coord, d)
        p.line(p.at(u), p.at(v), RUST, 0.16, True)
        for q in (u, v):
            p.tag(q, name, RUST, 6, 0 if axis else pi / 2)
    p.panel(
        "Level geometry",
        [
            ("Finished floor Z", level.z),
            ("Clear height", level.height),
            ("Wall / slab", f"{fmt(level.wall)} / {fmt(level.slab)}"),
            ("Outline area", f"{outline.area / 1e6:.2f} m²"),
        ],
    )
    if openings:
        p.panel(
            "Rough openings",
            [
                (r["id"], f"{fmt(r['width_mm'])} × {fmt(r['height_mm'])}")
                for r in openings
            ],
        )
    p.panel(
        "Cut planes",
        [
            (f"Section {name}", f"{'XY'[axis]} = {fmt(coord)}")
            for name, axis, coord in views.cuts(model)
        ],
    )
    p.notes = [
        "Dimensions span the outer wall faces.",
        "Arcs indicate hinge and swing.",
        "Window lines show rough openings.",
        "Confirm clear widths and stair headroom.",
    ]


def services(p, level, trade):
    routes = [r for r in table(p.m, "routes", level.id) if r["trade"] == trade]
    fixtures = [r for r in table(p.m, "fixtures", level.id) if r["trade"] == trade]
    systems = {}
    for r in routes:
        a, b = views.endpoints(r)
        system = r["system"]
        col = SYSTEMS[system]
        systems[system] = col
        if a == b:
            p.poly(Point(a).buffer(2.6 * p.scale, quad_segs=8), None, col, 0.42)
        else:
            p.line(p.at(a), p.at(b), col, 0.66, system in ("drain", "lighting"))
            p._reserve_geom(LineString([p.at(a), p.at(b)]))
    for r in fixtures:
        a = r["x_mm"], r["y_mm"]
        p.poly(Point(a).buffer(1.5 * p.scale, quad_segs=6), WHITE, INK, 0.38)
        x, y = p.at(a)
        p._reserve_box(x - 2.6, y - 2.6, x + 2.6, y + 2.6)
        p.tag(a, r["id"], INK, 6)
    if systems:
        p.panel("Route key", [])
        for system, col in systems.items():
            x = p.side + 6
            p.line(
                (x, p.y + 3),
                (x + 13, p.y + 3),
                col,
                0.75,
                system in ("drain", "lighting"),
            )
            p.text(x + 17, p.y + 2, system, 8, col, True)
            p.y -= 6.2
        p.y -= 6
    p.panel(
        "Fixture / world Z",
        [(r["id"] + "   " + r["kind"], r["z_mm"]) for r in fixtures],
    )
    lengths = defaultdict(float)
    for r in routes:
        lengths[r["route"]] += r["length_mm"]
    if lengths:
        p.panel("Route length", list(lengths.items()))
    p.notes = [
        "Diagrammatic points and centerlines.",
        "Outer rings show changes in elevation.",
        "See routes.csv for exact XYZ points.",
        "Verify sizing, isolation and clearances.",
    ]


def roof(p, _):
    facets = sorted(
        (e for e in p.m.elements if e.role in ("roof", "porch-roof")),
        key=lambda e: e.bounds[5],
    )
    bounds = extents([e.footprint for e in facets])
    p.frame(extents([box(*bounds), *(v.polygon for v in p.m.levels.values())]), True)
    for i, e in enumerate(facets):
        p.poly(
            e.footprint,
            (MINT, "#E2F1EF")[i % 2] if e.role == "roof" else SAND,
            INK,
            0.34,
        )
        nx, ny, nz = e.area_vector
        if nz == 0:
            continue
        dx, dy = nx / nz, ny / nz
        slope = hypot(dx, dy)
        low = e.footprint.representative_point()
        center = (low.x, low.y)
        pitch = fmt(12 * slope) + "/12" if slope > 0.00001 else "FLAT"
        if slope > 0.00001:
            x, y = p.at(center)
            u, v = dx / slope, dy / slope
            p.arrow((x - 5 * u, y - 5 * v), (x + 5 * u, y + 5 * v))
        p.tag(center, pitch, TEAL, 6, atan2(dy, dx) + pi / 2)
    for level in p.m.levels.values():
        p.poly(level.polygon, None, MID, 0.2, True)
    colors = {"ridge": RUST, "valley": BLUE, "hip": GOLD, "break": TEAL}
    lengths = defaultdict(float)
    for r in table(p.m, "roof-edges"):
        kind = r["type"]
        if kind in colors:
            a, b = views.endpoints(r)
            p.line(p.at(a), p.at(b), colors[kind], 0.53)
            lengths[kind] += r["length_mm"]
    p.dims(bounds)
    rows = table(p.m, "roofs")
    p.panel("Roof planes", [(r["id"], f"{r['area_m2']:.2f} m²") for r in rows])
    p.panel(
        "Vertical limits",
        [
            ("Lowest Z", min(e.bounds[2] for e in facets)),
            ("Highest Z", max(e.bounds[5] for e in facets)),
        ],
    )
    if lengths and p.y > 89 + len(lengths) * 6.2:
        p.panel("Seams   /   true lengths", [])
        for kind, length in lengths.items():
            x = p.side + 6
            p.line((x, p.y + 3), (x + 13, p.y + 3), colors[kind], 0.68)
            p.text(x + 17, p.y + 2, kind, 8, colors[kind], True)
            p.text(p.w - 14, p.y + 2, length, 8, INK, True, "right")
            p.y -= 6.2
    p.notes = [
        "Arrows point downhill. Pitch is rise per 12.",
        "Dashed lines mark outer wall faces.",
        "Dimensions span projected roof edges.",
        "Check drainage and member sizing.",
    ]


FACADE = {
    "wall": "#F6EFE4",
    "roof-infill": "#F6EFE4",
    "roof": "#587788",
    "window": SKY,
    "door": MINT,
    "overhead-door": "#AACCC8",
    "slab": "#D8DBD9",
    "foundation": "#ABB8BB",
    "guard": PALE,
    "porch-roof": MID,
}
CUT = {
    "wall": INK,
    "partition": INK,
    "roof-infill": INK,
    "roof": TEAL,
    "foundation": MID,
    "slab": MID,
    "door": RUST,
    "window": BLUE,
}


def key_plan(p, view):
    """Locate the observer or section plane against the base outline."""
    if p.y < 135:
        return
    p.panel("Location   /   NTS", [])
    base = next(iter(p.m.levels.values())).polygon
    a, b, c, d = base.bounds
    q = min(45 / (c - a), 32 / (d - b))
    x, y = p.side + 39, p.y - 16

    def at(u, v):
        return x + q * (u - (a + c) / 2), y + q * (v - (b + d) / 2)

    for u, v in itertools.pairwise(base.exterior.coords):
        p.line(at(*u), at(*v), MID, 0.45)
    x0, y0 = at(a, b)
    x1, y1 = at(c, d)
    if isinstance(view, tuple):
        _, axis, coord = view
        if axis == 0:
            u = at(coord, b)[0]
            p.line((u, y0 - 2), (u, y1 + 2), RUST, 0.32, True)
            p.arrow((u + 4, y0 - 3), (u - 3, y0 - 3), RUST)
        else:
            v = at(a, coord)[1]
            p.line((x0 - 2, v), (x1 + 2, v), RUST, 0.32, True)
            p.arrow((x0 - 3, v - 4), (x0 - 3, v + 3), RUST)
    else:
        dx, dy = {"South": (0, -1), "North": (0, 1), "West": (-1, 0), "East": (1, 0)}[
            view
        ]
        a = x + (x1 - x) * dx
        b = y + (y1 - y) * dy
        p.arrow((a + 8 * dx, b + 8 * dy), (a + dx, b + dy), TEAL)
    p.text(p.side + 8, y + 14, "N", 7.2, TEAL, True, "center")
    p.arrow((p.side + 8, y + 7), (p.side + 8, y + 12))


def vertical(p, view):
    cut = isinstance(view, tuple)
    polygons = views.profile(p.m, view) if cut else views.elevation(p.m, view)
    require(polygons, f"Empty section or projection {view}")
    bounds = extents([g for _, g in polygons])
    p.frame(bounds)
    left, bottom, right, top = bounds
    x0, y0 = p.at((left, bottom))
    x1, _y1 = p.at((right, top))
    datums = {lev.z: lev.id for lev in p.m.levels.values()}
    datums[top] = "Highest point"
    last = None
    for z in sorted(datums):
        _, y = p.at((0, z))
        if y < y0 - 0.01:
            continue
        p.line((x0 - 6, y), (x1 + 5, y), LITE, 0.18, True)
        if not last or y - last > 5:
            p.text(x0 - 7, y - 0.8, fmt(z), 7, MID, True, "right", max(8, x0 - 17))
            last = y
    for role, geom in polygons:
        color = (CUT if cut else FACADE).get(role, TEAL if cut else "#CFA981")
        p.poly(geom, color, INK, 0.29 if cut else 0.22)
        if not cut and role in ("window", "overhead-door"):
            for g in pieces(geom):
                a, b, c, d = g.bounds
                if role == "window":
                    p.line(p.at((a, (b + d) / 2)), p.at((c, (b + d) / 2)), BLUE, 0.21)
                    p.line(p.at(((a + c) / 2, b)), p.at(((a + c) / 2, d)), BLUE, 0.21)
                else:
                    for i in range(1, 5):
                        y = b + (d - b) * i / 5
                        p.line(p.at((a, y)), p.at((c, y)), TEAL, 0.16)
    p.dims(bounds)
    if cut:
        name, axis, coord = view
        p.panel(
            f"Section {name}  /  {name}",
            [
                ("Cut plane", f"{'XY'[axis]} = {fmt(coord)}"),
                ("Looking", "West" if axis == 0 else "North"),
                ("Cut categories", len(polygons)),
            ],
        )
    else:
        p.panel(
            "Projection",
            [
                ("View from", view),
                ("Horizontal", fmt(right - left)),
                ("Vertical", fmt(top - bottom)),
            ],
        )
    p.panel(
        "World datums",
        [(v, z) for z, v in sorted(datums.items())] + [("Lowest point", bottom)],
    )
    p.panel("Clear heights", [(lev.id, lev.height) for lev in p.m.levels.values()])
    key_plan(p, view)
    p.notes = (
        [
            "Cut material only. No background faces.",
            "Colored cuts include roof and access.",
        ]
        if cut
        else ["Opening lines are symbolic.", "Exterior projection includes roof edges."]
    ) + [
        "Dimensions span visible model extents.",
        "Confirm bearing, loads and connections.",
    ]


TABLES = [
    ("levels", "Storeys", "id z_mm height_mm slab_mm gross_m2 net_m2 stair_void_m2"),
    ("spaces", "Clear spaces", "id level net_m2 x_mm y_mm"),
    ("walls", "Walls", "id level kind length_mm height_mm thickness_mm net_m2"),
    (
        "openings",
        "Rough openings",
        "id wall kind offset_mm width_mm height_mm sill_mm swing hinge",
    ),
    ("stairs", "Stair flights", "id level to risers rise_mm going_mm width_mm run_mm"),
    ("platforms", "Outdoor platforms", "id level kind span_mm depth_mm z_mm gate_mm"),
    (
        "roofs",
        "Roof planes",
        "id level style pitch area_m2 thickness_mm low_mm high_mm",
    ),
    ("fixtures", "Services", "id level trade kind x_mm y_mm z_mm"),
    ("service-lengths", "Systems", "trade system routes segments length_m"),
]


def schedules(m):
    _, h = PAPER[m.data.get("paper", "a3")]
    free = full = int((h - 31) / 7)
    blocks = []
    for source, title, columns in TABLES:
        rows = table(m, source)
        while rows:
            if free < 4:
                yield blocks
                blocks = []
                free = full
            chunk = rows[: free - 3]
            blocks.append((title, columns.split(), chunk))
            free -= 3 + len(chunk)
            rows = rows[len(chunk) :]
    if blocks:
        yield blocks


def schedule(p, blocks):
    p.scale = None
    left, right = 15, p.side - 7
    y = p.h - 19
    for title, columns, rows in blocks:
        p.text(left, y, title, 11, INK, True)
        y -= 6
        weights = [
            1.65 if c in ("id", "wall", "level", "kind", "to") else 1 for c in columns
        ]
        unit = (right - left) / sum(weights)
        p.rect(left, y - 2.2, right - left, 6.3, TEAL)
        x = left
        for c, w in zip(columns, weights):
            label = (
                c.removesuffix("_mm").replace("_m2", " m²").replace("_", " ").upper()
            )
            p.text(x + 2, y, label, 7.3, WHITE, True, width=w * unit - 3)
            x += unit * w
        for i, r in enumerate(rows):
            y -= 7
            if not i % 2:
                p.rect(left, y - 2.2, right - left, 6.7, PALE)
            x = left
            for c, w in zip(columns, weights):
                p.text(x + 2, y, r[c], 8, INK, bold=c == columns[0], width=w * unit - 3)
                x += unit * w
        y -= 14
    p.panel("Index", [(title, len(rows)) for title, _, rows in blocks])
    p.notes = [
        "Dimensions in mm unless marked.",
        "Areas in m². System lengths in m.",
        "Offsets follow directed wall starts.",
        "Use CSV files for full precision.",
    ]


def sheets(m):
    if "site" in m.data:
        yield Sheet("C-101", "Site and setbacks", "Site plan", site_plan)
    for i, level in enumerate(m.levels.values(), 1):
        yield Sheet(f"A-{100 + i}", level.id, "Floor plan", plan, (level, None))
    if any(e.role in ("roof", "porch-roof") for e in m.elements):
        yield Sheet("A-190", "Roof plan", "Envelope", roof)
    for i, direction in enumerate(("South", "East", "North", "West"), 1):
        yield Sheet(
            f"A-{200 + i}", direction + " elevation", "Exterior", vertical, direction
        )
    for i, cut in enumerate(views.cuts(m), 1):
        yield Sheet(
            f"A-{300 + i}",
            f"Section {cut[0]}-{cut[0]}",
            "Building section",
            vertical,
            cut,
        )
    for prefix, trade in [("E", "electrical"), ("P", "plumbing")]:
        for i, level in enumerate(m.levels.values(), 1):
            if any(
                r["trade"] == trade
                for name in ("fixtures", "routes")
                for r in table(m, name, level.id)
            ):
                yield Sheet(
                    f"{prefix}-{100 + i}",
                    level.id,
                    trade + " plan",
                    plan,
                    (level, trade),
                )
    for i, blocks in enumerate(schedules(m), 1):
        yield Sheet(
            f"A-{600 + i}", "Schedules", "Dimensions and counts", schedule, blocks
        )


def _pages(m, canvas=None):
    jobs = list(sheets(m))
    for i, job in enumerate(jobs, 1):
        p = Plate(m, job, canvas)
        job.draw(p, job.arg)
        p.finish(i, len(jobs))
        if canvas:
            canvas.bookmarkPage(job.code)
            canvas.addOutlineEntry(
                f"{job.code}   {job.category} / {job.title}", job.code
            )
            canvas.showPage()
        yield p


def write(path, model):
    canvas = Canvas(
        str(path),
        pagesize=tuple(n * PT for n in PAPER[model.data.get("paper", "a3")]),
        invariant=1,
        pageCompression=1,
    )
    canvas.setTitle(model.data.get("title", model.data["name"]))
    canvas.setAuthor("CAD Workshop")
    for _ in _pages(model, canvas):
        pass
    canvas.save()


def _pdf_labels(path):
    doc = pypdfium2.PdfDocument(str(path))
    pages = []
    buf = ctypes.create_string_buffer(256)
    ptr = ctypes.cast(buf, ctypes.POINTER(pdfium_c.FPDF_WCHAR))
    try:
        for page in doc:
            tp = None
            try:
                tp = page.get_textpage()
                labels = []
                page_raw = page.raw
                tp_raw = tp.raw
                for idx in range(pdfium_c.FPDFPage_CountObjects(page_raw)):
                    obj = pdfium_c.FPDFPage_GetObject(page_raw, idx)
                    if pdfium_c.FPDFPageObj_GetType(obj) != pdfium_c.FPDF_PAGEOBJ_TEXT:
                        continue
                    bufsize = pdfium_c.FPDFTextObj_GetText(obj, tp_raw, None, 0)
                    if bufsize <= 2:
                        continue
                    if bufsize > len(buf):
                        buf = ctypes.create_string_buffer(bufsize)
                        ptr = ctypes.cast(buf, ctypes.POINTER(pdfium_c.FPDF_WCHAR))
                    written = pdfium_c.FPDFTextObj_GetText(obj, tp_raw, ptr, bufsize)
                    if written <= 2:
                        continue
                    text = buf.raw[: written - 2].decode("utf-16-le").strip()
                    if text:
                        labels.append(text)
                pages.append(labels)
            finally:
                if tp is not None:
                    tp.close()
                page.close()
    finally:
        doc.close()
    return pages


def verify(path, model):
    pdf = PdfReader(path)
    page_labels = _pdf_labels(path)
    require(len(page_labels) == len(pdf.pages), "Unexpected drawing sheet count")
    ids = []
    scales = {}
    bars = {}
    n = spans = 0
    for i, p in enumerate(_pages(model)):
        code = p.sheet.code
        require(i < len(pdf.pages), f"Missing sheet {code}")
        page = pdf.pages[i]
        require(
            page.user_unit == 1
            and page.rotation == 0
            and all(
                dist(tuple(float(v) / PT for v in media), (0, 0, p.w, p.h)) < 0.01
                for media in (page.mediabox, page.cropbox)
            ),
            f"Incorrect physical page size on {code}",
        )
        labels = page_labels[i]
        require(
            [" ".join(s.split()) for s in labels]
            == [" ".join(s.split()) for s in p.strings],
            f"Label or schedule mismatch on {code}",
        )
        actual = list(segments(page))
        require(len(actual) == len(p.vectors), f"Missing geometry on {code}")
        for (a, b), (c, d) in zip(actual, p.vectors):
            require(
                dist(a, c) < 0.005 and dist(b, d) < 0.005,
                f"Geometry mismatch on {code}",
            )
        if p.bar:
            scales[code] = p.scale
            for index, value in [*p.dimensions, *p.opening_spans, p.bar]:
                measured = dist(*actual[index])
                require(
                    abs(measured - value / p.scale) < 0.005,
                    f"Incorrect dimension scale on {code}",
                )
            bars[code] = round(measured, 4)
            n += len(p.dimensions)
            spans += len(p.opening_spans)
        ids.append(code)
    require(len(ids) == len(pdf.pages), "Unexpected extra drawing sheet")
    return {
        "drawing_pages": len(ids),
        "drawing_sheet_ids": ids,
        "drawing_scales": scales,
        "drawing_bar_mm": bars,
        "drawing_dimensions": n,
        "drawing_opening_spans": spans,
        "drawing_sections": [
            {"name": name, "axis": "XY"[i], "mm": coord}
            for name, i, coord in views.cuts(model)
        ],
    }
