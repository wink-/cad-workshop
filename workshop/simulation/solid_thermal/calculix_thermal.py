"""Steady-state 3D thermal conduction-convection using Gmsh and CalculiX DC3D10."""

import math
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ...parts.catalog import require
from ..structural import calculix as structural_solver
from ..structural import mesh_to_inp
from ..structural.mesh_to_inp import EDGES, Mesh, check, surface

# CalculiX C3D10 / DC3D10 1-based tetrahedral face numbering:
#   F1: corners (1, 2, 3), midsides (5, 6, 7) -> 0-based (0, 1, 2, 4, 5, 6)
#   F2: corners (1, 4, 2), midsides (8, 9, 5) -> 0-based (0, 3, 1, 7, 8, 4)
#   F3: corners (2, 4, 3), midsides (9, 10, 6) -> 0-based (1, 3, 2, 8, 9, 5)
#   F4: corners (3, 4, 1), midsides (10, 8, 7) -> 0-based (2, 3, 0, 9, 7, 6)
CORNER_FACES = ((0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0))
FULL_FACES = np.array(
    [
        [0, 1, 2, 4, 5, 6],
        [0, 3, 1, 7, 8, 4],
        [1, 3, 2, 8, 9, 5],
        [2, 3, 0, 9, 7, 6],
    ]
)


def _gauss_grad():
    """Shape-function derivatives wrt (L1, L2, L3) at the 4 DC3D10 integration points."""
    b = (5.0 - math.sqrt(5.0)) / 20.0
    table = np.zeros((4, 3, 10))
    for g in range(4):
        coords = [b, b, b, b]
        coords[g] = 1.0 - 3.0 * b
        d_bary = np.zeros((10, 4))
        for i in range(4):
            d_bary[i, i] = 4.0 * coords[i] - 1.0
        for idx, (a, c) in enumerate(EDGES, 4):
            d_bary[idx, a] = 4.0 * coords[c]
            d_bary[idx, c] = 4.0 * coords[a]
        for r in range(3):
            table[g, r, :] = d_bary[:, r + 1] - d_bary[:, 0]
    return table


_DN_DXI = _gauss_grad()


@dataclass
class Solution:
    grid: Mesh
    temperature: np.ndarray
    heat: np.ndarray
    hot_weights: np.ndarray
    heated_nodes: np.ndarray
    film_tris: np.ndarray
    flux: np.ndarray
    summary: dict


def hot_weights(grid, case):
    """Consistent quadratic triangle nodal weights over the heated X-min face."""
    lo = np.asarray(case["bounds"], dtype=float)[0]
    triangles = grid.cells[:, FULL_FACES].reshape(-1, 6)
    left, area = surface(triangles, grid.points, lo[0])
    weights = np.zeros(len(grid.points))
    np.add.at(weights, left[:, 3:], area[:, None] / (3.0 * area.sum()))
    check(abs(weights.sum() - 1.0) < 1e-10, "Hot-face heat weights are not normalized")
    centroid = np.average(grid.points[left[:, :3]].mean(axis=1), axis=0, weights=area)
    check(
        np.allclose(weights @ grid.points, centroid, atol=1e-6, rtol=0),
        "Hot-face heat load centroid mismatch",
    )
    return weights, left


def convection_faces(grid, case):
    """Extract exterior boundary faces (1-based elem_id, face_num) excluding X-min."""
    faces_sorted = np.sort(grid.cells[:, CORNER_FACES], axis=2).reshape(-1, 3)
    _, first, counts = np.unique(
        faces_sorted, axis=0, return_index=True, return_counts=True
    )
    require(counts.max() <= 2, "A tetrahedral face is shared by more than two elements")
    boundary = np.sort(first[counts == 1])
    x_min = float(case["bounds"][0][0])
    cards = []
    tris = []
    for flat in boundary:
        elem_idx = int(flat // 4)
        face_idx = int(flat % 4)
        tri = grid.cells[elem_idx, FULL_FACES[face_idx]]
        if np.all(np.abs(grid.points[tri, 0] - x_min) < 1e-5):
            continue
        cards.append((elem_idx + 1, face_idx + 1))
        tris.append(tri)
    require(bool(tris), "No exposed convection faces found")
    film_tris = np.asarray(tris, dtype=int)
    a, b, c = grid.points[film_tris[:, :3]].transpose(1, 0, 2)
    areas = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2.0
    require(areas.min() > 1e-12, "Degenerate convection boundary triangle")
    return cards, film_tris


def deck(path, grid, case):
    """Write a unit-consistent (mm, W, K) steady-state CalculiX thermal deck."""
    conductivity_w_mmk = float(case["conductivity_w_mk"]) * 1e-3
    convection_w_mm2k = float(case["convection_w_m2k"]) * 1e-6
    heat_load_w = float(case["heat_load_w"])
    ambient_c = float(case["ambient_c"])
    weights, _ = hot_weights(grid, case)
    film_cards, _ = convection_faces(grid, case)
    with path.open("w", encoding="ascii", newline="\n") as output:
        output.write(
            "*HEADING\nCAD Workshop / steady-state solid thermal / mm W K\n*NODE,NSET=NALL\n"
        )
        for i, (x, y, z) in enumerate(grid.points, 1):
            output.write(f"{i},{x:.12g},{y:.12g},{z:.12g}\n")
        output.write("*ELEMENT,TYPE=DC3D10,ELSET=PART\n")
        for i, cell in enumerate(grid.cells + 1, 1):
            output.write(str(i) + "," + ",".join(map(str, cell)) + "\n")
        output.write(
            f"*MATERIAL,NAME=SOLID\n*CONDUCTIVITY\n{conductivity_w_mmk:.11g}\n"
        )
        output.write("*SOLID SECTION,ELSET=PART,MATERIAL=SOLID\n")
        output.write(
            f"*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,{ambient_c:.11g}\n"
        )
        output.write("*STEP\n*HEAT TRANSFER,STEADY STATE\n*CFLUX\n")
        for i in np.flatnonzero(weights):
            output.write(f"{i + 1},11,{weights[i] * heat_load_w:.11g}\n")
        output.write("*FILM\n")
        for elem_id, face_num in film_cards:
            output.write(
                f"{elem_id},F{face_num},{ambient_c:.11g},{convection_w_mm2k:.11g}\n"
            )
        output.write("*NODE PRINT,NSET=NALL\nNT,RFL\n*END STEP\n")


def read_dat(path, grid):
    """Parse NT temperatures and RFL nodal heat generation without relying on row order."""
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_size < 50000000,
        "Missing or oversized CalculiX result",
    )
    sections = {}
    active = None
    with path.open(encoding="ascii") as data:
        for line in data:
            words = line.split()
            if not words:
                continue
            if words[0] == "temperatures":
                active = "temperatures"
                require(active not in sections, "Expected a single thermal step")
                sections[active] = []
            elif words[0] == "heat" and (len(words) == 1 or words[1] == "generation"):
                active = "heat"
                require(active not in sections, "Expected a single thermal step")
                sections[active] = []
            elif words[0] in ("total", "S"):
                active = None
            elif active:
                sections[active].append(words)

    n_nodes = len(grid.points)

    def nodal(name):
        rows = sections.get(name, ())
        require(
            len(rows) == n_nodes and all(len(row) == 2 for row in rows),
            f"Expected {n_nodes} {name} records in CalculiX output",
        )
        table = np.asarray(rows, dtype=float)
        require(np.isfinite(table).all(), f"Nonfinite {name}")
        table = table[np.argsort(table[:, 0])]
        require(
            np.array_equal(table[:, 0], np.arange(1, n_nodes + 1)),
            f"Unexpected {name} node IDs",
        )
        return table[:, 1]

    return nodal("temperatures"), nodal("heat")


def element_flux(grid, temp, k_w_mk):
    """Conductive heat flux magnitude (W/m²) at the 4 DC3D10 integration points."""
    jac = np.transpose(
        grid.points[grid.cells[:, 1:4]] - grid.points[grid.cells[:, :1]], (0, 2, 1)
    )
    grad_xi = np.einsum("gij,ej->egi", _DN_DXI, temp[grid.cells])
    grad_x = np.swapaxes(
        np.linalg.solve(np.swapaxes(jac, 1, 2), np.swapaxes(grad_xi, 1, 2)), 1, 2
    )
    return (float(k_w_mk) * 1e3) * np.linalg.norm(grad_x, axis=2)


def evaluate(grid, case, temp, heat):
    """Validate solved temperatures, RFL residual, and 2% boundary convection energy balance."""
    n_nodes = len(grid.points)
    require(temp.shape == (n_nodes,) and np.isfinite(temp).all(), "Invalid nodal temperatures")
    require(heat.shape == (n_nodes,) and np.isfinite(heat).all(), "Invalid nodal heat flux")
    ambient = float(case["ambient_c"])
    heat_load = float(case["heat_load_w"])
    require(temp.min() >= ambient - 1e-6, "Solved temperature fell below ambient")
    require(
        abs(float(heat.sum())) <= heat_load * 0.02,
        "Nodal heat reactions do not balance",
    )
    weights, left = hot_weights(grid, case)
    _, film_tris = convection_faces(grid, case)
    a, b, c = grid.points[film_tris[:, :3]].transpose(1, 0, 2)
    tri_areas = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2.0
    t_face_mean = temp[film_tris[:, 3:]].mean(axis=1)
    sum_convected = float(
        (float(case["convection_w_m2k"]) * 1e-6)
        * np.sum(tri_areas * (t_face_mean - ambient))
    )
    require(
        abs(sum_convected - heat_load) <= heat_load * 0.02,
        "Convected surface heat fails energy balance within 2%",
    )
    jac = grid.points[grid.cells[:, 1:4]] - grid.points[grid.cells[:, :1]]
    volumes = np.linalg.det(jac) / 6.0
    elem_mean = -0.05 * temp[grid.cells[:, :4]].sum(axis=1) + 0.2 * temp[
        grid.cells[:, 4:]
    ].sum(axis=1)
    mean_temp_c = float(np.sum(volumes * elem_mean) / np.sum(volumes))
    flux = element_flux(grid, temp, case["conductivity_w_mk"])
    peak_temp_c = float(temp.max())
    min_temp_c = float(temp.min())
    hot_temp_c = float(weights @ temp)
    summary = {
        "nodes": int(n_nodes),
        "elements": int(len(grid.cells)),
        "volume_mm3": float(grid.volume),
        "min_mean_ratio": float(grid.quality),
        "hot_area_mm2": float(grid.areas[0]),
        "cold_area_mm2": float(grid.areas[1]),
        "convection_area_mm2": float(tri_areas.sum()),
        "peak_temp_c": peak_temp_c,
        "hot_face_temp_c": hot_temp_c,
        "min_temp_c": min_temp_c,
        "mean_temp_c": mean_temp_c,
        "peak_flux_w_m2": float(flux.max()),
        "convected_w": sum_convected,
        "energy_balance_error_pct": 100.0 * abs(sum_convected - heat_load) / heat_load,
        "reaction_sum_w": float(heat.sum()),
    }
    return Solution(
        grid,
        temp,
        heat,
        weights,
        np.unique(left),
        film_tris,
        flux,
        summary,
    )


def solve(output, case):
    """Mesh and solve both coarse and fine DC3D10 steady-state thermal models."""
    require(
        case["volume_mm3"] / case["fine_mm"] ** 3 < 4200
        and case["surface_mm2"] / case["fine_mm"] ** 2 < 9000,
        "Mesh request too large. Increase mesh_mm or reduce refinement.",
    )
    levels = []
    with TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        gmsh = structural_solver.invoke("gmsh", ["-info"], work, version=True)
        ccx = structural_solver.invoke("ccx", ["-v"], work, version=True)
        shutil.copyfile(output / "shape.step", work / "shape.step")
        for name in ("coarse", "fine"):
            geo = name + ".geo"
            shutil.copyfile(output / geo, work / geo)
            structural_solver.invoke(
                "gmsh", ["-3", geo, "-o", name + ".msh", "-v", "3", "-nt", "1"], work
            )
            grid = mesh_to_inp.mesh(work / (name + ".msh"), case)
            target = work / (name + ".inp")
            deck(target, grid, case)
            structural_solver.invoke("ccx", [name], work)
            level = evaluate(grid, case, *read_dat(work / (name + ".dat"), grid))
            levels.append(level)
            shutil.copyfile(target, output / target.name)
    require(
        len(levels[1].grid.cells) > len(levels[0].grid.cells),
        "Requested refinement did not add elements. Decrease mesh_mm.",
    )
    return f"CalculiX {ccx} / Gmsh {gmsh} / DC3D10", levels
