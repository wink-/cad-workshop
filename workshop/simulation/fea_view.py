"""Package native static results and true tetrahedral adjacency in one offline viewer."""

import json
from base64 import b64encode
from pathlib import Path

import numpy as np

from ..parts.catalog import require

# CalculiX C3D10 corner / midside ordering, zero based in this module.
_EDGES = ((0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3))
_FACES = ((1, 2, 3), (0, 3, 2), (0, 1, 3), (0, 2, 1))


def _layout(order):
    if order == 4:
        return _FACES
    return tuple(
        face
        + tuple(
            4 + _EDGES.index(tuple(sorted(edge)))
            for edge in zip(face, face[1:] + face[:1])
        )
        for face in _FACES
    )


def _neighbors(cells):
    """Adjacent tetrahedron across each face. -1 identifies a free surface."""
    if cells.shape[1] == 10:
        edge = np.sort(cells[:, _EDGES], axis=2).reshape(-1, 2)
        _, first, group = np.unique(
            edge, axis=0, return_index=True, return_inverse=True
        )
        mid = cells[:, 4:].ravel()
        require(
            np.array_equal(mid, mid[first][group]), "Inconsistent C3D10 midside nodes"
        )
    faces = np.sort(cells[:, _FACES], axis=2).reshape(-1, 3)
    _, group, counts = np.unique(faces, axis=0, return_inverse=True, return_counts=True)
    require(counts.max() <= 2, "A tetrahedral face is shared by more than two elements")
    order = np.argsort(group)
    pairs = order[counts[group[order]] == 2].reshape(-1, 2)
    result = np.full(len(faces), -1, dtype="<i4")
    result[pairs] = pairs[:, ::-1] // 4
    return result


def _values(values, label, shape):
    a = np.asarray(values)
    require(
        a.shape == shape and a.dtype.kind in "fiu" and np.isfinite(a).all(),
        f"Expected finite {label} of shape {shape}",
    )
    return a.astype("<f8", copy=False)


def _indices(values, size, label):
    ids = np.asarray(values)
    require(
        ids.dtype.kind in "iu" and ids.size and ids.min() >= 0 and ids.max() < size,
        f"Invalid {label} indices for {size} nodes",
    )
    return ids.astype("<i4", copy=False)


def _packed(values):
    return b64encode(values.tobytes()).decode("ascii")


def html(job, result):
    """Return a self-contained HTML file. No source paths or executable user input."""
    points = _values(job["points"], "node coordinates", (len(job["points"]), 3))
    cells = _indices(job["cells"], len(points), "element")
    require(
        cells.ndim == 2 and cells.shape[1] in (4, 10),
        "Expected C3D4 or C3D10 tetrahedral elements",
    )
    require(
        np.all(np.diff(np.sort(cells, axis=1), axis=1) > 0),
        "A tetrahedron repeats a node",
    )
    require(len(np.unique(cells)) == len(points), "Result mesh contains unused nodes")
    require(
        len(np.unique(np.sort(cells[:, :4], axis=1), axis=0)) == len(cells),
        "Result mesh contains duplicate tetrahedra",
    )
    corners = points[cells[:, :4]]
    require(
        (np.abs(np.linalg.det(corners[:, 1:] - corners[:, :1])) > 0).all(),
        "Collapsed tetrahedral corners in result mesh",
    )
    disp = _values(result["displacement"], "nodal displacements", points.shape)
    stress = _values(result["stress"], "element von Mises stresses", (len(cells),))
    require(stress.min() >= 0, "Von Mises stress must be nonnegative")
    force = _values(job["load"], "total applied force", (3,))
    data = {
        "name": str(job.get("name", "Structural study")),
        "engine": str(result.get("engine", "CalculiX")),
        "order": cells.shape[1],
        "layout": _layout(cells.shape[1]),
        "points": _packed(points),
        "cells": _packed(cells),
        "neighbors": _packed(_neighbors(cells)),
        "displacement": _packed(disp),
        "stress": _packed(stress),
        "load": force.tolist(),
    }
    if "ip" in result:
        sample = _indices(
            result["ip"], 4 if cells.shape[1] == 10 else 1, "integration point"
        )
        require(
            sample.shape == (len(cells),), "Expected one sampling index per element"
        )
        data["ip"] = _packed(sample)
    for field in ("loaded", "fixed"):
        ids = _indices(job[field], len(points), field)
        require(
            ids.ndim == 1 and len(np.unique(ids)) == len(ids),
            f"Expected distinct {field} nodes",
        )
        data[field] = _packed(ids)
    # JSON lives in a non-executable script element. Avoid raw HTML end tags
    # there even for titles copied from arbitrary CAD metadata.
    payload = json.dumps(
        data, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    )
    payload = (
        payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    )
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    summary = (
        f"{len(points):,} nodes · {len(cells):,} elements · "
        f"Peak displacement {np.hypot.reduce(disp, axis=1).max():.6g} mm · "
        f"Peak von Mises {stress.max():.6g} MPa"
    )
    return (
        template.replace("@SUMMARY@", summary).replace("@DATA@", payload).encode("utf8")
    )
