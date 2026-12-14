"""Independent read-back of STEP, geometry-only 3MF and binary STL for our extrusions."""

from math import isclose, pi
from pathlib import Path
from struct import unpack_from
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomAbs import GeomAbs_Circle
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape
from build123d import import_step

from ..exchange import unique_vertices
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
    vol = shape.volume
    require(
        isclose(vol, layout.volume, rel_tol=1e-7, abs_tol=0.001),
        "STEP volume mismatch",
    )
    emap = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape.wrapped, TopAbs_EDGE, emap)
    rings = []
    for i in range(1, emap.Extent() + 1):
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(emap.FindKey(i)))
        if curve.GetType() == GeomAbs_Circle:
            u0 = curve.FirstParameter()
            u1 = curve.LastParameter()
            if abs(abs(u1 - u0) - 2 * pi) < 1e-6 or (
                abs(u1 - u0) > 1e-6 and curve.Value(u0).Distance(curve.Value(u1)) < 1e-7
            ):
                circ = curve.Circle()
                loc = circ.Location()
                rings.append((loc.X(), loc.Y(), loc.Z(), 2 * circ.Radius()))
    for hole in layout.holes:
        for z in (0, layout.height):
            target = (hole.x, hole.y, z, hole.diameter)
            require(
                any(np.allclose(r, target, rtol=0, atol=CAD_EPS) for r in rings),
                f"STEP missing circular rim {target}",
            )
    return {
        "solids": 1,
        "volume_mm3": round(vol, 6),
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
    ns = root.tag[: root.tag.rfind("}") + 1] if "}" in root.tag else ""
    verts_el = meshes[0].find(ns + "vertices")
    tris_el = meshes[0].find(ns + "triangles")
    require(
        verts_el is not None and tris_el is not None,
        "Invalid 3MF vertex reference",
    )
    vtag = ns + "vertex"
    ttag = ns + "triangle"
    require(
        all(v.tag == vtag for v in verts_el) and all(f.tag == ttag for f in tris_el),
        "Invalid 3MF vertex reference",
    )
    vertices = np.fromiter(
        (float(v.attrib[k]) for v in verts_el for k in ("x", "y", "z")),
        dtype=float,
        count=3 * len(verts_el),
    ).reshape(-1, 3)
    faces = np.fromiter(
        (int(f.attrib[k]) for f in tris_el for k in ("v1", "v2", "v3")),
        dtype=np.intp,
        count=3 * len(tris_el),
    ).reshape(-1, 3)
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
    vertices, indices = unique_vertices(triangles.reshape(-1, 3))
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
    euler = len(vertices) - len(edge_keys) // 2 + len(triangles)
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
