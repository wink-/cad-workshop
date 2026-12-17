"""One linear static load case, independently checked by force and moment balance."""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

import numpy as np

from ...parts.catalog import require
from .. import tools
from .mesh_to_inp import Mesh, deck, mesh


def gmsh_text(size, curvature):
    # Preserve affine tets for exact quadratic face loads and constant Jacobians.
    return f"""SetFactory("OpenCASCADE");
Geometry.OCCTargetUnit = "MM";
v() = ShapeFromFile("shape.step");
Mesh.MeshSizeMax = {size:.12g};
Mesh.MeshSizeMin = {size * 0.2:.12g};
Mesh.MeshSizeFromCurvature = {curvature};
Mesh.MeshSizeExtendFromBoundary = 0;
Mesh.ElementOrder = 2;
Mesh.SecondOrderLinear = 1;
Mesh.Optimize = 1;
Mesh.OptimizeNetgen = 1;
Mesh.MshFileVersion = 2.2;
Mesh.Binary = 0;
Mesh.MaxNumThreads3D = 1;
General.NumThreads = 1;
Physical Volume(1) = Volume{{:}};
"""


def invoke(executable, args, folder, *, version=False):
    name = executable
    prefix = tools.command(executable)
    env = dict(
        os.environ,
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        CCX_NPROC_RESULTS="1",
        CCX_NPROC_EQUATION_SOLVER="1",
        LC_NUMERIC="C",
    )
    with TemporaryFile(dir=folder) as log:
        try:
            done = subprocess.run(
                [*prefix, *args],
                env=env,
                cwd=folder,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=15 if version else 150,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(
                f"Could not complete {name} within the native solver limits"
            ) from exc
        log.seek(0)
        text = log.read(128000).decode("utf8", "replace")
    if version:
        # ccx -v prints the version and can exit with status 201.
        pattern = (
            r"(?im)^\s*Version\s*:\s*(\d+\.\d+(?:\.\d+)?)"
            if name == "gmsh"
            else r"(?i)version +([0-9]+\.[0-9.]+)"
        )
        match = re.search(pattern, text)
        if match is None and done.returncode != 0 and not text.strip():
            raise ValueError(
                f"Cannot identify the {name} version (exit status {done.returncode}); "
                f"verify the native installation or set CAD_{name.upper()}."
            )
        require(match is not None, f"Cannot identify the {name} version")
        if name == "gmsh":
            require(
                re.search(r"(?im)^Build options\s*:[^\n]*\bNetgen\b", text)
                and re.search(r"(?im)^Build options\s*:[^\n]*\bOpenCASCADE\b", text),
                "Use a Gmsh build with Netgen and OpenCASCADE support. Check gmsh -info or set CAD_GMSH.",
            )
        return match.group(1)
    require(
        done.returncode == 0 and "*ERROR" not in text,
        f"{name} failed. Check the solver installation, geometry and mesh size.",
    )
    if name == "ccx":
        require(
            "Job finished" in text and "*WARNING" not in text,
            "CalculiX did not finish cleanly",
        )
    else:
        require("Error   " not in text, "Gmsh reported an error while meshing")


def load_vector(case):
    f = case["load_n"]
    return np.array([0.0, 0.0, -f] if case["direction"] == "-z" else [f, 0.0, 0.0])


def locations(grid):
    """Four C3D10 integration points, following CalculiX corner order."""
    b = (5 - np.sqrt(5)) / 20
    weights = np.full((4, 4), b) + np.eye(4) * (1 - 4 * b)
    return np.einsum("ij,njk->nik", weights, grid.points[grid.cells[:, :4]])


def mises(values):
    x, y, z, xy, xz, yz = np.moveaxis(values, -1, 0)
    return np.sqrt(
        0.5 * ((x - y) ** 2 + (x - z) ** 2 + (y - z) ** 2) + 3 * (xy**2 + xz**2 + yz**2)
    )


def read_dat(path, grid):
    """Parse node IDs and element integration points, never relying on row order."""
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
            if words[0] in ("displacements", "forces", "stresses"):
                active = words[0]
                require(active not in sections, "Expected a single static step")
                sections[active] = []
            elif active:
                sections[active].append(words)

    def values(name, n, width):
        rows = sections.get(name, ())
        require(
            len(rows) == n and all(len(row) == width for row in rows),
            f"Expected {n} {name} records in CalculiX output",
        )
        table = np.asarray(rows, dtype=float)
        require(np.isfinite(table).all(), f"Nonfinite {name}")
        return table

    def nodal(name, ids):
        table = values(name, len(ids), 4)
        table = table[np.argsort(table[:, 0])]
        require(np.array_equal(table[:, 0], ids + 1), f"Unexpected {name} node IDs")
        return table[:, 1:]

    u = nodal("displacements", np.arange(len(grid.points)))
    reaction = nodal("forces", grid.fixed)
    n = len(grid.cells)
    stress = values("stresses", 4 * n, 8)
    stress = stress[np.lexsort((stress[:, 1], stress[:, 0]))]
    require(
        np.array_equal(stress[:, 0], np.repeat(np.arange(1, n + 1), 4))
        and np.array_equal(stress[:, 1], np.tile(np.arange(1, 5), n)),
        "Unexpected element or integration point IDs",
    )
    return u, reaction, stress[:, 2:].reshape(n, 4, 6)


@dataclass
class Solution:
    grid: Mesh
    displacement: np.ndarray
    reactions: np.ndarray
    stress: np.ndarray
    summary: dict


def evaluate(grid, case, u, reaction, stress):
    applied = load_vector(case)
    force = case["load_n"]
    support = grid.points[grid.fixed]
    origin = support.mean(axis=0)
    lever = grid.weights @ grid.points - origin
    reaction_sum = reaction.sum(axis=0)
    residual = np.linalg.norm(reaction_sum + applied)
    torque = np.cross(support - origin, reaction).sum(axis=0)
    moment = np.linalg.norm(torque + np.cross(lever, applied))
    tip = float((grid.weights @ u) @ (applied / force))
    vm = mises(stress)
    require(residual <= force * 1e-4, "Nodal reactions fail force equilibrium")
    require(
        moment <= np.linalg.norm(lever) * force * 2e-4,
        "Support reactions fail moment equilibrium",
    )
    require(abs(u[grid.fixed]).max() < 1e-9, "Clamped nodes moved")
    require(tip > 0 and vm.max() > 0, "Expected positive compliance and nonzero stress")
    summary = {
        "nodes": len(grid.points),
        "elements": len(grid.cells),
        "volume_mm3": grid.volume,
        "min_mean_ratio": grid.quality,
        "fixed_area_mm2": float(grid.areas[0]),
        "loaded_area_mm2": float(grid.areas[1]),
        "tip_displacement_mm": tip,
        "max_displacement_mm": float(np.linalg.norm(u, axis=1).max()),
        "peak_stress_mpa": float(vm.max()),
        "reaction_n": float(reaction_sum @ (-applied / force)),
        "force_residual_n": float(residual),
        "moment_residual_n_mm": float(moment),
    }
    return Solution(grid, u, reaction, stress, summary)


def solve(output, case):
    require(
        case["volume_mm3"] / case["fine_mm"] ** 3 < 4200
        and case["surface_mm2"] / case["fine_mm"] ** 2 < 9000,
        "Mesh request too large. Increase mesh_mm or reduce refinement.",
    )
    levels = []
    with TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        gmsh = invoke("gmsh", ["-info"], work, version=True)
        ccx = invoke("ccx", ["-v"], work, version=True)
        shutil.copyfile(output / "shape.step", work / "shape.step")
        for name in ("coarse", "fine"):
            geo = name + ".geo"
            shutil.copyfile(output / geo, work / geo)
            invoke(
                "gmsh", ["-3", geo, "-o", name + ".msh", "-v", "3", "-nt", "1"], work
            )
            grid = mesh(work / (name + ".msh"), case)
            target = work / (name + ".inp")
            deck(target, grid, case)
            invoke("ccx", [name], work)
            level = evaluate(grid, case, *read_dat(work / (name + ".dat"), grid))
            levels.append(level)
            shutil.copyfile(target, output / target.name)
    require(
        len(levels[1].grid.cells) > len(levels[0].grid.cells),
        "Requested refinement did not add elements. Decrease mesh_mm.",
    )
    return f"CalculiX {ccx} / Gmsh {gmsh} / C3D10", levels
