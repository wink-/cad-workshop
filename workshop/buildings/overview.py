"""An axonometric key and takeoff summary beside the scaled plan on larger sheets."""

from math import sin, cos
from ..plans.model import PAPERS
from ..plans.sheet import (
    Pen,
    plan_view,
    schedule,
    title_block,
    INK,
    MID,
    TEAL,
    WHITE,
    RULE,
    PALE,
)


def key(pen, b, center, width, height):
    """Project the south and east elevations and the two roof slopes."""
    x, y, u, v = b.plan.bounds
    s = b.spec
    a, c = 0.59, 0.36

    def project(p):
        i, j, k = p
        return (
            i * cos(a) + j * sin(a),
            k * cos(c) + (j * cos(a) - i * sin(a)) * sin(c),
        )

    def corners(p):
        for corner in list(p.profile.exterior.coords)[:-1]:
            for side in (p.front, p.back):
                yield p.xyz(*corner, side)

    xs, ys = zip(*(project(q) for p in b.shell for q in corners(p)))
    factor = min(width / (max(xs) - min(xs)), height / (max(ys) - min(ys)))

    def pt(p):
        i, j = project(p)
        return center[0] + (i - (max(xs) + min(xs)) / 2) * factor, center[1] + (
            j - (max(ys) + min(ys)) / 2
        ) * factor

    def face(points, fill):
        pts = list(map(pt, points))
        pen.polygon(pts, fill)
        for i, p in enumerate(pts):
            pen.line(pts[i - 1], p, INK, 0.19)

    def panel(fn, left, r, z, t, color):
        face([fn(left, z), fn(r, z), fn(r, t), fn(left, t)], color)

    def south(i, z):
        return i, y, z

    def east(i, z):
        return u, i, z

    h = s.wall_height
    for side, fn, low, high, color in (
        ("south", south, x, u, "#F4ECDC"),
        ("east", east, y, v, "#DFD1BC"),
    ):
        panel(fn, low, high, b.floor_z, 0, MID)
        panel(fn, low, high, 0, h, color)
        wall = next(r for r in b.runs if r.side == side)
        for lft, rgt, o in wall.openings:
            panel(
                fn, lft, rgt, o.sill, o.sill + o.height, TEAL if o.hinge else "#9DD1D6"
            )
            if not o.hinge:
                m = (lft + rgt) / 2
                middle = o.sill + o.height / 2
                pen.line(pt(fn(lft, middle)), pt(fn(rgt, middle)), INK)
                pen.line(pt(fn(m, o.sill)), pt(fn(m, o.sill + o.height)), INK)
        if side == "east":
            face(
                [east(y, h), east(v, h), east((y + v) / 2, b.roof_z((y + v) / 2))],
                color,
            )
    e = s.overhang
    for p in reversed(b.shell):
        if p.role != "roof-zone":
            continue
        lo, hi, top, last = list(p.profile.exterior.coords)[:-1]
        face(
            [
                (i, *q)
                for i, q in [(x - e, last), (u + e, last), (u + e, top), (x - e, top)]
            ],
            "#6F8992" if p.id == "roof-north" else "#315461",
        )
        face([(u + e, *q) for q in (lo, hi, top, last)], INK)
        if p.id == "roof-south":
            face([(x - e, *lo), (u + e, *lo), (u + e, *last), (x - e, *last)], INK)


def draw(pen, b, notes):
    """Leave the standalone plan unchanged and use it directly when space is tight."""
    p = b.plan
    w, h = PAPERS[p.paper]
    dx = (w - 78) / 2
    x, y, u, v = notes.bounds
    if dx < 155 or (u - x) / p.scale > dx - 20 or (v - y) / p.scale > h - 123:
        return None
    pen.rect(8, 8, w - 16, h - 16, WHITE, INK, 0.32)
    pen.line((8, 29), (w - 8, 29), INK, 0.32)
    mid = (h - 29 + 92) / 2

    def plot(q):
        return 8 + dx / 2 + (q[0] - (x + u) / 2) / p.scale, mid + (
            q[1] - (y + v) / 2
        ) / p.scale

    pen.text(16, h - 21, "01    /    Floor plan", 10, TEAL, True)
    pen.text(16 + dx, h - 21, "02    /    Southeast view", 10, TEAL, True)
    pen.text(w - 78, h - 21, "ILLUSTRATION   /   NTS", 7, MID, True, "end")
    plan_view(pen, p, notes, plot)
    key(pen, b, (8 + 1.5 * dx, mid), dx - 21, h - 128)
    pen.rect(8.2, 29.2, w - 78.4, 54.8, PALE)
    s = b.spec
    blocks = [
        (
            "Geometry",
            [
                ("Footprint", p.area(b.width * b.span)),
                ("Plate height", p.length(s.wall_height)),
                ("Gable pitch", f"{s.pitch:g} / 12"),
                ("Ridge above floor", p.length(b.peak)),
            ],
        ),
        (
            "Quantities",
            [
                ("Framing", f"{len(b.frame)} pieces"),
                ("Openings", str(len(p.openings))),
                ("Sloped roof", p.area(b.roof_area)),
                ("Waste allowance", f"{s.waste_percent:g}%"),
            ],
        ),
        (
            "First sheet in each series",
            [
                ("A-101", "Floor plan"),
                ("A-201", "Exterior elevations"),
                ("A-301", "Sections & layouts"),
                ("F-101", "Wall framing"),
            ],
        ),
    ]
    for i, (title, rows) in enumerate(blocks):
        left = 16 + 2 * dx / 3 * i
        right = left + 2 * dx / 3 - 16
        pen.text(left, 75, title, 10, INK, True)
        pen.line((left, 72), (right, 72), RULE)
        for j, (name, value) in enumerate(rows):
            pen.text(left, 65 - 7 * j, name, 8, MID)
            pen.text(right, 65 - 7 * j, value, 8, INK, True, "end", max_width=43)
    pen.text(
        16,
        34,
        "DESIGN CONCEPT     /     Verify stock, openings, structural sizing and site conditions before construction.",
        7,
        TEAL,
        True,
    )
    schedule(pen, p)
    title_block(pen, p, "A-101", "FLOOR PLAN")
    return plot


def page(b, notes):
    w, h = PAPERS[b.plan.paper]
    pen = Pen(w, h)
    plot = draw(pen, b, notes)
    if plot is None:
        return None, None
    return pen.drawing, plot
