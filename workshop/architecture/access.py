"""Connect storeys with straight stairs, and exterior edges with guarded platforms."""

import itertools
import json
import math
from dataclasses import dataclass

from shapely import Polygon

from ..parts.catalog import require
from .types import Element, Level, fields, ident, number, prism

HEADERS = {
    "stairs.csv": "id level to direction x_mm y_mm width_mm treads risers going_mm rise_mm run_mm climb_mm landing_mm hole_xy_mm clear_width_mm",
    "platforms.csv": "id level kind edge offset_mm span_mm depth_mm z_mm slab_mm gate_mm covered footprint_xy_mm roof_area_m2 roof_high_mm roof_low_mm beam_headroom_mm",
    "railings.csv": "id level assembly kind height_mm length_mm posts panels start_xyz_mm end_xyz_mm",
}
DIRECTIONS = {"north": (0, 1), "east": (1, 0), "south": (0, -1), "west": (-1, 0)}
POST = 50
CAP = 50
GAP = 40  # installation space between flight and edge of rough opening
TREAD = 38


def encoded(points):
    return json.dumps(points, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class Frame:
    """Local v follows the flight or wall. Positive u is to its right."""

    origin: tuple
    along: tuple

    def xy(self, u, v):
        x, y = self.origin
        a, b = self.along
        return x + b * u + a * v, y - a * u + b * v

    def rect(self, u, v, w, d):
        return [
            self.xy(u, v),
            self.xy(u + w, v),
            self.xy(u + w, v + d),
            self.xy(u, v + d),
        ]

    def side(self, u, profile, thickness):
        # A side profile in the local VZ plane, extruded in U.
        a, b = self.along
        return tuple((*self.xy(u, v), z) for v, z in profile), (
            b * thickness,
            -a * thickness,
            0,
        )


def rows(model, key):
    entries = model.data.get(key, [])
    require(isinstance(entries, list), f"{key} must be an array of tables")
    for row in entries:
        require(
            isinstance(row, dict) and ident(row.get("level")) in model.levels,
            f"Unknown level in {key}",
        )
        ident(row.get("id"))
        yield row, model.levels[row["level"]]


def railing(
    model, name, assembly, level, material, start, end, z, height, *, flight=None
):
    """A cap, posts with matching angled heads, and inset guard panels."""
    length = math.dist(start, end)
    require(length >= 2 * POST + 10, f"Guard segment too short at {name}")
    frame = Frame(start, tuple((b - a) / length for a, b in zip(start, end)))
    if flight:
        rise = flight.rise
        slope = rise / flight.going
        stations = [
            i * flight.going
            for i in range(0, flight.treads, max(1, int(1100 // flight.going)))
        ]
        stations.append(length - POST)
    else:
        rise = slope = 0
        bays = math.ceil((length - POST) / 1100)
        require(
            2 * bays + 2 + len(model.elements) <= 5000,
            f"Too many elements for guard {name}",
        )
        stations = [(length - POST) * i / bays for i in range(bays + 1)]

    def top(v):
        return z + rise + height + slope * v

    def member(suffix, role, profile, width=POST):
        parts = frame.side((POST - width) / 2, profile, width)
        model.add(
            Element(
                f"{name}-{suffix}",
                role,
                level,
                material if role != "guard" else "guard-panel",
                *parts,
                {"assembly": assembly, "rail": name},
            )
        )

    member(
        "cap",
        "handrail",
        [
            (0, top(0) - CAP),
            (length, top(length) - CAP),
            (length, top(length)),
            (0, top(0)),
        ],
    )
    for i, x in enumerate(stations, 1):
        y = x + POST
        base = z
        if flight:
            base += rise * min(flight.treads, math.floor((x + 1e-6) / flight.going) + 1)
        member(
            f"post-{i:02}",
            "railing-post",
            [(x, base), (y, base), (y, top(y) - CAP), (x, top(x) - CAP)],
        )
    for i, (a, b) in enumerate(itertools.pairwise(stations), 1):
        a += POST
        profile = []
        cuts = [a]
        if flight:
            cuts.extend(
                k * flight.going
                for k in range(1, flight.treads)
                if a + 1e-6 < k * flight.going < b - 1e-6
            )
        cuts.append(b)
        # Stepped lower edges keep the panels clear of every tread.
        for left, right in itertools.pairwise(cuts):
            base = z + 70
            if flight:
                base += rise * (1 + math.floor((left + right) / (2 * flight.going)))
            profile.extend([(left, base), (right, base)])
        profile.extend([(b, top(b) - CAP), (a, top(a) - CAP)])
        member(f"panel-{i:02}", "guard", profile, 12)
    model.tables["railings.csv"].append(
        {
            "id": name,
            "level": level,
            "assembly": assembly,
            "kind": "flight" if flight else "guard",
            "height_mm": height,
            "length_mm": math.hypot(length, slope * length),
            "posts": len(stations),
            "panels": len(stations) - 1,
            "start_xyz_mm": encoded((*frame.xy(POST / 2, 0), top(0))),
            "end_xyz_mm": encoded((*frame.xy(POST / 2, length), top(length))),
        }
    )


@dataclass(frozen=True)
class Flight:
    id: str
    lower: Level
    upper: Level
    frame: Frame
    direction: str
    width: float
    treads: int
    going: float
    landing: float
    guard: float
    handrail: float
    material: str

    @property
    def rise(self):
        return (self.upper.z - self.lower.z) / (self.treads + 1)

    @property
    def run(self):
        return self.treads * self.going

    @property
    def opening(self):
        return Polygon(
            self.frame.rect(-GAP, -GAP, self.width + 2 * GAP, self.run + GAP)
        )


def flights(model):
    occupied = []
    for row, lower in rows(model, "stairs"):
        fields(
            row,
            "id level to start direction width treads going",
            "landing guard_height handrail_height material",
        )
        upper = model.levels.get(ident(row["to"]))
        require(
            upper
            and upper.z > lower.z
            and not any(lower.z < l.z < upper.z for l in model.levels.values()),
            f"{row['id']} must rise to the next level",
        )
        direction = row["direction"]
        require(
            isinstance(direction, str) and direction in DIRECTIONS,
            "Choose a cardinal stair direction",
        )
        start = row["start"]
        require(
            isinstance(start, list) and len(start) == 2,
            "Specify the first tread's left front [x,y]",
        )
        f = Frame(tuple(number(v, "start") for v in start), DIRECTIONS[direction])
        steps = row["treads"]
        require(
            type(steps) is int and 2 <= steps <= 100,
            "Specify 2 to 100 whole stair treads",
        )
        flight = Flight(
            row["id"],
            lower,
            upper,
            f,
            direction,
            number(row["width"], "width", 300),
            steps,
            number(row["going"], "going", 150, 700),
            number(row.get("landing", 1200), "landing", 300),
            number(row.get("guard_height", 1050), "guard_height", 300),
            number(row.get("handrail_height", 920), "handrail_height", 300),
            ident(row.get("material", "timber")),
        )
        require(
            flight.rise > TREAD + 1,
            f"Rise too small for {TREAD} mm treads on {flight.id}",
        )
        pad = GAP + POST
        run = flight.run
        for level, area in (
            (
                lower,
                Polygon(f.rect(0, -flight.landing, flight.width, run + flight.landing)),
            ),
            (
                upper,
                Polygon(
                    f.rect(
                        -pad, -pad, flight.width + 2 * pad, run + pad + flight.landing
                    )
                ),
            ),
        ):
            require(
                level.interior.covers(area),
                f"Stair {flight.id} or landing crosses the wall on {level.id}",
            )
            require(
                not any(
                    l == level.id and area.intersection(p).area > 1e-6
                    for l, p in occupied
                ),
                f"Overlapping stair access on {level.id}",
            )
            for element in model.elements:
                if element.level == level.id and element.role == "partition":
                    require(
                        area.intersection(element.footprint).area < 1e-6,
                        f"Partition {element.id} obstructs stair {flight.id} or its landing",
                    )
            occupied.append((level.id, area))
        yield flight


def slab_holes(model, level):
    """Return upper slab cuts before any stair elements are added."""
    key = level.id if isinstance(level, Level) else level
    require(key in model.levels, "Unknown slab level")
    return [f.opening for f in flights(model) if f.upper.id == key]


def stair(model, flight):
    name = flight.id
    frame = flight.frame
    w, g, n, r, run = flight.width, flight.going, flight.treads, flight.rise, flight.run
    level, z = flight.lower.id, flight.lower.z
    props = {"assembly": name, "direction": flight.direction}
    material = flight.material
    stringer = 50
    profile = [(0, z)]
    for i in range(n):
        base = z + i * r
        bottom = base + r - TREAD
        profile.extend([(i * g, bottom), ((i + 1) * g, bottom)])
        model.add(
            prism(
                f"{name}-tread-{i + 1:02}",
                "stair-tread",
                level,
                material,
                frame.rect(0, i * g, w, g),
                bottom,
                TREAD,
                dict(props, index=i + 1),
            )
        )
        model.add(
            prism(
                f"{name}-riser-{i + 1:02}",
                "stair-riser",
                level,
                material,
                frame.rect(stringer, i * g, w - 2 * stringer, 18),
                base,
                r - TREAD,
                props,
            )
        )
    # The upper slab edge forms the final rise. Close only the part beneath
    # that edge when the slab zone is thinner than one rise.
    if r - flight.upper.slab > 1e-6:
        model.add(
            prism(
                f"{name}-riser-{n + 1:02}",
                "stair-riser",
                level,
                material,
                frame.rect(0, run, w, 18),
                flight.upper.z - r,
                r - flight.upper.slab,
                props,
            )
        )

    # Two sawtooth members share the underside of each tread. Clip the heel
    # at the finished floor instead of letting the sloping soffit pierce it.
    heel = (220 + TREAD) * g / r
    if heel < run - 1e-6:
        profile.extend([(run, z + n * r - TREAD - 220), (heel, z)])
    else:
        profile.append((run, z))

    def rail(label, lvl, a, b, height, sloped=False):
        railing(
            model,
            name + "-" + label,
            name,
            lvl.id,
            material,
            frame.xy(*a),
            frame.xy(*b),
            lvl.z,
            height,
            flight=flight if sloped else None,
        )

    for side, x in (("left", 0), ("right", w - stringer)):
        model.add(
            Element(
                f"{name}-stringer-{side}",
                "stair-stringer",
                level,
                material,
                *frame.side(x, profile, stringer),
                props,
            )
        )
        rail(side, flight.lower, (x, 0), (x, run), flight.handrail, True)
    outside = GAP + POST
    for side, x in (("left", -outside), ("right", w + GAP)):
        rail("upper-" + side, flight.upper, (x, -GAP), (x, run), flight.guard)
    rail("upper-end", flight.upper, (-outside, -GAP), (w + outside, -GAP), flight.guard)
    x, y = frame.xy(w / 2, 0)
    model.tables["stairs.csv"].append(
        {
            "id": name,
            "level": level,
            "to": flight.upper.id,
            "direction": flight.direction,
            "x_mm": x,
            "y_mm": y,
            "width_mm": w,
            "treads": n,
            "risers": n + 1,
            "going_mm": g,
            "rise_mm": r,
            "run_mm": run,
            "climb_mm": flight.upper.z - z,
            "landing_mm": flight.landing,
            "hole_xy_mm": encoded(list(flight.opening.exterior.coords)[:-1]),
            "clear_width_mm": w - 2 * POST,
        }
    )
    if flight.landing < w or r > 200 or g < 250:
        model.warnings.append(
            f"Review the steepness, tread depth and landing size of {name} before proceeding."
        )


def platform(model, row, level, covered, occupied):
    optional = "gate slab drop guard_height material"
    if covered:
        optional += " roof_height pitch roof_depth roof_material"
    fields(row, "id level edge offset span depth", optional)
    name = row["id"]
    edge = row["edge"]
    require(
        type(edge) is int and 1 <= edge <= len(level.outline),
        f"Unknown perimeter edge for {name}",
    )
    a, b = level.outline[edge - 1], level.outline[edge % len(level.outline)]
    length = math.dist(a, b)
    tangent = tuple((b[i] - a[i]) / length for i in range(2))
    offset = number(row["offset"], "offset", 0)
    span = number(row["span"], "span", 500)
    require(offset + span <= length + 1e-6, f"{name} extends beyond its host wall")
    frame = Frame(Frame(a, tangent).xy(0, offset), tangent)
    depth = number(row["depth"], "depth", 500)
    slab = number(row.get("slab", level.slab), "slab", 10)
    z = level.z - number(row.get("drop", 0), "drop", 0)
    material = ident(row.get("material", "timber"))
    guard = number(row.get("guard_height", 1050), "guard_height", 300)
    gate = number(row.get("gate", 0), "gate", 0)
    corner = 100 if covered else POST
    require(
        (span - gate) / 2 >= corner + 2 * POST + 10,
        f"Gate leaves no room for guards at {name}",
    )
    ring = frame.rect(0, 0, depth, span)
    site = Polygon(ring)
    require(
        site.intersection(level.polygon).area < 1e-6, f"{name} intersects the building"
    )
    require(
        not any(
            l == level.id and site.intersection(p).area > 1e-6 for l, p in occupied
        ),
        f"Overlapping deck or porch at {name}",
    )
    occupied.append((level.id, site))
    kind = "porch" if covered else "deck"
    props = {"assembly": name, "wall": f"{level.id}-w{edge}"}
    model.add(prism(name, kind, level.id, material, ring, z - slab, slab, props))
    if covered:
        high = z + number(row.get("roof_height", 2750), "roof_height", 1000)
        pitch = number(row.get("pitch", 2), "pitch", 0.01, 24) / 12
        roof = number(row.get("roof_depth", 100), "roof_depth", 10)
        low = high - depth * pitch - roof
        head = low - 150
        require(head > z + guard, f"Porch roof or beam collides with guards at {name}")
        if head - z < 2000:
            model.warnings.append(
                f"Verify the {head - z:.0f} mm headroom beneath the low beam on {name}."
            )
        for i, v in enumerate((0, span - corner), 1):
            model.add(
                prism(
                    f"{name}-post-{i}",
                    "porch-post",
                    level.id,
                    material,
                    frame.rect(depth - corner, v, corner, corner),
                    z,
                    head - z,
                    props,
                )
            )
        # Seat the falling roof on a bevelled beam along the outer post line.
        beam = tuple(
            (*frame.xy(u, 0), h)
            for u, h in (
                (depth - corner, head),
                (depth, head),
                (depth, low),
                (depth - corner, low + pitch * corner),
            )
        )
        model.add(
            Element(
                name + "-beam",
                "porch-beam",
                level.id,
                material,
                beam,
                (tangent[0] * span, tangent[1] * span, 0),
                props,
            )
        )
        top = tuple(
            (*xy, h) for xy, h in zip(ring, (high - roof, low, low, high - roof))
        )
        model.add(
            Element(
                name + "-roof",
                "porch-roof",
                level.id,
                ident(row.get("roof_material", "roofing")),
                top,
                (0, 0, roof),
                dict(props, pitch=pitch * 12),
            )
        )

    def rail(suffix, u, v, a, b):
        railing(
            model,
            name + "-" + suffix,
            name,
            level.id,
            material,
            frame.xy(u, v),
            frame.xy(a, b),
            z,
            guard,
        )

    reach = depth - corner if covered else depth
    rail("start", 0, POST, reach, POST)
    rail("end", 0, span, reach, span)
    if gate:
        runs = [(corner, (span - gate) / 2), ((span + gate) / 2, span - corner)]
        model.warnings.append(
            f"{name} has a {gate:g} mm guard gap. Verify grade, external landing, gate and fall protection."
        )
    else:
        runs = [(corner, span - corner)]
    for i, (v, b) in enumerate(runs, 1):
        rail(f"outer-{i}", depth - POST, v, depth - POST, b)
    model.tables["platforms.csv"].append(
        {
            "id": name,
            "level": level.id,
            "kind": kind,
            "edge": edge,
            "offset_mm": offset,
            "span_mm": span,
            "depth_mm": depth,
            "z_mm": z,
            "slab_mm": slab,
            "gate_mm": gate,
            "covered": covered,
            "footprint_xy_mm": encoded(ring),
            "roof_area_m2": span * depth * math.hypot(1, pitch) / 1e6
            if covered
            else 0.0,
            "roof_high_mm": high if covered else None,
            "roof_low_mm": low + roof if covered else None,
            "beam_headroom_mm": head - z if covered else None,
        }
    )


def standalone(model, row, level, openings):
    fields(row, "id level start end", "height material")
    points = []
    for key in ("start", "end"):
        pair = row[key]
        require(
            isinstance(pair, list) and len(pair) == 2,
            f"Specify [x,y] for railing {key}",
        )
        points.append(tuple(number(n, key) for n in pair))
    start, end = points
    length = math.dist(start, end)
    require(length >= 2 * POST + 10, f"Railing {row['id']} is too short")
    frame = Frame(
        start, tuple((b - a) / length for a, b in zip(start, end, strict=True))
    )
    area = Polygon(frame.rect(-POST / 2, 0, POST, length))
    require(
        level.interior.covers(area)
        and not any(area.intersection(p).area > 1e-6 for p in openings),
        f"Railing {row['id']} must stand on the interior slab",
    )
    for element in model.elements:
        if element.level == level.id and element.role in (
            "partition",
            "door",
            "stair-tread",
            "handrail",
        ):
            require(
                area.intersection(element.footprint).area < 1e-6,
                f"Railing {row['id']} crosses {element.id}",
            )
    railing(
        model,
        row["id"],
        row["id"],
        level.id,
        ident(row.get("material", "timber")),
        frame.xy(-POST / 2, 0),
        frame.xy(-POST / 2, length),
        level.z,
        number(row.get("height", 1050), "height", 300),
    )


def populate(model):
    for table in HEADERS:
        model.tables[table] = []
    ids = set()
    for key in ("stairs", "decks", "porches", "railings"):
        for row, _ in rows(model, key):
            require(row["id"] not in ids, f"Duplicate access ID {row['id']}")
            ids.add(row["id"])
    holes = {key: [] for key in model.levels}
    for flight in flights(model):
        holes[flight.upper.id].append(flight.opening)
        stair(model, flight)
    occupied = []
    for key in ("decks", "porches"):
        for row, level in rows(model, key):
            platform(model, row, level, key == "porches", occupied)
    for row, level in rows(model, "railings"):
        standalone(model, row, level, holes[level.id])
    if model.tables["stairs.csv"]:
        model.warnings.append(
            "Confirm stair clear widths, headroom, landings, handrail continuity, supports, guards and local rules."
        )
    if model.tables["platforms.csv"]:
        model.warnings.append(
            "Confirm platform supports to grade, attachments, drainage, roof clearances, guards, openings and local rules."
        )
    if model.data.get("railings"):
        model.warnings.append(
            "Verify guard heights, infill, attachments and clear walking routes against site requirements."
        )
