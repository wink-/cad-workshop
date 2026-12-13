"""Recover prismatic profiles by slicing a closed mesh in its source coordinates."""

import math
from io import BytesIO
from struct import unpack_from

import numpy as np
import shapely as sh
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from ...parts.catalog import require

MAX_TRIANGLES = 500_000


def load(path):
    raw = path.read_bytes()
    if len(raw) >= 84 and 84 + 50 * unpack_from("<I", raw, 80)[0] == len(raw):
        count = (len(raw) - 84) // 50
        require(4 <= count <= MAX_TRIANGLES, "STL must contain 4 to 500,000 triangles")
        dtype = [
            ("normal", "<f4", 3),
            ("vertices", "<f4", (3, 3)),
            ("attribute", "<u2"),
        ]
        return np.frombuffer(raw, offset=84, dtype=dtype)["vertices"].astype(
            float
        ), "binary STL"
    # Check the binary count first. Binary files may also begin with 'solid'.
    rows = (line.strip().lower().split() for line in BytesIO(raw) if line.strip())

    def row():
        return next(rows, [])

    require(row()[:1] == [b"solid"], "Invalid or truncated binary or ASCII STL")
    triangles = []
    while True:
        head = row()
        if head[:1] == [b"endsolid"]:
            break
        require(
            len(head) == 5
            and head[:2] == [b"facet", b"normal"]
            and row() == [b"outer", b"loop"],
            "Invalid ASCII STL facet",
        )
        require(len(triangles) < MAX_TRIANGLES, "Over 500,000 STL triangles")
        triangle = []
        for _ in range(3):
            vertex = row()
            require(
                len(vertex) == 4 and vertex[0] == b"vertex", "Invalid ASCII STL vertex"
            )
            triangle.append([float(n) for n in vertex[1:]])
        require(
            row() == [b"endloop"] and row() == [b"endfacet"],
            "Incomplete ASCII STL facet",
        )
        triangles.append(triangle)
    require(len(triangles) >= 4 and not row(), "Use one complete STL solid")
    return np.array(triangles), "ASCII STL"


def inspect(t):
    vertices, idx = np.unique(t.reshape(-1, 3), axis=0, return_inverse=True)
    idx = idx.reshape(-1, 3)
    edges_from = idx.ravel()
    edges_to = np.roll(idx, -1, axis=1).ravel()
    n = len(vertices)
    directed = np.sort(edges_from * n + edges_to)
    require(
        np.all(np.diff(directed) > 0)
        and np.array_equal(directed, np.sort(edges_to * n + edges_from)),
        "STL requires a closed watertight mesh with consistent winding",
    )
    graph = coo_matrix(
        (np.ones(len(edges_from), dtype=np.uint8), (edges_from, edges_to)), shape=(n, n)
    )
    require(
        connected_components(graph, directed=False, return_labels=False) == 1,
        "Select a single connected STL shell",
    )
    a, b, c = t.transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    norms = np.linalg.norm(normals, axis=1)
    require((norms > 0).all(), "Degenerate STL triangles")
    volume = float(np.einsum("ij,ij->", a - vertices[0], normals) / 6)
    require(abs(volume) > 1e-9, "STL has zero volume")
    # Constant sections only have vertical faces and two horizontal caps.
    lo, hi = vertices[:, 2].min(), vertices[:, 2].max()
    z = t[:, :, 2]
    caps = (np.max(z, axis=1) == lo) | (np.min(z, axis=1) == hi)
    vertical = np.abs(normals[:, 2]) <= 1e-9 * norms
    prism = bool((caps | vertical).all())
    euler = n - len(directed) // 2 + len(t)
    return volume, float(lo), float(hi), prism, euler


def section(t, z):
    # Always interpolate from the lower end so shared edges intersect identically.
    levels = t[:, :, 2]
    require(
        not np.any(np.all(levels == z, axis=1)),
        "Section coincides with a facet. Shift --slice-mm slightly.",
    )
    low = levels < z
    i, j = np.where(low != np.roll(low, -1, axis=1))
    a, b = t[i, j], t[i, (j + 1) % 3]
    swap = (a[:, 2] > b[:, 2])[:, None]
    a, b = np.where(swap, b, a), np.where(swap, a, b)
    ratio = (z - a[:, 2]) / (b[:, 2] - a[:, 2])
    pts = a[:, :2] + ratio[:, None] * (b - a)[:, :2]
    lines = pts.reshape(-1, 2, 2)
    lines = lines[np.any(lines[:, 0] != lines[:, 1], axis=1)]
    require(len(lines) >= 3, "No closed section at this slice")
    geom = sh.multilinestrings(lines)
    _, cuts, dangles, invalid = sh.polygonize_full(sh.get_parts(geom))
    require(
        cuts.is_empty and dangles.is_empty and invalid.is_empty,
        "Ambiguous STL cut. Shift --slice-mm slightly.",
    )
    region = sh.build_area(geom)
    require(
        region.geom_type == "Polygon" and region.is_valid and region.area > 0,
        "Select one connected STL section",
    )
    return region


def fit_hole(ring, tolerance, eps):
    pts = np.array(sh.Polygon(ring).normalize().simplify(eps).exterior.coords[:-1])
    require(
        len(pts) >= 8,
        "Through-cut is not a well-sampled circle. Use a profile with circular holes only.",
    )
    mean = pts.mean(axis=0)
    p = pts - mean
    linear = np.column_stack((2 * p, np.ones(len(p))))
    delta = np.linalg.lstsq(linear, (p * p).sum(axis=1), rcond=None)[0][:2]
    center = mean + delta
    radii = np.linalg.norm(pts - center, axis=1)
    radius = float(radii.mean())
    error = float(np.abs(radii - radius).max())
    dx, dy = (pts - center).T
    angles = np.sort(np.arctan2(dy, dx))
    gap = float(np.diff(angles, append=angles[0] + 2 * math.pi).max())
    sag = radius * (1 - math.cos(gap / 2))
    require(
        gap <= math.pi / 3
        and error <= min(radius * 0.02, tolerance)
        and error + sag <= tolerance,
        "Section has a noncircular cut or coarse hole. Check hole shape and --tolerance-mm.",
    )
    return [*center.tolist(), radius * 2], error + sag


def reconstruct(t, slice_mm, tolerance):
    signed, lo, hi, prism, euler = inspect(t)
    require(
        prism or slice_mm is not None,
        "STL is not a constant-section extrusion. Select --slice-mm for an approximate single section.",
    )
    z = (lo + hi) / 2 if slice_mm is None else slice_mm
    require(lo < z < hi, f"Choose --slice-mm strictly inside {lo:g} to {hi:g} mm")
    cut = section(t, z)
    thickness = hi - lo
    volume = abs(signed)
    difference = abs(cut.area * thickness - volume) / volume
    prism = prism and difference <= 1e-6 and euler == 2 - 2 * len(cut.interiors)
    require(
        prism or slice_mm is not None,
        "STL volume or topology differs from extrusion. Select --slice-mm for an approximation.",
    )
    require(len(cut.interiors) <= 96, "Over 96 through holes in this section")
    shell = sh.Polygon(cut.exterior).normalize()
    eps = min(1e-6, tolerance)
    outline = shell.simplify(eps)
    if len(outline.exterior.coords) > 513:
        outline = shell.simplify(tolerance)
    deviation = float(sh.hausdorff_distance(shell.boundary, outline.boundary))
    require(deviation <= tolerance + 1e-8, "Profile simplification exceeds tolerance")
    holes = []
    for ring in cut.interiors:
        hole, error = fit_hole(ring, tolerance, eps)
        x, y, d = hole
        center = sh.Point(x, y)
        require(
            outline.contains(center)
            and outline.boundary.distance(center) > d / 2
            and all(math.hypot(x - a, y - b) > (d + diam) / 2 for a, b, diam in holes),
            "Fitted holes intersect the boundary or one another",
        )
        holes.append(hole)
        deviation = max(deviation, error)
    rebuilt = (
        outline.area - sum(math.pi * (d / 2) ** 2 for x, y, d in holes)
    ) * thickness
    notes = [
        "STL is unitless. Confirm one known dimension and measure the reconstructed features before manufacturing."
    ]
    if not prism:
        notes.append(
            "Approximation only. This single section is repeated through the entire mesh height. Slopes, pockets, steps and other sections are not reproduced."
        )
    if holes:
        notes.append(
            "Interior rings were fitted as circular through holes. Verify their actual shape, diameters and locations."
        )
    if signed < 0:
        notes.append("STL winding is inward. The volume comparison uses its magnitude.")
    return {
        "outline_mm": [
            list(p) for p in sh.orient_polygons(outline).exterior.coords[:-1]
        ],
        "holes_mm": sorted(holes),
        "thickness_mm": thickness,
        "notes": notes,
        "method": "STL section",
        "slice_mm": z,
        "axis_range_mm": [lo, hi],
        "triangles": len(t),
        "constant_section": prism,
        "euler_characteristic": euler,
        "section_area_mm2": cut.area,
        "mesh_volume_mm3": volume,
        "section_volume_mm3": cut.area * thickness,
        "profile_volume_mm3": rebuilt,
        "volume_delta_percent": 100 * (rebuilt - volume) / volume,
        "section_fit_error_mm": deviation,
    }
