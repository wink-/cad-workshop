"""Clip a welded print mesh in its own coordinate system and audit the two shells."""

import math
from dataclasses import dataclass

import numpy as np
import shapely
from scipy.sparse import coo_array
from scipy.sparse.csgraph import connected_components

from ...exchange import unique_vertices
from ...parts.catalog import require


@dataclass
class Cut:
    meshes: tuple
    # Each exterior triangle keeps the index of its source triangle as an audit
    # trail. The remaining triangles close the two opposite sides of the seam.
    parents: tuple
    interface: object


def _intersection(a, b, z):
    # Sort by height so adjacent triangles interpolate the same point bit for bit.
    if a[2] > b[2]:
        a, b = b, a
    t = (z - a[2]) / (b[2] - a[2])
    return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), z)


def split(source, z):
    require(
        np.min(abs(source[:, :, 2] - z)) > 1e-5,
        "Split passes through a mesh vertex. Change cap_mm to move the interface.",
    )
    meshes = ([], [])
    parents = ([], [])
    lines = []
    for i, face in enumerate(source.tolist()):
        regions = ([], [])
        seam = []
        for a, b in zip(face, face[1:] + face[:1], strict=True):
            side = int(a[2] > z)
            regions[side].append(a)
            if (a[2] > z) != (b[2] > z):
                point = _intersection(a, b, z)
                seam.append(point[:2])
                regions[0].append(point)
                regions[1].append(point)
        if seam:
            lines.append(seam)
        for side, polygon in enumerate(regions):
            for j in range(2, len(polygon)):
                meshes[side].append((polygon[0], polygon[j - 1], polygon[j]))
                parents[side].append(i)
    require(lines, "Choose a split inside the printed part")
    try:
        outline = shapely.MultiLineString(lines)
        interface = shapely.build_area(outline)
        require(
            outline.is_simple
            and interface.is_valid
            and interface.area > 1e-6
            and math.isclose(interface.length, outline.length, rel_tol=1e-10),
            "Expected closed, non-crossing material interface loops",
        )
        triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(interface))
        require(len(triangles), "Could not triangulate the interface")
        xy = shapely.get_coordinates(shapely.orient_polygons(triangles)).reshape(
            -1, 4, 2
        )[:, :3]
    except shapely.errors.GEOSException as exc:
        raise ValueError("This section could not be closed. Change cap_mm.") from exc
    cap = np.full((*xy.shape[:2], 3), z, dtype=float)
    cap[:, :, :2] = xy
    return Cut(
        (np.concatenate([meshes[0], cap]), np.concatenate([meshes[1], cap[:, ::-1]])),
        tuple(np.asarray(p, dtype=int) for p in parents),
        interface,
    )


def normals(t):
    return np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])


def volume(mesh):
    """Signed tetrahedral volume about a local origin for offset profiles."""
    return float(np.einsum("ij,ij->", mesh[:, 0] - mesh[0, 0], normals(mesh)) / 6)


def indexed(mesh):
    vertices, index = unique_vertices(mesh.reshape(-1, 3))
    return vertices, index.reshape(-1, 3)


def check_shell(mesh):
    require(
        len(mesh)
        and np.isfinite(mesh).all()
        and (np.linalg.norm(normals(mesh), axis=1) > 1e-10).all(),
        "Invalid or degenerate triangles in a print body. Change cap_mm.",
    )
    vertices, faces = indexed(mesh)
    edges = np.vstack((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
    graph = coo_array(
        (np.ones(len(edges), dtype=int), edges.T), shape=(len(vertices), len(vertices))
    ).tocsr()
    require(
        (graph.data == 1).all() and (graph != graph.T).nnz == 0,
        "Mesh must be closed with paired, oppositely wound edges",
    )
    require(
        connected_components(graph, directed=False, return_labels=False) == 1,
        "Each material needs one connected shell. Move the interface away from islands or enclosed voids.",
    )
    result = volume(mesh)
    require(result > 1e-6, "Expected a positive solid volume for each material")
    return result


def verify_exterior(source, pieces, parents):
    """Recover each original oriented triangular patch from its children."""
    parent = source[parents]
    n = normals(parent)
    n2 = np.einsum("ij,ij->i", n, n)
    # No child vertex may leave the parent plane or its three edge half-spaces.
    delta = pieces - parent[:, :1]
    tolerance = 1e-8
    require(
        (
            abs(np.einsum("ijk,ik->ij", delta, n)) <= tolerance * np.sqrt(n2[:, None])
        ).all(),
        "Exterior surface moved out of its source plane",
    )
    for j in range(3):
        a = parent[:, j]
        e = parent[:, (j + 1) % 3] - a
        inside = np.cross(n, e)
        distance = np.einsum("ijk,ik->ij", pieces - a[:, None], inside)
        require(
            (distance >= -tolerance * np.linalg.norm(inside, axis=1)[:, None]).all(),
            "A body shifted outside the original surface",
        )
    child_normals = normals(pieces)
    recovered = np.zeros_like(source[:, 0])
    np.add.at(recovered, parents, child_normals)
    require(
        (np.einsum("ij,ij->i", child_normals, n) > 0).all()
        and np.allclose(recovered, normals(source), atol=1e-9, rtol=1e-9),
        "Body exteriors do not cover every source face",
    )


def verify(source, z, cut, meshes):
    """Require seam coincidence, opposite orientation, same envelope and no loss."""
    volumes = [check_shell(body) for body in meshes]
    seams, exterior = [], []
    for side, (body, parents) in enumerate(zip(meshes, cut.parents, strict=True)):
        heights = body[:, :, 2]
        require(
            (heights >= z).all() if side else (heights <= z).all(),
            "Material crosses into the other side of the interface",
        )
        at_interface = (heights == z).all(axis=1)
        require(
            int((~at_interface).sum()) == len(parents) and at_interface.any(),
            "Incorrect number of interface faces",
        )
        seams.append(body[at_interface])
        exterior.append(body[~at_interface])
    require(
        np.array_equal(seams[0], seams[1][:, ::-1])
        and (normals(seams[0])[:, 2] > 0).all(),
        "Interface triangles do not coincide with opposite winding",
    )
    try:
        polygons = shapely.polygons(seams[0][:, :, :2])
        union = shapely.coverage_union_all(polygons)
        require(
            union.is_valid
            and union.equals(cut.interface)
            and math.isclose(
                sum(shapely.area(polygons)), cut.interface.area, rel_tol=1e-9
            ),
            "The seam has a gap or overlap",
        )
    except shapely.errors.GEOSException as exc:
        raise ValueError("Invalid interface coverage") from exc
    pieces = np.concatenate(exterior)
    verify_exterior(source, pieces, np.concatenate(cut.parents))
    for bound in (np.min, np.max):
        require(
            np.array_equal(bound(source, axis=(0, 1)), bound(pieces, axis=(0, 1))),
            "Source print bounds changed",
        )
    require(
        math.isclose(sum(volumes), volume(source), abs_tol=1e-6, rel_tol=1e-9),
        "Combined body volume differs from the source print mesh",
    )
    return volumes
