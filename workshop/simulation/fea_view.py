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


def _mesh_data(job):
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
    return points, cells


def _render(data, summary):
    # JSON lives in a non-executable script element. Avoid raw HTML end tags
    # there even for titles copied from arbitrary CAD metadata.
    payload = json.dumps(
        data, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    )
    payload = (
        payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    )
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    return (
        template.replace("@SUMMARY@", summary).replace("@DATA@", payload).encode("utf8")
    )


def html(job, result):
    """Return a self-contained HTML file. No source paths or executable user input."""
    points, cells = _mesh_data(job)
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
    summary = (
        f"{len(points):,} nodes · {len(cells):,} elements · "
        f"Peak displacement {np.hypot.reduce(disp, axis=1).max():.6g} mm · "
        f"Peak von Mises {stress.max():.6g} MPa"
    )
    return _render(data, summary)


def thermal_html(job, result):
    """Return a self-contained HTML file for nodal temperatures and optional element heat flux."""
    points, cells = _mesh_data(job)
    temperature = _values(result["temperature"], "nodal temperatures", (len(points),))
    has_flux = "heat_flux" in result and result["heat_flux"] is not None
    if has_flux:
        flux = _values(result["heat_flux"], "element heat flux", (len(cells),))
        require(flux.min() >= 0, "Heat flux magnitude must be nonnegative")
    else:
        flux = np.zeros(len(cells), dtype="<f8")
    unit = str(result.get("unit", "C"))
    require(unit in ("C", "K"), "Expected temperature unit C or K")
    if "load" in job:
        load = _values(job["load"], "applied heat vector", (3,))
    else:
        q = float(job.get("heat_load_w", 0.0))
        require(np.isfinite(q), "Expected finite heat_load_w")
        load = np.array([q, 0.0, 0.0], dtype="<f8")
    data = {
        "name": str(job.get("name", "Solid thermal study")),
        "engine": str(result.get("engine", "CalculiX")),
        "field": "temperature",
        "unit": unit,
        "has_flux": has_flux,
        "order": cells.shape[1],
        "layout": _layout(cells.shape[1]),
        "points": _packed(points),
        "cells": _packed(cells),
        "neighbors": _packed(_neighbors(cells)),
        "displacement": _packed(np.zeros(points.shape, dtype="<f8")),
        "temperature": _packed(temperature),
        "stress": _packed(flux),
        "load": load.tolist(),
    }
    if "flux_unit" in result:
        data["flux_unit"] = str(result["flux_unit"])
    if "ambient_c" in result:
        ambient = float(result["ambient_c"])
        require(np.isfinite(ambient), "Expected finite ambient_c")
        data["ambient_c"] = ambient
    if "heat_load_w" in result:
        heat_load = float(result["heat_load_w"])
        require(np.isfinite(heat_load), "Expected finite heat_load_w")
        data["heat_load_w"] = heat_load
    if "ip" in result:
        sample = _indices(
            result["ip"], 4 if cells.shape[1] == 10 else 1, "integration point"
        )
        require(
            sample.shape == (len(cells),), "Expected one sampling index per element"
        )
        data["ip"] = _packed(sample)
    for field in ("loaded", "fixed"):
        raw = job.get(field, [])
        if len(raw) == 0:
            ids = np.empty(0, dtype="<i4")
        else:
            ids = _indices(raw, len(points), field)
            require(
                ids.ndim == 1 and len(np.unique(ids)) == len(ids),
                f"Expected distinct {field} nodes",
            )
        data[field] = _packed(ids)
    summary = (
        f"{len(points):,} nodes · {len(cells):,} elements · "
        f"Temperature {temperature.min():.6g} to {temperature.max():.6g} °{unit}"
    )
    return _render(data, summary)
