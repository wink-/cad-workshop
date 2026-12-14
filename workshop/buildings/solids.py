"""Named STEP assemblies. Reopen each member, including the actual jamb and sill vertices."""

from math import dist, isclose

from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.gp import gp_Pnt, gp_Vec
from OCP.TopAbs import TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape
from build123d import Color, Compound, Face, Solid, Wire, export_step, import_step

from ..plans.model import check


def solid(p):
    if not p.profile.interiors:
        poly = BRepBuilderAPI_MakePolygon()
        for u, z in list(p.profile.exterior.coords)[:-1]:
            poly.Add(gp_Pnt(*p.xyz(u, z, p.front)))
        poly.Close()
        face = BRepBuilderAPI_MakeFace(poly.Wire(), True)
        prism = BRepPrimAPI_MakePrism(
            face.Face(), gp_Vec(*p.xyz(0, 0, p.back - p.front))
        )
        body = Solid(prism.Shape())
    else:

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
    check(
        export_step(model, path, write_pcurves=False),
        f"Could not export {path.name}",
    )


def verify(path, pieces):
    model = import_step(path)
    parts = {part.label: part for part in model.children}
    check(
        len(model.solids()) == len(parts) == len(pieces)
        and BRepCheck_Analyzer(model.wrapped, True, False).IsValid(),
        f"Invalid solid count or shape in {path.name}",
    )
    for piece in pieces:
        part = parts.get(piece.id)
        check(part is not None, f"Missing STEP member {piece.id}")
        check(
            isclose(part.volume, piece.volume, abs_tol=0.01, rel_tol=1e-7),
            f"Volume mismatch for {piece.id}",
        )
        vmap = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(part.wrapped, TopAbs_VERTEX, vmap)
        actual = []
        for i in range(1, vmap.Extent() + 1):
            pnt = BRep_Tool.Pnt_s(TopoDS.Vertex_s(vmap.FindKey(i)))
            actual.append((pnt.X(), pnt.Y(), pnt.Z()))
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
