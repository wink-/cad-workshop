"""Check exchanged geometry against the final, resolved custom solid."""

import math
from collections import Counter

import numpy as np

from ..parts.catalog import require
from ..parts.inspection import CAD_EPS, MESH_EPS, triangles_3mf, triangles_stl
from ..review.delta import step_solid, volume


def bounds(actual, nominal, eps):
    require(
        np.allclose(actual, [list(nominal.min), list(nominal.max)], rtol=0, atol=eps),
        "Export bounds or placement changed",
    )


def mesh(triangles, design):
    require(
        len(triangles) and np.isfinite(triangles).all(), "Missing or nonfinite mesh"
    )
    vertices, indices = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
    bounds(
        [vertices.min(axis=0), vertices.max(axis=0)],
        design.body.bounding_box(),
        MESH_EPS,
    )
    a, b, c = triangles.transpose(1, 0, 2)
    normal = np.cross(b - a, c - a)
    require((np.linalg.norm(normal, axis=1) > 1e-10).all(), "Degenerate triangles")
    signed = float(np.einsum("ij,ij->", a, normal) / 6)
    require(
        signed > 0
        and math.isclose(signed, design.body.volume, abs_tol=0.001, rel_tol=0.002),
        "Mesh signed volume mismatch",
    )
    edges = Counter()
    for i, j, k in indices.reshape(-1, 3).tolist():
        edges.update(((i, j), (j, k), (k, i)))
    require(
        all(n == 1 and edges[j, i] == 1 for (i, j), n in edges.items()),
        "Open, repeated or misoriented mesh edges",
    )
    euler = len(vertices) - len(edges) // 2 + len(triangles)
    for name, h in design.info["through_bores"].items():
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
        "verified_bores": len(design.info["through_bores"]),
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
    for suffix, read in (("3mf", triangles_3mf), ("stl", triangles_stl)):
        result[suffix] = mesh(read(stage / f"print.{suffix}"), design)
    require(
        result["3mf"]["euler_characteristic"] == result["stl"]["euler_characteristic"],
        "Mesh topology differs",
    )
    return result
