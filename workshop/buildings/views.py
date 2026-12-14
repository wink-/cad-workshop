"""True orthographic projections and cross-sections from the same solid profiles as STEP."""

import math
from dataclasses import dataclass, field
from shapely import LineString, Polygon, box
from shapely.affinity import scale
from ..plans.model import check


@dataclass
class View:
    title: str
    low: float
    high: float
    shapes: list = field(default_factory=list)
    labels: list = field(default_factory=list)

    def add(self, role, poly):
        self.shapes.append((role, poly))

    @property
    def bounds(self):
        boxes = [p.bounds for _, p in self.shapes]
        return (
            min(a for a, _, _, _ in boxes),
            min(b for _, b, _, _ in boxes),
            max(c for _, _, c, _ in boxes),
            max(d for _, _, _, d in boxes),
        )


def elevation(b, r, frame=False):
    x, y, u, v = b.plan.bounds
    s = b.spec
    lo, hi = (y, v) if r.axis else (x, u)
    if not r.side or frame:
        lo, hi = r.start, r.end
    reverse = r.side in ("north", "west")
    name = "Partition   /   " + r.wall.id
    if r.side:
        name = r.side.title() + (" wall" if frame else " elevation")
        if r.wall.id.lower() != r.side:
            name += "   /   " + r.wall.id
    view = View(name, lo, hi)
    if frame:
        for p in b.frame:
            if p.group == r.wall.id and p.role not in (
                "rafter",
                "lookout",
                "joist",
                "rim",
            ):
                view.add(p.role, p.profile)
    else:
        view.add("base", box(lo, b.floor_z, hi, 0))
        view.add("facade", box(lo, 0, hi, s.wall_height))
        for p in b.shell:
            if p.group == r.wall.id and p.role == "gable":
                view.add("facade", p.profile)
        for a, c, o in r.openings:
            view.add(o.kind, box(a, o.sill, c, o.sill + o.height))
        roof = [p for p in b.shell if p.role == "roof-zone"]
        if r.axis:
            for p in roof:
                view.add("roof", p.profile)
        else:
            low = b.roof_z(y - s.overhang)
            eave = low + (s.rafter_depth + s.roof_deck) * b.factor
            view.add("slope", box(x - s.overhang, eave, u + s.overhang, b.peak))
            view.add("roof", box(x - s.overhang, low, u + s.overhang, eave))
    for a, c, o in r.openings:
        t = (a + c) / 2
        view.labels.append(
            (
                o.id,
                lo + hi - t if reverse else t,
                o.sill + o.height / 2,
                o.width,
                o.height,
            )
        )
    if reverse:
        view.shapes = [
            (role, scale(poly, xfact=-1, origin=((lo + hi) / 2, 0)))
            for role, poly in view.shapes
        ]
    return view


def section(b, axis):
    """Clip every envelope prism to the specified vertical plane."""
    s = b.spec
    x, y, u, v = b.plan.bounds
    if axis:
        at = x + b.width * s.section_x
        view = View("A-A   /   Looking west", y, v)
    else:
        at = y + b.span * s.section_y
        view = View("B-B   /   Looking north", x, u)
    cutter = LineString([(at, b.floor_z - 1), (at, b.peak + 1)])
    for p in b.shell:
        if p.axis == axis:
            if p.front <= at <= p.back:
                view.add(p.role, p.profile)
        else:
            cut = p.profile.intersection(cutter)
            for segment in getattr(cut, "geoms", [cut]):
                if segment.length > 0:
                    _, z, _, top = segment.bounds
                    view.add(p.role, box(p.front, z, p.back, top))
    return view


def layout(b, roof):
    """Plan projections of each floor joist or pair of plumb-ended rafters."""
    x, y, u, v = b.plan.bounds
    view = View("Rafter plan" if roof else "Floor frame", x, u)
    for part in b.frame:
        if part.role in (("rafter", "lookout") if roof else ("joist", "rim")):
            (a, c, _), (d, e, _) = part.bounds
            view.add(part.role, box(a, c, d, e))
    return view


def groups(b):
    outer = [
        next(r for r in b.runs if r.side == side)
        for side in ("south", "east", "north", "west")
    ]
    inner = [r for r in b.runs if not r.side]
    yield "A", 201, "ELEVATIONS", [elevation(b, r) for r in outer]
    yield (
        "A",
        301,
        "SECTIONS & LAYOUTS",
        [section(b, 1), section(b, 0), layout(b, False), layout(b, True)],
    )
    yield "F", 101, "WALL FRAMING", [elevation(b, r, True) for r in outer + inner]


def dxf(path, views, plan, verify=False):
    """Keep every model-space profile at 1:1 in mm in a separate review file."""
    import ezdxf
    from ezdxf import units, zoom
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.readfile(path) if verify else ezdxf.new("R2010", units=units.MM)
    m = doc.modelspace()
    if verify:
        check(doc.units == units.MM and not doc.audit().has_errors, "Invalid views.dxf")
        outlines = iter(m.query("LWPOLYLINE"))
    else:
        for layer, color in (
            ("A-ELEV", 7),
            ("A-SECT", 5),
            ("S-FRAME", 32),
            ("A-TEXT", 3),
        ):
            doc.layers.add(layer, color=color)
    xmin = ymin = math.inf
    xmax = ymax = -math.inf
    y = 0
    for _, _, title, items in views:
        x = 0
        row_height = 0
        layer = {
            "ELEVATIONS": "A-ELEV",
            "SECTIONS & LAYOUTS": "A-SECT",
            "WALL FRAMING": "S-FRAME",
        }[title]
        for view in items:
            a, c, d, e = view.bounds
            w_view = d - a
            h_view = e - c
            row_height = max(row_height, h_view)

            def point(u, z):
                return (x + u - a, y + z - c)

            def label(txt, p):
                if not verify:
                    m.add_text(
                        txt, height=2.3 * plan.scale, dxfattribs={"layer": "A-TEXT"}
                    ).set_placement(p, align=TextEntityAlignment.MIDDLE_CENTER)

            title_x = w_view / 2 + x
            title_y = y - 6 * plan.scale
            label(view.title, (title_x, title_y))
            if not verify:
                title_hw = len(view.title) * 2.3 * plan.scale * 0.6
                xmin = min(xmin, x, title_x - title_hw)
                ymin = min(ymin, y, title_y - 1.15 * plan.scale)
                xmax = max(xmax, x + w_view, title_x + title_hw)
                ymax = max(ymax, y + h_view)
            for text, t, z, w, h in view.labels:
                if min(w, h) > 8 * plan.scale:
                    label(text, point(t, z))
            for role, poly in view.shapes:
                for ring in (poly.exterior, *poly.interiors):
                    pts = [point(*p) for p in list(ring.coords)[:-1]]
                    if verify:
                        line = next(outlines, None)
                        check(
                            line is not None
                            and line.closed
                            and line.dxf.layer == layer,
                            "DXF projection mismatch",
                        )
                        actual_pts = line.get_points("xy")
                        check(
                            (
                                len(actual_pts) == len(pts)
                                and all(
                                    math.dist(pt_a, pt_b) <= 0.001
                                    for pt_a, pt_b in zip(actual_pts, pts)
                                )
                            )
                            or Polygon(actual_pts).equals_exact(Polygon(pts), 0.001),
                            "DXF projection mismatch",
                        )
                    else:
                        m.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})
            x += w_view + 25 * plan.scale
        y += row_height + 30 * plan.scale
    if verify:
        check(next(outlines, None) is None, "Extra DXF geometry")
    else:
        if xmin < xmax and ymin < ymax:
            cx = (xmin + xmax) / 2
            cy = (ymin + ymax) / 2
            hw = (xmax - xmin) * 1.15 / 2
            hh = (ymax - ymin) * 1.15 / 2
            zoom.window(m, (cx - hw, cy - hh), (cx + hw, cy + hh))
        doc.saveas(path)
