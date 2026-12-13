"""Generate a structured Elmer quadrilateral mesh and read its scalar ASCII solution."""

import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ...parts.catalog import require

KELVIN = 273.15
# A 100 mm tall strip has adiabatic horizontal faces. Each layer has four cells
# across its thickness, with nodes exactly on the material interfaces.
ROWS = 3
SPACING_MM = 50
CELLS = 4


def _save(path, text):
    path.write_text(text + "\n", encoding="ascii", newline="\n")


def _sif(layers, settings):
    bodies = []
    materials = []
    for i, layer in enumerate(layers, 1):
        bodies.append(f"Body {i}\n  Equation = 1\n  Material = {i}\nEnd")
        materials.append(f"Material {i}\n  Heat Conductivity = {layer.k:.15g}\nEnd")
    return (
        """Header
  CHECK KEYWORDS Warn
  Mesh DB "." "mesh"
End

Simulation
  Coordinate System = Cartesian 2D
  Simulation Type = Steady state
  Steady State Max Iterations = 1
  Output Intervals = 1
  Output File = "wall.result"
End

Equation 1
  Active Solvers(1) = 1
End
Solver 1
  Equation = Heat Equation
  Procedure = "HeatSolve" "HeatSolver"
  Variable = Temperature
  Variable DOFs = 1
  Linear System Solver = Direct
  Optimize Bandwidth = Logical False
  Linear System Direct Method = Banded
  Nonlinear System Max Iterations = 1
  Steady State Convergence Tolerance = 1.0e-9
End

"""
        + "\n".join(bodies + materials)
        + f"""

Boundary Condition 1
  Target Boundaries(1) = 1
  Heat Transfer Coefficient = {settings.inside_film_w_m2k:.15g}
  External Temperature = {settings.inside_air_c + KELVIN:.15g}
End
Boundary Condition 2
  Target Boundaries(1) = 2
  Heat Transfer Coefficient = {settings.outside_film_w_m2k:.15g}
  External Temperature = {settings.outside_air_c + KELVIN:.15g}
End"""
    )


def write(folder, layers, settings):
    folder.mkdir()
    mesh = folder / "mesh"
    mesh.mkdir()
    _save(folder / "wall.sif", _sif(layers, settings))
    xs = [0.0]
    for layer in layers:
        x0 = xs[-1]
        xs.extend(x0 + layer.depth * i / CELLS for i in range(1, CELLS + 1))
    nodes = []
    for y in range(ROWS):
        for x in xs:
            nodes.append(f"{len(nodes) + 1} -1 {x:.16g} {y * SPACING_MM / 1000:.4f} 0")
    _save(mesh / "mesh.nodes", "\n".join(nodes))

    elements = []
    edges = []
    cols = len(xs)
    for j in range(ROWS - 1):
        for i in range(cols - 1):
            n = j * cols + i + 1
            corners = (n, n + 1, n + cols + 1, n + cols)
            cell = len(elements) + 1
            elements.append(
                f"{cell} {1 + i // CELLS} 404 " + " ".join(map(str, corners))
            )
            # Counterclockwise edges. Boundary 3 has natural zero flux.
            tags = (
                3 if j == 0 else 0,
                2 if i == cols - 2 else 0,
                3 if j == ROWS - 2 else 0,
                1 if i == 0 else 0,
            )
            for k, tag in enumerate(tags):
                if tag:
                    edges.append(
                        f"{len(edges) + 1} {tag} {cell} 0 202 {corners[k]} {corners[(k + 1) % 4]}"
                    )
    _save(mesh / "mesh.elements", "\n".join(elements))
    _save(mesh / "mesh.boundary", "\n".join(edges))
    _save(
        mesh / "mesh.header",
        f"{len(nodes)} {len(elements)} {len(edges)}\n2\n202 {len(edges)}\n404 {len(elements)}",
    )
    return xs


def executable():
    location = os.environ.get("CAD_ELMER_SOLVER") or shutil.which("ElmerSolver")
    path = Path(location or "").expanduser()
    require(
        path.is_absolute() and path.is_file() and os.access(path, os.X_OK),
        "Install ElmerSolver on PATH or set CAD_ELMER_SOLVER to its absolute executable path",
    )
    return path


def _read(path, n):
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_size <= 65536,
        "Elmer did not produce the expected small nodal result",
    )
    lines = [
        line.strip()
        for line in path.read_text(encoding="ascii").splitlines()
        if line.strip()
    ]
    require(
        lines
        and lines[0] == "ASCII 3"
        and any(re.fullmatch(rf"Number Of Nodes:\s*{n}", line) for line in lines),
        "Unexpected Elmer ASCII result or mesh size",
    )
    # Optimize Bandwidth is disabled in the deck. Require an identity permutation,
    # so nodal comparisons cannot silently compare the wrong physical locations.
    blocks = [i for i, line in enumerate(lines) if line.lower() == "temperature"]
    require(
        len(blocks) == 1 and len(lines) == blocks[0] + 2 + 2 * n,
        "Expected one complete steady temperature field",
    )
    start = blocks[0] + 1
    require(
        lines[start].split() == ["Perm:", str(n), str(n)]
        and all(lines[start + i].split() == [str(i), str(i)] for i in range(1, n + 1)),
        "Unexpected Elmer temperature node numbering",
    )
    temps = [float(v.replace("D", "E")) - KELVIN for v in lines[-n:]]
    require(all(math.isfinite(t) for t in temps), "Non-finite Elmer temperature")
    return temps


def solve(folder, columns):
    program = executable()
    # Only our constant solver deck and numeric mesh enter this working directory.
    # Keep solver logs, timestamps and any temporary MPI files out of the report.
    with TemporaryDirectory(dir=folder.parent) as tmp:
        case = Path(tmp) / "case"
        shutil.copytree(folder, case)
        try:
            proc = subprocess.run(
                [str(program), "wall.sif"],
                cwd=case,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=45,
                check=False,
                env={**os.environ, "OMP_NUM_THREADS": "1", "LC_ALL": "C"},
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(
                "ElmerSolver could not start or exceeded the 45 second limit"
            ) from exc
        log = proc.stdout.decode("utf8", "replace")
        version = re.search(r"ELMER SOLVER\s*\(v\s*([0-9.]+)", log, re.IGNORECASE)
        require(
            proc.returncode == 0
            and version
            and "ALL DONE" in log
            and "ERROR::" not in log
            and "FATAL" not in log,
            "ElmerSolver failed. Check that the installed Elmer heat solver and its libraries work.",
        )
        return version.group(1), _read(case / "mesh" / "wall.result", columns * ROWS)
