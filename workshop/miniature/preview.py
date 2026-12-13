"""Two local previews. Keep the assembly pose distinct from print orientations."""

import json
from html import escape

from shapely import get_parts

from ..buildings import viewer
from ..review.assembly import Item
from ..review.model import mesh


def write(stage, model, pieces, report):
    parts = []
    for piece in pieces:
        body = piece.name == "body"
        item = Item(
            piece.name.title(), piece.assembled, "wall" if body else "roof-zone"
        )
        part = mesh(item)
        # Draw real edges of the planar solids without triangulation seams.
        indices = {tuple(point): i for i, point in enumerate(part["points"])}
        part["edges"] = [
            [indices[tuple(round(x, 6) for x in vertex)] for vertex in edge.vertices()]
            for edge in piece.assembled.edges()
        ]
        part["offset"] = [0, 0, 0 if body else model.body_size[2] * 0.6]
        parts.append(part)
    info = f"1:{model.scale}   /   Assembled view   /   {len(model.plan.openings)} openings"
    page = viewer.page(
        json.dumps([parts], separators=(",", ":")), model.plan.title, info
    )
    page = page.replace("building.step or framing.step", "body.step")
    if model.roof:
        page = page.replace('byId("roof").hidden=true;', "")
    (stage / "model.html").write_text(page, encoding="utf8")
    (stage / "review.svg").write_text(sheet(model, report), encoding="utf8")


def sheet(model, report):
    p = model.plan
    w, d, h = model.body_size
    factor = min(600 / w, 405 / d)

    def path(polygon, fill):
        def ring(r):
            pts = [model.xyz(x, y, 0) for x, y in r.coords]
            return (
                "M"
                + " ".join(
                    f"{365 + x * factor:.3f},{345 - y * factor:.3f}" for x, y, _ in pts
                )
                + " Z"
            )

        outline = " ".join(map(ring, [polygon.exterior, *polygon.interiors]))
        return f'<path fill="{fill}" fill-rule="evenodd" d="{outline}"/>'

    drawing = path(p.envelope, "#e5efec")
    drawing += "".join(path(part, "#183e45") for part in get_parts(p.solid))
    for o in p.openings:
        drawing += path(o.cut, "#d48030" if o.kind == "door" else "#269bba")

    checks = report["preflight"]
    rows = [
        ("Body  /  floor down", f"{w:.2f} × {d:.2f} × {h:.2f}"),
        (
            "Floor  /  thinnest wall",
            f"{model.floor / model.scale:.2f}  /  {checks['thinnest_wall_mm']:.2f}",
        ),
        (
            f"{len(p.openings)} openings  /  longest bridge",
            f"{checks['longest_bridge_mm']:.2f}",
        ),
    ]
    if model.roof:
        rows.append(
            ("Roof  /  gable end down", " × ".join(f"{n:.2f}" for n in model.roof_size))
        )
    panel = "".join(
        f'<g transform="translate(748 {208 + i * 92})"><text fill="#486d73">{label}</text><text y="34" font-size="24" font-weight="bold">{value}</text></g>'
        for i, (label, value) in enumerate(rows)
    )
    title = p.title if len(p.title) <= 28 else p.title[:27] + "…"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1120" height="690" viewBox="0 0 1120 690" font-family="DejaVu Sans, sans-serif" font-size="17" fill="#183e45">
<title>{escape(p.title)} / Model at 1:{model.scale}</title>
<rect width="1120" height="690" fill="#f5f8f6"/>
<text x="44" y="41" fill="#066961" font-size="14" letter-spacing="2" font-weight="bold">CAD WORKSHOP  /  SCALE MODEL</text>
<text x="44" y="86" font-size="30" font-weight="bold">{escape(title)}</text>
<text x="1076" y="82" font-size="42" text-anchor="end" font-weight="bold">1:{model.scale}</text>
<rect x="40" y="115" width="650" height="500" rx="12" fill="white"/>
{drawing}
<rect x="208" y="578" width="18" height="14" fill="#d48030"/>
<text x="236" y="592">Door</text>
<rect x="320" y="578" width="18" height="14" fill="#269bba"/>
<text x="348" y="592">Window</text>
<rect x="455" y="578" width="18" height="14" fill="#183e45"/>
<text x="483" y="592">Wall</text>
<text x="748" y="154" fill="#066961" font-size="14" letter-spacing="2" font-weight="bold">PRINT SIZE  /  X × Y × Z  /  MM</text>
{panel}
<text x="44" y="658" font-size="16">Import each piece separately at 100%. Verify bridges, supports and bed adhesion in the slicer.</text>
</svg>"""
