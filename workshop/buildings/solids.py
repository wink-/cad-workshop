"""Named STEP assemblies. Reopen each member, including the actual jamb and sill vertices."""

from math import dist, isclose
from build123d import Color, Compound, Face, Solid, Wire, export_step, import_step
from ..plans.model import check


def solid(p):
    def wire(ring):
        return Wire.make_polygon(
            [p.xyz(u, z, p.front) for u, z in list(ring.coords)[:-1]]
        )

    face = Face(wire(p.profile.exterior), [wire(r) for r in p.profile.interiors])
    body = Solid.extrude(face, p.xyz(0, 0, p.back - p.front))
    body.label = p.id
    body.color = Color(
        {
            "floor-zone": "slategray",
            "wall": "ivory",
            "gable": "wheat",
            "roof-zone": "darkslategray",
            "header": "sienna",
            "rafter": "peru",
            "joist": "tan",
            "rim": "tan",
        }.get(p.role, "burlywood")
    )
    return body


def write(path, pieces):
    shapes = [solid(p) for p in pieces]
    model = Compound(children=shapes, label="Concept")
    check(export_step(model, path), f"Could not export {path.name}")


def verify(path, pieces):
    model = import_step(path)
    parts = {part.label: part for part in model.children}
    check(
        len(model.solids()) == len(parts) == len(pieces) and model.is_valid,
        f"Invalid solid count or shape in {path.name}",
    )
    for piece in pieces:
        part = parts.get(piece.id)
        check(part is not None, f"Missing STEP member {piece.id}")
        check(
            isclose(part.volume, piece.volume, abs_tol=0.01, rel_tol=1e-7),
            f"Volume mismatch for {piece.id}",
        )
        actual = [tuple(v) for v in part.vertices()]
        expected = [
            piece.xyz(u, z, v)
            for r in (piece.profile.exterior, *piece.profile.interiors)
            for u, z in list(r.coords)[:-1]
            for v in (piece.front, piece.back)
        ]
        check(
            len(expected) == len(actual)
            and all(any(dist(a, e) < 0.001 for a in actual) for e in expected),
            f"Incorrect STEP profile for {piece.id}",
        )
    return len(pieces)
