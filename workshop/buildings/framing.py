"""Concept layout. All member sizes are modeled dimensions, never nominal labels."""

import math
from dataclasses import replace
from shapely import Polygon, box
from ..plans.model import EPS, check
from .model import Piece


def grid(a, b, spacing, face):
    """First and last members flush. Keep the grid unless the last two would overlap."""
    count = math.ceil((b - a) / spacing)
    check(count < 1000, "Excessive grid size. Check units and spacing")
    yield a
    for i in range(1, count):
        p = a + i * spacing
        if p < b - face - EPS:
            # Keep end members from overlapping, even with a narrow last bay.
            yield min(p, b - 2 * face)
    yield b - face


def wall_members(r, s):
    f = s.face
    top = s.wall_height - 2 * f

    def member(role, a, b, z, h, opening="", horizontal=False):
        length = b - a if horizontal else h - z
        check(length > EPS, f"Invalid {role} length along {r.wall.id} at {opening}")
        return Piece(
            "",
            r.wall.id,
            role,
            r.axis,
            r.front,
            r.back,
            box(a, z, b, h),
            length,
            r.wall.thickness,
            opening=opening,
        )

    for z in (top, top + f):
        yield member("top-plate", r.start, r.end, z, z + f, horizontal=True)
    base = r.start
    reserved = r.start + f
    for a, c, o in r.openings:
        z = o.sill + o.height
        check(
            a - 2 * f >= reserved - EPS and c + 2 * f <= r.end - f + EPS,
            f"{o.id} has insufficient space for king, jack or end studs",
        )
        reserved = c + 2 * f
        check(
            z + s.header_depth <= top + EPS and z > f,
            f"{o.id} head and header must fit below the top plates",
        )
        for p in (a - 2 * f, c + f):
            yield member("king", p, p + f, f, top, o.id)
        for p in (a - f, c):
            yield member("jack", p, p + f, f, z, o.id)
        yield member("header", a - f, c + f, z, z + s.header_depth, o.id, True)
        if o.hinge:
            yield member("base-plate", base, a, 0, f, horizontal=True)
            base = c
        else:
            check(
                o.sill >= 2 * f - EPS,
                f"{o.id} needs room for a sill above the base plate",
            )
            yield member("rough-sill", a, c, o.sill - f, o.sill, o.id, True)
    yield member("base-plate", base, r.end, 0, f, horizontal=True)

    for p in grid(r.start, r.end, s.stud_spacing, f):
        for a, c, o in r.openings:
            if p + f <= a - 2 * f + EPS or p >= c + 2 * f - EPS:
                continue
            above = o.sill + o.height + s.header_depth
            if a - f - EPS <= p and p + f <= c + f + EPS and top - above > EPS:
                yield member("upper-cripple", p, p + f, above, top, o.id)
            if a - EPS <= p and p + f <= c + EPS and o.sill - 2 * f > EPS:
                yield member("lower-cripple", p, p + f, f, o.sill - f, o.id)
            break
        else:
            yield member("stud", p, p + f, f, top)


def lookouts(b, side):
    """Blocks perpendicular to the end rafters, with edges parallel to the roof."""
    s = b.spec
    x, y, u, v = b.plan.bounds
    e, f, d = s.overhang, s.face, s.rafter_depth
    if e <= f + EPS:
        return
    # Allow for the horizontal projection of the entire rotated section.
    run = b.span / 2 + e
    available = run * b.factor - d * b.slope - f
    check(available >= 0, "Rafter section too deep for this gable")
    count = max(1, math.ceil(available / s.rafter_spacing))
    check(count < 1000, "Excessive roof spacing count. Check units.")
    sign = 1 if side == "south" else -1
    for i in range(count):
        start = (d * b.slope + (i + 0.5) * available / count) / b.factor
        a = (y - e if sign > 0 else v + e) + sign * start
        z = b.roof_z(a)

        def point(t, h):
            return (
                a + sign * (t - h * b.slope) / b.factor,
                z + (h + t * b.slope) / b.factor,
            )

        poly = Polygon([point(0, 0), point(f, 0), point(f, d), point(0, d)])
        for lo, hi in ((x - e + f, x), (u, u + e - f)):
            yield Piece("", "roof-" + side, "lookout", 1, lo, hi, poly, hi - lo, d)


def members(b):
    s = b.spec
    x, y, u, v = b.plan.bounds
    f = s.face
    for edge in (y, v - f):
        yield Piece(
            "",
            "floor",
            "rim",
            0,
            edge,
            edge + f,
            box(x, b.floor_z, u, -s.floor_deck),
            b.width,
            s.joist_depth,
        )
    for p in grid(x, u, s.joist_spacing, f):
        yield Piece(
            "",
            "floor",
            "joist",
            1,
            p,
            p + f,
            box(y + f, b.floor_z, v - f, -s.floor_deck),
            b.span - 2 * f,
            s.joist_depth,
        )
    for r in b.runs:
        yield from wall_members(r, s)
        if r.side in ("west", "east"):
            # Two studs meet at the peak. Each bevel has one slope, including at the ridge.
            mid = (y + v) / 2
            for i in range(math.ceil(b.span / 2 / s.stud_spacing)):
                for a, c in (
                    (mid - i * s.stud_spacing - f, mid - i * s.stud_spacing),
                    (mid + i * s.stud_spacing, mid + i * s.stud_spacing + f),
                ):
                    if a <= y + EPS or c >= v - EPS:
                        continue
                    za, zc = b.roof_z(a), b.roof_z(c)
                    poly = Polygon(
                        [(a, s.wall_height), (c, s.wall_height), (c, zc), (a, za)]
                    )
                    yield Piece(
                        "",
                        r.wall.id,
                        "gable-stud",
                        1,
                        r.front,
                        r.back,
                        poly,
                        max(za, zc) - s.wall_height,
                        r.wall.thickness,
                        0,
                        b.angle,
                        min(za, zc) - s.wall_height,
                    )
    stations = list(grid(x, u, s.rafter_spacing, f))
    if s.overhang >= f:
        stations.extend([x - s.overhang, u + s.overhang - f])
    for side, poly in b.slopes(s.rafter_depth):
        yield from lookouts(b, side)
        for p in sorted(stations):
            yield Piece(
                "",
                "roof-" + side,
                "rafter",
                1,
                p,
                p + f,
                poly,
                (b.span / 2 + s.overhang) * b.factor,
                s.rafter_depth,
                b.angle,
                b.angle,
            )


def stock_face(part, spec):
    return spec.header_depth if part.role == "header" else spec.face


def framing(b):
    for i, part in enumerate(members(b), 1):
        check(i <= 2500, "Concept exceeds 2500 members. Check units and spacing")
        check(
            math.isclose(
                part.volume,
                (part.length + (part.short or part.length))
                / 2
                * stock_face(part, b.spec)
                * part.depth,
                rel_tol=1e-6,
            ),
            f"Check {part.role} volume in {part.group}",
        )
        yield replace(part, id=f"M{i:04d}-{part.role}")


def verify_layout(b):
    """Reconcile each wall's framing with the actual voids in its envelope."""
    from shapely import union_all

    for run in b.runs:
        for is_gable in (False, True):
            members = [
                p.profile
                for p in b.frame
                if p.group == run.wall.id
                and p.role not in ("rafter", "lookout", "joist", "rim")
                and (p.role == "gable-stud") == is_gable
            ]
            if not members:
                continue
            part = next(
                p
                for p in b.shell
                if p.group == run.wall.id
                and p.role == ("gable" if is_gable else "wall")
            )
            union = union_all(members)
            check(
                union.difference(part.profile).area < 0.01,
                f"Timber crosses an opening or edge on {run.wall.id}",
            )
            check(
                abs(sum(poly.area for poly in members) - union.area) < 0.01,
                f"Framing overlaps on {run.wall.id}",
            )
    for p in b.frame:
        if p.role in ("rafter", "lookout"):
            roof = next(q for q in b.shell if q.id == p.group)
            check(
                p.front >= roof.front - EPS
                and p.back <= roof.back + EPS
                and p.profile.difference(roof.profile).area < 0.01,
                "Roof framing exceeds its slope",
            )
