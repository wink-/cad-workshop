"""Independent read-back of STEP, geometry-only 3MF and binary STL for our extrusions."""

from collections import Counter
from math import isclose
from pathlib import Path
from struct import unpack_from
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
from build123d import GeomType, import_step

from .catalog import require

# Numerical limits apply to exchanged coordinates. Physical tolerances live in the design.
CAD_EPS = 0.001
MESH_EPS = 0.01


def bounds(low, high, layout, eps):
    for label, actual, expected in (
        ("minimum", low, (-layout.width / 2, -layout.depth / 2, 0)),
        ("maximum", high, (layout.width / 2, layout.depth / 2, layout.height)),
    ):
        require(
            np.allclose(actual, expected, rtol=0, atol=eps),
            f"Incorrect {label} bounds or placement: {actual}",
        )


def step(path, layout):
    shape = import_step(path)
    require(
        shape.is_valid and len(shape.solids()) == 1, "STEP must contain one valid solid"
    )
    box = shape.bounding_box()
    bounds(list(box.min), list(box.max), layout, CAD_EPS)
    require(
        isclose(shape.volume, layout.volume, rel_tol=1e-7, abs_tol=0.001),
        "STEP volume mismatch",
    )
    rings = [
        (*edge.arc_center, 2 * edge.radius)
        for edge in shape.edges()
        if edge.geom_type == GeomType.CIRCLE and edge.is_closed
    ]
    for hole in layout.holes:
        for z in (0, layout.height):
            target = (hole.x, hole.y, z, hole.diameter)
            require(
                any(np.allclose(r, target, rtol=0, atol=CAD_EPS) for r in rings),
                f"STEP missing circular rim {target}",
            )
    return {
        "solids": 1,
        "volume_mm3": round(shape.volume, 6),
        "verified_bores": len(layout.holes),
    }


def triangles_3mf(path):
    with ZipFile(path) as archive:
        root = ET.fromstring(archive.read("3D/3dmodel.model"))
    require(root.get("unit", "millimeter") == "millimeter", "3MF units must be mm")
    meshes = root.findall(".//{*}mesh")
    items = root.findall(".//{*}build/{*}item")
    require(
        len(meshes) == len(items) == 1
        and not any("transform" in n.attrib for n in root.iter()),
        "Expected one untransformed 3MF mesh and build item",
    )
    require(
        root.find(".//{*}object[@id='%s']/{*}mesh" % items[0].get("objectid"))
        is meshes[0],
        "3MF build item must reference the mesh",
    )
    vertices = np.array(
        [[float(v.get(k)) for k in "xyz"] for v in meshes[0].iterfind(".//{*}vertex")]
    )
    faces = np.array(
        [
            [int(f.get(k)) for k in ("v1", "v2", "v3")]
            for f in meshes[0].iterfind(".//{*}triangle")
        ]
    )
    require(
        faces.size and faces.min() >= 0 and faces.max() < len(vertices),
        "Invalid 3MF vertex reference",
    )
    return vertices[faces]


def triangles_stl(path):
    raw = Path(path).read_bytes()
    require(
        len(raw) >= 84 and len(raw) == 84 + 50 * unpack_from("<I", raw, 80)[0],
        "Truncated or invalid binary STL",
    )
    dtype = np.dtype(
        [("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("attribute", "<u2")]
    )
    return np.frombuffer(raw, offset=84, dtype=dtype)["vertices"].astype(float)


def mesh(triangles, layout):
    require(
        len(triangles) > 0 and np.isfinite(triangles).all(), "Empty or nonfinite mesh"
    )
    # STL repeats each vertex on every face. Index by coordinates for both file types.
    vertices, indices = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
    bounds(vertices.min(axis=0), vertices.max(axis=0), layout, MESH_EPS)
    a, b, c = triangles.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    require(
        (np.linalg.norm(normals, axis=1) > 1e-10).all(), "Degenerate mesh triangles"
    )
    volume = float(np.einsum("ij,ij->", a, normals) / 6)
    require(
        isclose(volume, layout.volume, rel_tol=0.002, abs_tol=0.001),
        f"Mesh signed volume {volume:.4f} does not match {layout.volume:.4f}",
    )
    edges = Counter()
    for i, j, k in indices.reshape(-1, 3).tolist():
        edges.update(((i, j), (j, k), (k, i)))
    require(
        all(n == 1 and edges[v, u] == 1 for (u, v), n in edges.items()),
        "Mesh has open, repeated or inconsistently wound edges",
    )
    euler = len(vertices) - len(edges) // 2 + len(triangles)
    require(
        euler == 2 - 2 * len(layout.holes), "Unexpected mesh topology or bore count"
    )
    # Both rims must be present around the specified center. Limit the chord error
    # as well as the vertex radius so a coarse polygon cannot pass as a bore.
    for h in layout.holes:
        offsets = vertices[:, :2] - [h.x, h.y]
        radial = np.linalg.norm(offsets, axis=1)
        r = h.diameter / 2
        require(radial.min() >= r - MESH_EPS / 2, "Vertex inside bore")
        for z in (0, layout.height):
            rim = offsets[
                (abs(radial - r) <= MESH_EPS / 2)
                & (abs(vertices[:, 2] - z) <= MESH_EPS)
            ]
            require(len(rim) >= 8, "Missing mesh bore rim")
            angles = np.sort(np.arctan2(rim[:, 1], rim[:, 0]))
            gap = np.diff(angles, append=angles[0] + 2 * np.pi).max()
            require(
                h.diameter * (1 - np.cos(gap / 2)) <= MESH_EPS, "Bore mesh too coarse"
            )
    return {
        "triangles": len(triangles),
        "volume_mm3": round(volume, 6),
        "edge_pairing": "passed",
        "euler_characteristic": euler,
        "verified_bores": len(layout.holes),
    }


def inspect(folder, nominal, printable):
    return {
        "step": step(folder / "model.step", nominal),
        "3mf": mesh(triangles_3mf(folder / "print.3mf"), printable),
        "stl": mesh(triangles_stl(folder / "print.stl"), printable),
    }
