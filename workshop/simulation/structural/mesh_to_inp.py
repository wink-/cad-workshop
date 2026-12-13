"""Standalone Gmsh 2.2 ASCII to CalculiX C3D10 bridge. Run with Python + NumPy.

Use 'python mesh_to_inp.py fine' beside fine.msh and mesh_case.json.
The deck numbers both nodes and elements consecutively starting at one.
"""

import json
import sys
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import numpy as np

# Six C3D10 edges and all four boundary triangle node maps, indexed from zero.
EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))
FACES = np.array(
    [[0, 1, 2, 4, 5, 6], [0, 1, 3, 4, 8, 7], [0, 2, 3, 6, 9, 7], [1, 2, 3, 5, 9, 8]]
)
MAX_NODES = 90000
MAX_ELEMENTS = 45000


def check(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass
class Mesh:
    points: np.ndarray
    cells: np.ndarray
    fixed: np.ndarray
    weights: np.ndarray
    volume: float
    areas: list
    quality: float


def section(content, key, limit):
    i = content.index("$" + key)
    count = int(content[i + 1])
    check(0 < count <= limit, f"{key} count {count} outside 1–{limit}. Adjust mesh_mm.")
    check(content[i + 2 + count] == "$End" + key, "Truncated Gmsh section")
    return content[i + 2 : i + 2 + count]


def read_mesh(path):
    check(
        path.is_file() and not path.is_symlink() and path.stat().st_size < 32000000,
        "Missing or oversized Gmsh mesh",
    )
    lines = path.read_text(encoding="ascii").splitlines()
    check(
        lines[:3] == ["$MeshFormat", "2.2 0 8", "$EndMeshFormat"],
        "Expected Gmsh 2.2 ASCII",
    )
    try:
        nodes = section(lines, "Nodes", MAX_NODES)
        index = {}
        points = []
        for row in nodes:
            uid, x, y, z = row.split()
            check(
                uid.isdecimal() and int(uid) > 0 and uid not in index,
                "Invalid or repeated mesh node ID",
            )
            index[uid] = len(index)
            points.append([float(x), float(y), float(z)])
        cells = []
        seen = set()
        for row in section(lines, "Elements", MAX_ELEMENTS):
            tokens = row.split()
            uid = int(tokens[0])
            check(uid > 0 and uid not in seen, "Invalid or repeated element ID")
            seen.add(uid)
            check(
                tokens[1] == "11"
                and len(tokens) == 13 + int(tokens[2])
                and len(tokens) >= 13
                and len(set(tokens[-10:])) == 10,
                "Only ten-node tetrahedra are supported",
            )
            cells.append([index[i] for i in tokens[-10:]])
    except (IndexError, KeyError) as exc:
        raise ValueError("Malformed or disconnected Gmsh mesh") from exc
    xyz = np.asarray(points)
    tet = np.asarray(cells)
    # Gmsh's 9th and 10th nodes lie on opposite edges to the CCX ordering.
    tet[:, [8, 9]] = tet[:, [9, 8]]
    check(
        np.isfinite(xyz).all() and len(np.unique(tet)) == len(xyz),
        "Invalid or unused mesh nodes",
    )
    for k, (i, j) in enumerate(EDGES, 4):
        mid = (xyz[tet[:, i]] + xyz[tet[:, j]]) / 2
        check(
            np.allclose(xyz[tet[:, k]], mid, atol=1e-6, rtol=0),
            "Unexpected C3D10 midside nodes",
        )
    return xyz, tet


def surface(triangles, xyz, x):
    hit = np.all(np.abs(xyz[triangles, 0] - x) < 1e-5, axis=1)
    face = triangles[hit]
    check(len(face) > 0, "Missing planar X end face. Rotate or remesh the part.")
    a, b, c = xyz[face[:, :3]].transpose(1, 0, 2)
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
    check(area.min() > 1e-12, "Degenerate end-face triangle")
    return face, area


def mesh(path, case):
    xyz, tet = read_mesh(path)
    jac = xyz[tet[:, 1:4]] - xyz[tet[:, :1]]
    volumes = np.linalg.det(jac) / 6
    check(volumes.min() > 1e-12, "Inverted or degenerate tetrahedron")
    vol = float(volumes.sum())
    check(
        abs(vol / case["volume_mm3"] - 1) < 0.02,
        "Mesh volume differs from STEP by 2% or more",
    )
    edge_square = sum(
        ((xyz[tet[:, i]] - xyz[tet[:, j]]) ** 2).sum(axis=1)
        for i, j in combinations(range(4), 2)
    )
    quality = float((12 * (3 * volumes) ** (2 / 3) / edge_square).min())
    check(quality > 0.02, "Poor tetrahedron quality. Change the mesh size.")
    lo, hi = np.asarray(case["bounds"])
    check(
        np.max(abs(xyz.min(axis=0) - lo) / (hi - lo)) < 0.02
        and np.max(abs(xyz.max(axis=0) - hi) / (hi - lo)) < 0.02,
        "Mesh extents differ from source",
    )
    triangles = tet[:, FACES].reshape(-1, 6)
    left, s = surface(triangles, xyz, lo[0])
    right, t = surface(triangles, xyz, hi[0])
    areas = [float(s.sum()), float(t.sum())]
    check(
        all(
            abs(a / b - 1) < 0.02 for a, b in zip(areas, case["areas_mm2"], strict=True)
        ),
        "Mesh end areas differ from STEP by 2% or more",
    )
    # Integrating the quadratic basis over a straight triangle gives A/3
    # at each midside node, and zero at its corners, for uniform traction.
    weights = np.zeros(len(xyz))
    np.add.at(weights, right[:, 3:], t[:, None] / (3 * t.sum()))
    check(abs(weights.sum() - 1) < 1e-10, "End-force weights are not normalized")
    centroid = np.average(xyz[right[:, :3]].mean(axis=1), axis=0, weights=t)
    check(
        np.allclose(weights @ xyz, centroid, atol=1e-6, rtol=0),
        "Nodal force line of action misses the end-face centroid",
    )
    return Mesh(xyz, tet, np.unique(left), weights, vol, areas, quality)


def deck(path, grid, case):
    axis = 3 if case["direction"] == "-z" else 1
    force = float(case["load_n"]) * (-1 if axis == 3 else 1)
    young = float(case["young_mpa"])
    poisson = float(case["poisson_ratio"])
    with path.open("w", encoding="ascii", newline="\n") as output:
        output.write(
            "*HEADING\nCAD Workshop / linear elastic cantilever / mm N MPa\n*NODE,NSET=NALL\n"
        )
        for i, (x, y, z) in enumerate(grid.points, 1):
            output.write(f"{i},{x:.12g},{y:.12g},{z:.12g}\n")
        output.write("*ELEMENT,TYPE=C3D10,ELSET=PART\n")
        for i, cell in enumerate(grid.cells + 1, 1):
            output.write(str(i) + "," + ",".join(map(str, cell)) + "\n")
        output.write("*NSET,NSET=FIXED\n")
        for i in grid.fixed:
            output.write(f"{i + 1}\n")
        output.write(f"*MATERIAL,NAME=SOLID\n*ELASTIC\n{young:.11g},{poisson:.11g}\n")
        output.write(
            "*SOLID SECTION,ELSET=PART,MATERIAL=SOLID\n*BOUNDARY\nFIXED,1,3\n*STEP\n*STATIC\n*CLOAD\n"
        )
        for i in np.flatnonzero(grid.weights):
            output.write(f"{i + 1},{axis},{grid.weights[i] * force:.11g}\n")
        output.write(
            "*NODE PRINT,NSET=NALL\nU\n*NODE PRINT,NSET=FIXED\nRF\n*EL PRINT,ELSET=PART\nS\n*END STEP\n"
        )


if __name__ == "__main__":
    check(
        len(sys.argv) == 2 and sys.argv[1] in ("fine", "coarse"),
        "Specify coarse or fine",
    )
    stem = sys.argv[1]
    data = json.loads(Path("mesh_case.json").read_text(encoding="utf8"))
    grid = mesh(Path(stem + ".msh"), data)
    deck(Path(stem + ".inp"), grid, data)
