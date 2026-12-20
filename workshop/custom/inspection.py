"""Check exchanged geometry against the final, resolved custom solid."""

import math

import numpy as np

from ..exchange import unique_vertices
from ..parts.catalog import require
from ..parts.inspection import CAD_EPS, MESH_EPS, triangles_3mf, triangles_stl
from ..review.delta import step_solid, volume


def bounds(actual, nominal, eps):
    require(
        np.allclose(actual, [list(nominal.min), list(nominal.max)], rtol=0, atol=eps),
        "Export bounds or placement changed",
    )


def mesh(triangles, design, *, body=None, bore_map=None):
    target_body = body if body is not None else design.body
    target_bores = bore_map if bore_map is not None else design.info["through_bores"]
    require(
        len(triangles) and np.isfinite(triangles).all(), "Missing or nonfinite mesh"
    )
    vertices, indices = unique_vertices(triangles.reshape(-1, 3))
    bounds(
        [vertices.min(axis=0), vertices.max(axis=0)],
        target_body.bounding_box(),
        MESH_EPS,
    )
    a, b, c = triangles.transpose(1, 0, 2)
    normal = np.cross(b - a, c - a)
    require((np.linalg.norm(normal, axis=1) > 1e-10).all(), "Degenerate triangles")
    signed = float(np.einsum("ij,ij->", a, normal) / 6)
    require(
        signed > 0
        and math.isclose(signed, target_body.volume, abs_tol=0.001, rel_tol=0.002),
        "Mesh signed volume mismatch",
    )
    tris = indices.reshape(-1, 3).astype(np.int64)
    u = tris.ravel()
    v = np.roll(tris, -1, axis=1).ravel()
    edge_keys, counts = np.unique((u << 32) | v, return_counts=True)
    rev_keys = np.sort((v << 32) | u)
    require(
        (counts == 1).all()
        and len(edge_keys) == len(rev_keys)
        and np.array_equal(edge_keys, rev_keys),
        "Open, repeated or misoriented mesh edges",
    )
    euler = len(vertices) - len(edge_keys) // 2 + len(triangles)
    for name, h in target_bores.items():
        delta = vertices[:, :2] - h["xy"]
        r = h["diameter"] / 2
        distance = np.linalg.norm(delta, axis=1)
        require(
            distance.min() >= r - MESH_EPS / 2, f"{name} has material inside the bore"
        )
        for z in h["rims_z"]:
            ring = delta[
                (abs(distance - r) <= MESH_EPS / 2)
                & (abs(vertices[:, 2] - z) <= MESH_EPS)
            ]
            require(len(ring) >= 8, f"{name} missing mesh rim")
            angles = np.sort(np.arctan2(ring[:, 1], ring[:, 0]))
            gap = np.diff(angles, append=angles[0] + 2 * np.pi).max()
            require(
                2 * r * (1 - np.cos(gap / 2)) <= MESH_EPS, f"{name} mesh too coarse"
            )
    return {
        "triangles": len(triangles),
        "volume_mm3": round(signed, 6),
        "edge_pairing": "passed",
        "euler_characteristic": euler,
        "verified_bores": len(target_bores),
    }


def inspect(stage, design):
    from .design import bores

    body = design.body
    step = step_solid((stage / "model.step").read_bytes())
    bb = step.bounding_box()
    bounds([list(bb.min), list(bb.max)], body.bounding_box(), CAD_EPS)
    require(
        math.isclose(step.volume, body.volume, abs_tol=0.001, rel_tol=1e-7),
        "STEP volume mismatch",
    )
    require(
        volume(body - step) < 0.001 and volume(step - body) < 0.001,
        "STEP material mismatch",
    )
    holes = bores(step, design.info["features"], design.printer.wall)
    for name, bore in holes.items():
        zs = design.info["through_bores"][name]["rims_z"]
        require(
            len(zs) == len(bore["rims_z"])
            and np.allclose(zs, bore["rims_z"], atol=CAD_EPS, rtol=0),
            f"STEP bore rims changed at {name}",
        )
    result = {
        "step": {
            "solids": 1,
            "volume_mm3": round(step.volume, 6),
            "verified_bores": len(holes),
        }
    }
    mesh_body = design.mesh_body or body
    mesh_bores = design.info.get("mesh_through_bores") or design.info["through_bores"]
    for suffix, read in (("3mf", triangles_3mf), ("stl", triangles_stl)):
        result[suffix] = mesh(
            read(stage / f"print.{suffix}"), design, body=mesh_body, bore_map=mesh_bores
        )
    require(
        result["3mf"]["euler_characteristic"] == result["stl"]["euler_characteristic"],
        "Mesh topology differs",
    )
    return result
