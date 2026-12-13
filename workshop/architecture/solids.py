"""Named, measurable STEP bodies and independent intersection checks."""

from math import dist, isclose

from shapely import STRtree

from ..parts.catalog import require
from ..review.delta import volume

PALETTE = {
    "wall": "#f2eade",
    "partition": "#dfdacb",
    "door": "#d38448",
    "window": "#5f9eb1",
    "overhead-door": "#648b93",
    "slab": "#aaa7a1",
    "foundation": "#79858c",
    "roof": "#285e63",
    "roof-infill": "#dfcba9",
    "porch-roof": "#317c79",
    "deck": "#bd8954",
    "porch": "#c39363",
    "handrail": "#814726",
    "guard": "#8ab9b2",
    "electrical-fixture": "#f19224",
    "electrical-route": "#c46a17",
    "plumbing-fixture": "#1674bc",
    "plumbing-route": "#077ab4",
    "terrain": "#b9caa3",
}


def solid(element):
    from build123d import Color, Face, Solid, Wire

    face = Face(Wire.make_polygon(element.bottom))
    body = Solid.extrude(face, element.vector)
    body.label = element.id
    body.color = Color(int(PALETTE.get(element.role, "#c49163")[1:], 16))
    return body


def write(path, model):
    from build123d import Compound, export_step

    shapes = [solid(e) for e in model.elements]
    require(
        export_step(Compound(children=shapes, label="Architecture"), path),
        "STEP export failed",
    )


def clashes(elements, parts):
    """Find positive common volume. Bounding-box contact alone is allowed."""
    candidates = STRtree([p.footprint for p in elements])
    conflicts = []
    for i, p in enumerate(elements):
        for j in candidates.query(p.footprint):
            if j <= i:
                continue
            q = elements[j]
            if any(
                min(p.bounds[k + 3], q.bounds[k + 3]) - max(p.bounds[k], q.bounds[k])
                < 1e-5
                for k in range(3)
            ):
                continue
            if p.footprint.intersection(q.footprint).area < 1e-5:
                continue
            overlap = volume(parts[p.id].intersect(parts[q.id]))
            if overlap > 0.01:
                conflicts.append(f"{p.id} / {q.id} ({overlap:.2f} mm³)")
                if len(conflicts) >= 12:
                    return conflicts
    return conflicts


def verify(path, model):
    from build123d import import_step

    root = import_step(path)
    parts = {p.label: p for p in root.children}
    require(
        len(root.solids()) == len(parts) == len(model.elements)
        and set(parts) == {e.id for e in model.elements},
        "STEP element identity or count mismatch",
    )
    for element in model.elements:
        item = parts[element.id]
        actual = [tuple(p) for p in item.vertices()]
        require(
            item.is_valid
            and len(item.solids()) == 1
            and isclose(item.volume, element.volume, rel_tol=1e-7, abs_tol=0.01),
            f"STEP volume or shape mismatch at {element.id}",
        )
        expected = element.points
        require(
            len(expected) == len(actual)
            and all(min(dist(a, b) for b in actual) < 0.001 for a in expected),
            f"STEP location mismatch at {element.id}",
        )
    conflicts = clashes(model.elements, parts)
    require(not conflicts, "Intersecting components: " + ", ".join(conflicts))
    return {"step_solids": len(parts), "clashes": 0}
