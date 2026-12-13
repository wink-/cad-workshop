"""The single source of dimensions for the envelope, timber and drawings."""

import math
from dataclasses import dataclass
from shapely import Polygon, Point, box, union_all
from ..plans.model import EPS, check, fields, number, parse, Plan, Wall


@dataclass(frozen=True)
class Run:
    wall: Wall
    axis: int  # 0 for the XZ profile in an east-west wall, 1 for YZ
    start: float  # Absolute coordinates, sorted irrespective of wall direction
    end: float
    front: float
    side: str
    openings: list

    @property
    def back(self):
        return self.front + self.wall.thickness

    @property
    def length(self):
        return self.end - self.start

    @property
    def footprint(self):
        args = (self.start, self.front, self.end, self.back)
        return (
            box(*args)
            if not self.axis
            else box(self.front, self.start, self.back, self.end)
        )


@dataclass(frozen=True)
class Spec:
    wall_height: float
    overhang: float
    floor_deck: float
    roof_deck: float
    face: float
    header_depth: float
    joist_depth: float
    rafter_depth: float
    stud_spacing: float
    joist_spacing: float
    rafter_spacing: float
    pitch: float
    section_x: float
    section_y: float
    waste_percent: float


@dataclass(frozen=True)
class Piece:
    """Extrude a vertical polygon along the other horizontal axis."""

    id: str
    group: str
    role: str
    axis: int
    front: float
    back: float
    profile: Polygon
    # Only lumber has a cut. Length is the actual long edge.
    length: float = 0
    depth: float = 0
    angle_start: float = 0
    angle_end: float = 0
    short: float = 0
    opening: str = ""

    @property
    def volume(self):
        return (self.back - self.front) * self.profile.area

    def xyz(self, u, z, v):
        return (u, v, z) if self.axis == 0 else (v, u, z)

    @property
    def bounds(self):
        a, b, c, d = self.profile.bounds
        return self.xyz(a, b, self.front), self.xyz(c, d, self.back)


@dataclass
class Building:
    plan: Plan
    spec: Spec
    runs: list
    shell: list
    frame: list

    @property
    def slope(self):
        return self.spec.pitch / 12

    @property
    def factor(self):
        return math.hypot(1, self.slope)

    @property
    def angle(self):
        return math.degrees(math.atan(self.slope))

    @property
    def width(self):
        x, _, u, _ = self.plan.bounds
        return u - x

    @property
    def span(self):
        _, y, _, v = self.plan.bounds
        return v - y

    @property
    def floor_z(self):
        return -self.spec.floor_deck - self.spec.joist_depth

    @property
    def peak(self):
        s = self.spec
        return (
            s.wall_height
            + self.span / 2 * self.slope
            + (s.rafter_depth + s.roof_deck) * self.factor
        )

    @property
    def roof_area(self):
        e = 2 * self.spec.overhang
        return (self.width + e) * (self.span + e) * self.factor

    def roof_z(self, y):
        _, lo, _, hi = self.plan.bounds
        return self.spec.wall_height + min(y - lo, hi - y) * self.slope

    def slopes(self, depth):
        _, lo, _, hi = self.plan.bounds
        mid = (lo + hi) / 2
        for side, a, b in (
            ("south", lo - self.spec.overhang, mid),
            ("north", mid, hi + self.spec.overhang),
        ):
            low, high = self.roof_z(a), self.roof_z(b)
            dz = depth * self.factor
            yield side, Polygon([(a, low), (b, high), (b, high + dz), (a, low + dz)])


def wall_runs(plan):
    """Full-width eave walls own corners. Terminating runs butt to the host face."""
    x, y, u, v = plan.bounds
    check(
        plan.envelope.equals(plan.envelope.envelope),
        "Buildings require a rectangular footprint",
    )
    by_side = {}
    runs = []
    for wall in plan.walls.values():
        axis = 0 if wall.along[0] else 1
        a, b = sorted((wall.start[axis], wall.end[axis]))
        thickness = wall.thickness
        front = wall.start[1 - axis] - thickness / 2
        low, high = (x, u) if axis else (y, v)
        side = ""
        if abs(front - low) < EPS:
            side = "west" if axis else "south"
        if abs(front + thickness - high) < EPS:
            side = "east" if axis else "north"
        if side:
            check(side not in by_side, "Use a single continuous exterior wall per side")
            by_side[side] = thickness
        if side in ("south", "north"):
            check(
                abs(a - thickness / 2 - x) < EPS and abs(b + thickness / 2 - u) < EPS,
                "Check exterior corners",
            )
            a, b = x, u
        else:
            ends = sorted((wall.start, wall.end), key=lambda p: p[axis])
            for pos, end in enumerate(ends):
                point = Point(end)
                hosts = [
                    w
                    for w in plan.walls.values()
                    if w.along[1 - axis] and w.axis.distance(point) < EPS
                ]
                check(len(hosts) == 1, f"{wall.id} must end on a perpendicular wall")
                if pos:
                    b -= hosts[0].thickness / 2
                else:
                    a += hosts[0].thickness / 2
        cuts = []
        for o in plan.openings:
            if o.wall == wall:
                left, right = sorted(p[axis] for p in o.endpoints)
                cuts.append((left, right, o))
        runs.append(Run(wall, axis, a, b, front, side, sorted(cuts)))
    check(
        len(by_side) == 4 and len(set(by_side.values())) == 1,
        "Use four continuous exterior walls of equal thickness",
    )
    footprints = [r.footprint for r in runs]
    union = union_all(footprints, grid_size=EPS)
    area = plan.envelope.area - sum(room.polygon.area for room in plan.rooms)
    check(
        abs(union.area - area) < 0.1
        and abs(sum(p.area for p in footprints) - area) < 0.1,
        "Unsupported wall junction. Interior walls must butt into continuous runs without crossing",
    )
    return runs


def envelope(b):
    s = b.spec
    x, y, u, v = b.plan.bounds
    yield Piece("floor", "floor", "floor-zone", 0, y, v, box(x, b.floor_z, u, 0))
    for r in b.runs:
        poly = box(r.start, 0, r.end, s.wall_height)
        for a, c, o in r.openings:
            poly = poly.difference(box(a, o.sill, c, o.sill + o.height))
        check(isinstance(poly, Polygon) and poly.is_valid, "Invalid wall profile")
        yield Piece(
            "wall-" + r.wall.id, r.wall.id, "wall", r.axis, r.front, r.back, poly
        )
        if r.side in ("west", "east"):
            mid = (y + v) / 2
            gable = Polygon(
                [(y, s.wall_height), (v, s.wall_height), (mid, b.roof_z(mid))]
            )
            yield Piece(
                "gable-" + r.wall.id, r.wall.id, "gable", 1, r.front, r.back, gable
            )
    for side, poly in b.slopes(s.rafter_depth + s.roof_deck):
        yield Piece(
            "roof-" + side, "roof", "roof-zone", 1, x - s.overhang, u + s.overhang, poly
        )


def parse_building(data, paper=None, scale=None):
    from .framing import framing, verify_layout

    check(
        data.get("kind") == "building" and "building" in data,
        "Expected a current building design. For legacy briefs create a new building and transfer measurements.",
    )
    raw = data["building"]
    dims = "wall_height overhang floor_deck roof_deck face header_depth joist_depth rafter_depth stud_spacing joist_spacing rafter_spacing"
    fields(raw, dims + " pitch section_x section_y waste_percent", label="building")
    plan = parse(
        {k: v for k, v in data.items() if k != "building"} | {"kind": "plan"},
        paper=paper,
        scale=scale,
    )
    factor = 25.4 if plan.units == "in" else 1
    values = {
        k: number(v, k not in ("waste_percent", "overhang")) for k, v in raw.items()
    }
    for key in dims.split():
        values[key] = round(values[key] * factor, 6)
        check(
            values[key] >= (0 if key == "overhang" else 1),
            f"Check {key} in project units",
        )
    s = Spec(**values)
    check(
        0 <= s.waste_percent <= 100 and 0 < s.section_x < 1 and 0 < s.section_y < 1,
        "Invalid waste or section location",
    )
    check(0.1 <= s.pitch <= 24, "Gable pitch must be from 0.1 to 24 per 12")
    b = Building(plan, s, wall_runs(plan), [], [])
    check(
        2 * s.face <= min(s.stud_spacing, s.joist_spacing, s.rafter_spacing),
        "Spacing is too small for the member face",
    )
    check(
        min(b.span, b.width, s.wall_height) > 4 * s.face
        and s.overhang * b.slope < s.wall_height,
        "Invalid floor, wall height or eave",
    )
    check(all(r.length >= 2 * s.face for r in b.runs), "Wall too short for end studs")
    b.frame.extend(framing(b))
    b.shell.extend(envelope(b))
    verify_layout(b)
    return b
