"""A self-contained model for local review. No network, plugins or CAD runtime."""

import html
import json
from pathlib import Path
from shapely import constrained_delaunay_triangles
from .framing import stock_face


def mesh(p, spec):
    # Keep true edges separate so the viewer never outlines triangulation seams.
    points = []
    lookup = {}

    def vertex(u, z, v):
        pos = p.xyz(u, z, v)
        if pos not in lookup:
            lookup[pos] = len(points)
            points.append([round(n, 5) for n in pos])
        return lookup[pos]

    faces = []
    edges = []
    ends = (p.front, p.back)
    for tri in constrained_delaunay_triangles(p.profile).geoms:
        for v in ends:
            faces.append([vertex(u, z, v) for u, z in list(tri.exterior.coords)[:-1]])
    for ring in (p.profile.exterior, *p.profile.interiors):
        for a, b in zip(ring.coords, list(ring.coords)[1:]):
            i, j = [vertex(*a, v) for v in ends]
            k, far = [vertex(*b, v) for v in ends]
            faces.extend([[i, j, far], [i, far, k]])
            edges.extend([[i, j], [i, k], [j, far]])
    detail = f"{p.id}  /  {p.group}"
    if p.length:
        detail += f"    •    {stock_face(p, spec):g} × {p.depth:g} × {p.length:.1f} mm"
        if p.opening:
            detail += f"    •    {p.opening}"
    return dict(points=points, faces=faces, edges=edges, role=p.role, detail=detail)


def write(folder, b):
    data = json.dumps(
        [[mesh(p, b.spec) for p in pieces] for pieces in (b.shell, b.frame)],
        separators=(",", ":"),
    )
    p = b.plan
    description = f"{p.length(b.width)} × {p.length(b.span)}   /   {b.spec.pitch:g}:12 gable   /   {len(b.frame)} members"
    (folder / "model.html").write_text(
        page(
            data,
            p.title,
            description,
            default_units="in" if getattr(p, "units", "mm") == "in" else "mm",
        ),
        encoding="utf8",
    )


def page(data, title, description, *, tabs=("Envelope", "Framing"), hide_roof=False,
         cart_motion=False, default_units=None):
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf8")
    style = script = ""
    if cart_motion:
        app = Path(__file__).parents[1] / "app"
        style = (app / "cart-motion.css").read_text(encoding="utf8")
        script = (app / "js/cart-motion.js").read_text(encoding="utf8")
        # The offline packet runs from file:// without fetching ES modules.
        script = script.replace(
            'import { cartCollisions } from "./cart-collisions.js";',
            (app / "js/cart-collisions.js").read_text(encoding="utf8"),
        )
        script = script.replace("export function ", "function ")
    explicit_units = default_units in ("in", "mm")
    resolved_units = default_units if explicit_units else "mm"
    return (
        template.replace("/*@CART_STYLE@*/", style)
        .replace("/*@CART_SCRIPT@*/", script)
        .replace("@INFO@", html.escape(description))
        .replace("@TITLE@", html.escape(title))
        .replace("@TAB0@", html.escape(tabs[0]))
        .replace("@TAB1@", html.escape(tabs[1]))
        .replace("@HIDE_ROOF@", "true" if hide_roof else "false")
        .replace("@DEFAULT_UNITS@", resolved_units)
        .replace("@ALLOW_GLOBAL_UNITS@", "false" if explicit_units else "true")
        .replace("@PROJECT_KEY@", json.dumps(str(title)))
        .replace("@MODEL@", data.replace("<", r"\u003c"))
    )
