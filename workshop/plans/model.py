"""Orthogonal plan geometry. All internal coordinates and dimensions are millimeters."""

import math
import re
from dataclasses import dataclass

from shapely import LineString, Point, Polygon, box, union_all

PAPERS = {
    "letter": (279.4, 215.9),
    "tabloid": (431.8, 279.4),
    "a4": (297, 210),
    "a3": (420, 297),
    "a2": (594, 420),
    "arch-d": (914.4, 609.6),
}
EPS = 1e-5
ASSUMED_WALL_HEIGHT_MM = 2438.4  # 8 feet for a standalone plan with no vertical brief.


def check(test, message):
    if not test:
        raise ValueError(message)


def fields(row, required, optional="", label="design"):
    check(isinstance(row, dict), f"{label} must be a table")
    missing = set(required.split()) - row.keys()
    extra = row.keys() - set((required + " " + optional).split())
    check(
        not missing and not extra,
        f"Check {label} fields. Missing {sorted(missing)}, unknown {sorted(extra)}",
    )


def number(x, positive=True):
    check(
        type(x) in (float, int) and -1e7 < x < 1e7 and (not positive or x > 0),
        f"Invalid dimension {x!r}",
    )
    return x


def label(value, n):
    check(
        isinstance(value, str)
        and value.isascii()
        and value.isprintable()
        and value.strip()
        and len(value) <= n,
        f"Expected 1-{n} printable ASCII characters, got {value!r}",
    )
    return value


def move(p, d, t):
    return (p[0] + d[0] * t, p[1] + d[1] * t)


@dataclass(frozen=True)
class Wall:
    id: str
    start: tuple
    end: tuple
    thickness: float

    @property
    def axis(self):
        return LineString((self.start, self.end))

    @property
    def along(self):
        return tuple((b - a) / self.axis.length for a, b in zip(self.start, self.end))

    @property
    def left(self):
        x, y = self.along
        return (-y, x)

    def at(self, d, s=0):
        return move(move(self.start, self.along, d), self.left, s)

    @property
    def footprint(self):
        return self.axis.buffer(self.thickness / 2, cap_style="square")


@dataclass(frozen=True)
class Opening:
    id: str
    wall: Wall
    offset: float
    width: float
    height: float
    sill: float
    hinge: str = ""
    swing: str = ""

    @property
    def kind(self):
        return "door" if self.hinge else "window"

    @property
    def endpoints(self):
        return self.wall.at(self.offset), self.wall.at(self.offset + self.width)

    @property
    def cut(self):
        t = self.wall.thickness / 2
        a = self.wall.at(self.offset, -t)
        b = self.wall.at(self.offset + self.width, t)
        return box(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))

    @property
    def lines(self):
        if self.hinge:
            c, _, tip = self.leaf
            return [(c, tip)]
        w = self.wall
        return [
            (
                w.at(self.offset, y * w.thickness),
                w.at(self.offset + self.width, y * w.thickness),
            )
            for y in (-0.32, 0, 0.32)
        ]

    @property
    def leaf(self):
        side = 1 if self.swing == "left" else -1
        h = self.offset + (0 if self.hinge == "start" else self.width)
        pivot = self.wall.at(h, side * self.wall.thickness / 2)
        closed = move(
            pivot, self.wall.along, self.width if self.hinge == "start" else -self.width
        )
        return pivot, closed, move(pivot, self.wall.left, side * self.width)

    @property
    def arc(self):
        center, a, b = self.leaf

        def angle(p):
            return (
                round(math.degrees(math.atan2(p[1] - center[1], p[0] - center[0])))
                % 360
            )

        start, end = angle(a), angle(b)
        if (end - start) % 360 != 90:
            start, end = end, start
        return center, start, end

    @property
    def sector(self):
        pivot, start, _ = self.arc
        angles = [math.radians(start + i / 2) for i in range(181)]
        return Polygon(
            [pivot]
            + [move(pivot, (math.cos(t), math.sin(t)), self.width) for t in angles]
        )


@dataclass(frozen=True)
class Room:
    name: str
    at: tuple
    polygon: Polygon


@dataclass(frozen=True)
class Dimension:
    axis: str
    start: tuple
    end: tuple
    at: float

    @property
    def length(self):
        i = 0 if self.axis == "x" else 1
        return abs(self.end[i] - self.start[i])

    @property
    def line(self):
        return tuple(
            (p[0], self.at) if self.axis == "x" else (self.at, p[1])
            for p in (self.start, self.end)
        )


@dataclass
class Plan:
    title: str
    revision: str
    units: str
    paper: str
    scale: int
    walls: dict
    openings: list
    rooms: list
    solid: object
    envelope: Polygon
    dimensions: list

    @property
    def bounds(self):
        return self.envelope.bounds

    @property
    def net(self):
        return sum(r.polygon.area for r in self.rooms)

    def area(self, area_mm2):
        if self.units == "in":
            return f"{area_mm2 / 304.8**2:.1f} ft²"
        return f"{area_mm2 / 1e6:.2f} m²"

    def length(self, mm):
        if self.units == "mm":
            return f"{mm:.2f}".rstrip("0").rstrip(".")
        # Round once before splitting so 11.99 inches rolls over cleanly.
        ft, rem = divmod(round(mm * 16 / 25.4), 192)
        inches, num = divmod(rem, 16)
        g = math.gcd(num, 16)
        frac = f" {num // g}/{16 // g}" if num else ""
        return f"{ft}'-{inches}{frac}\""


def parse(data, *, paper=None, scale=None):
    fields(
        data,
        "name kind units title revision paper scale walls",
        "doors windows rooms dimensions",
    )
    check(
        data["kind"] == "plan" and data["units"] in ("in", "mm"),
        "Expected plan units in or mm",
    )
    units = data["units"]
    k = 25.4 if units == "in" else 1

    def length(v):
        return round(number(v) * k, 6)

    def point(p):
        check(isinstance(p, list) and len(p) == 2, f"Expected [x, y], got {p!r}")
        return tuple(round(number(n, False) * k, 6) for n in p)

    paper = data["paper"] if paper is None else paper
    scale = data["scale"] if scale is None else scale
    check(
        isinstance(paper, str) and paper in PAPERS,
        f"Unknown paper. Choose from {list(PAPERS)}",
    )
    check(
        type(scale) is int and 1 <= scale <= 1000,
        "Scale must be a positive integer denominator up to 1000",
    )
    ids = set()

    def rows(key, keys):
        records = data.get(key, [])
        check(isinstance(records, list), f"{key} must be an array of tables")
        for row in records:
            fields(row, keys, label=key)
            if "id" in row:
                ident = label(row["id"], 12 if key == "walls" else 4)
                check(
                    re.fullmatch("[a-zA-Z][a-zA-Z0-9_-]*", ident) and ident not in ids,
                    f"Invalid or duplicate ID {ident}",
                )
                ids.add(ident)
            yield row

    walls = {}
    for item in rows("walls", "id start end thickness"):
        w = Wall(
            item["id"],
            point(item["start"]),
            point(item["end"]),
            length(item["thickness"]),
        )
        check(
            sum(a != b for a, b in zip(w.start, w.end)) == 1,
            f"{w.id} must be horizontal or vertical and nonzero",
        )
        check(w.thickness > 0, f"Invalid wall thickness for {w.id}")
        walls[w.id] = w
    check(walls, "At least one enclosed space is required")
    for w in walls.values():
        others = [v.axis for v in walls.values() if v != w]
        for p in (w.start, w.end):
            check(
                any(a.distance(Point(p)) < EPS for a in others),
                f"Unjoined endpoint on {w.id} at {p} mm",
            )
        check(
            not any(a.intersection(w.axis).length > EPS for a in others),
            f"Overlapping wall centerlines at {w.id}",
        )
    # A topological room is the clear region bounded by the uncut wall faces.
    full = union_all([w.footprint for w in walls.values()], grid_size=EPS)
    check(
        full.geom_type == "Polygon" and full.interiors,
        "Expected one connected plan with closed rooms",
    )
    spaces = [Polygon(ring) for ring in full.interiors]
    envelope = Polygon(full.exterior)
    rooms = []
    for item in rows("rooms", "name at"):
        name = label(item["name"], 28)
        at = point(item["at"])
        found = next((r for r in spaces if r.contains(Point(at))), None)
        check(
            found is not None, f"Room {name} must be inside a distinct enclosed space"
        )
        rooms.append(Room(name, at, found))
        spaces.remove(found)
    for space in sorted(spaces, key=lambda p: p.bounds):
        rooms.append(
            Room(
                f"Room {len(rooms) + 1}",
                tuple(space.representative_point().coords[0]),
                space,
            )
        )

    openings = []
    for key, extra in (("doors", "hinge swing"), ("windows", "sill")):
        for row in rows(key, "id wall offset width height " + extra):
            oid = row["id"]
            wall = walls.get(label(row["wall"], 12))
            check(wall, f"{oid} references an unknown wall")
            if key == "doors":
                check(
                    row["hinge"] in ("start", "end")
                    and row["swing"] in ("left", "right"),
                    f"Invalid hinge or swing on {oid}",
                )
            sill = number(row.get("sill", 0), False) * k
            o = Opening(
                oid,
                wall,
                length(row["offset"]),
                length(row["width"]),
                length(row["height"]),
                sill,
                row.get("hinge", ""),
                row.get("swing", ""),
            )
            check(
                o.width > 0
                and o.height > 0
                and sill >= 0
                and o.offset + o.width < wall.axis.length,
                f"{oid} must lie within {wall.id} and have valid dimensions",
            )
            check(
                all(
                    not o.cut.intersects(v.footprint)
                    for v in walls.values()
                    if v != wall
                ),
                f"{oid} touches a wall junction",
            )
            for prev in openings:
                check(
                    not o.cut.intersects(prev.cut),
                    f"{oid} overlaps or touches {prev.id}",
                )
            openings.append(o)

    solid = full.difference(
        union_all([o.cut for o in openings], grid_size=EPS), grid_size=EPS
    )
    check(
        solid.is_valid
        and math.isclose(
            full.area - solid.area, sum(o.cut.area for o in openings), abs_tol=0.01
        ),
        "Openings did not cut cleanly",
    )
    sectors = {}
    for door in (o for o in openings if o.hinge):
        sector = door.sector
        check(
            sector.intersection(full).area < 0.01, f"{door.id} swing intersects a wall"
        )
        for key, other in sectors.items():
            check(
                sector.intersection(other).area < 0.01,
                f"{door.id} swing overlaps {key}",
            )
        sectors[door.id] = sector
    dims = []
    for row in rows("dimensions", "axis start end at"):
        dim = Dimension(
            row["axis"],
            point(row["start"]),
            point(row["end"]),
            number(row["at"], False) * k,
        )
        check(
            dim.axis in ("x", "y") and dim.length > 0,
            "Expected an x or y dimension with a nonzero span",
        )
        dims.append(dim)
    return Plan(
        label(data["title"], 42),
        label(data["revision"], 8),
        units,
        paper,
        scale,
        walls,
        openings,
        rooms,
        solid,
        envelope,
        dims,
    )
