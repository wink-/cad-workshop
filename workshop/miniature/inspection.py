"""Reopen all exchanges and compare them to dimensions derived from the source."""

from math import isclose

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape
from build123d import export_step, import_step

from ..exchange import unique_vertices, write_3mf_and_stl
from ..parts.catalog import require
from ..parts.inspection import CAD_EPS, MESH_EPS, triangles_3mf, triangles_stl


def check_roof(pieces):
    body, roof = (piece.assembled for piece in pieces)
    gap = body.distance_to(roof)
    require(gap <= CAD_EPS, "The assembled roof does not touch the model")
    overlap = body.intersect(roof)
    require(overlap is None or not overlap.solids(), "Roof interferes with the body")
    return {"gap_mm": round(gap, 6), "solid_overlap": False}


def geometry(piece, vertices, volume, openings, eps):
    w, d, h = piece.size
    for actual, expected in (
        (vertices.min(axis=0), (-w / 2, -d / 2, 0)),
        (vertices.max(axis=0), (w / 2, d / 2, h)),
    ):
        require(
            np.allclose(actual, expected, rtol=0, atol=eps),
            f"Incorrect {piece.name} scale or placement",
        )
    require(
        isclose(volume, piece.volume, abs_tol=0.001, rel_tol=1e-5),
        f"{piece.name} volume mismatch",
    )
    for opening in openings:
        for corner in opening["corners_mm"]:
            require(
                np.any(np.all(np.abs(vertices - corner) <= eps, axis=1)),
                f"Missing jamb or sill corner for {opening['id']}",
            )
    return {"volume_mm3": round(volume, 6), "verified_openings": len(openings)}


def check_mesh(piece, triangles, openings):
    require(
        len(triangles) > 0 and np.isfinite(triangles).all(), "Empty or nonfinite mesh"
    )
    vertices, indices = unique_vertices(triangles.reshape(-1, 3))
    a, b, c = triangles.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    require((np.linalg.norm(normals, axis=1) > 1e-10).all(), "Degenerate triangle")
    tris = indices.reshape(-1, 3).astype(np.int64)
    u = tris.ravel()
    v = np.roll(tris, -1, axis=1).ravel()
    edge_keys, counts = np.unique((u << 32) | v, return_counts=True)
    rev_keys = np.sort((v << 32) | u)
    require(
        (counts == 1).all()
        and len(edge_keys) == len(rev_keys)
        and np.array_equal(edge_keys, rev_keys),
        "Mesh has open, repeated or inconsistently wound edges",
    )
    # Each opening is a through-hole bounded below by the floor or sill and above by the lintel.
    euler = len(vertices) - len(edge_keys) // 2 + len(triangles)
    require(euler == 2 - 2 * len(openings), "Unexpected mesh topology or opening count")
    volume = float(np.einsum("ij,ij->", a, normals) / 6)
    checks = geometry(piece, vertices, volume, openings, MESH_EPS)
    return dict(
        **checks,
        edge_pairing="passed",
        euler_characteristic=euler,
        triangles=len(triangles),
    )


def export(stage, piece, openings):
    path = stage / piece.name
    shape = piece.printed
    require(
        shape.is_valid and len(shape.solids()) == 1, f"Invalid solid for {piece.name}"
    )
    shape.label = piece.name.title()
    require(
        export_step(shape, path.with_suffix(".step"), write_pcurves=False),
        "STEP export failed",
    )
    write_3mf_and_stl(shape, path.with_suffix(".3mf"), path.with_suffix(".stl"))
    step = import_step(path.with_suffix(".step"))
    require(
        step.is_valid and len(step.solids()) == 1, "STEP must contain one valid solid"
    )
    vmap = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(step.wrapped, TopAbs_VERTEX, vmap)
    vertices = np.array(
        [
            (pnt.X(), pnt.Y(), pnt.Z())
            for pnt in (
                BRep_Tool.Pnt_s(TopoDS.Vertex_s(vmap.FindKey(i)))
                for i in range(1, vmap.Extent() + 1)
            )
        ],
        dtype=float,
    )
    checks = geometry(piece, vertices, step.volume, openings, CAD_EPS)
    for opening in openings:
        center = tuple(np.mean(opening["corners_mm"], axis=0))
        require(not step.is_inside(center), f"Blocked opening {opening['id']}")
    report = {
        "size_mm": list(piece.size),
        "orientation": piece.orientation,
        "step": dict(**checks, solids=1),
    }
    for suffix, reader in (("stl", triangles_stl), ("3mf", triangles_3mf)):
        report[suffix] = check_mesh(
            piece, reader(path.with_suffix("." + suffix)), openings
        )
    return report
