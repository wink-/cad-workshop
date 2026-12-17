"""Independent checks of the beam formula, load transfer and CalculiX results."""

import csv
import itertools
import json
import math
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import numpy as np

from workshop import core, simulation
from workshop.simulation import structural, tools
from workshop.simulation.structural import calculix as solver
from workshop.simulation.structural import mesh_to_inp as bridge


def cube(path):
    """Six positive ten-node tetrahedra sharing midsides in a 1 mm cube."""
    points = [tuple((bits >> k) & 1 for k in range(3)) for bits in range(8)]
    cells = []
    # Gmsh orders edges 34 before 24, opposite to CalculiX.
    edges = ((0, 1), (1, 2), (2, 0), (0, 3), (2, 3), (1, 3))
    for i, j, k in itertools.permutations(range(3)):
        vertices = [0, 1 << i, 7 - (1 << k), 7]
        if (j - i) % 3 == 2:
            vertices[1], vertices[2] = vertices[2], vertices[1]
        for a, b in edges:
            u, v = points[vertices[a]], points[vertices[b]]
            mid = tuple((x + y) / 2 for x, y in zip(u, v, strict=True))
            if mid not in points:
                points.append(mid)
            vertices.append(points.index(mid))
        cells.append(vertices)
    lines = [
        "$MeshFormat",
        "2.2 0 8",
        "$EndMeshFormat",
        "$Nodes",
        str(len(points)),
        *(f"{i} {x} {y} {z}" for i, (x, y, z) in enumerate(points, 1)),
        "$EndNodes",
        "$Elements",
        str(len(cells)),
        *(
            f"{i} 11 2 1 1 " + " ".join(str(v + 1) for v in c)
            for i, c in enumerate(cells, 1)
        ),
        "$EndElements",
    ]
    path.write_text("\n".join(lines), encoding="ascii")
    return {"volume_mm3": 1, "areas_mm2": [1, 1], "bounds": [[0] * 3, [1] * 3]}


class StructuralTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="beam test ")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.config = core.read_toml(simulation.template("structural"))

    def beam(self):
        from build123d import Solid, export_step

        src = self.path / "input"
        src.mkdir()
        (src / "design.toml").write_text(
            'name = "beam"\nkind = "custom"\nunits = "mm"\n', encoding="ascii"
        )
        export_step(Solid.make_box(80, 10, 5), src / "model.step")
        return src

    def test_gross_section_and_decks_without_tools(self):
        src = self.beam()
        with patch.object(tools, "command", side_effect=AssertionError):
            result = structural.run(self.config, src, self.path)
        simulation.check_result(result)
        self.assertAlmostEqual(result["tip_displacement_mm"], 0.23744927536)
        self.assertAlmostEqual(result["peak_stress_mpa"], 19.2)
        self.assertEqual(result["reaction_n"], 10)
        ET.parse(self.path / "plot.svg")
        self.assertIn("Euler", result["engine"])
        self.assertEqual(
            (self.path / "shape.step").read_bytes(), (src / "model.step").read_bytes()
        )
        self.assertIn("Mesh.ElementOrder = 2", (self.path / "fine.geo").read_text())
        self.assertTrue((self.path / "mesh_to_inp.py").is_file())
        case = json.loads((self.path / "mesh_case.json").read_text())
        self.assertAlmostEqual(case["fine_mm"], 2.8)
        x, u, s = structural.results.beam(case | {"direction": "+x"})
        self.assertAlmostEqual(x[-1], 80)
        np.testing.assert_allclose(u, x * 0.2 / 69000)
        np.testing.assert_allclose(s, 0.2)

    def test_config_and_mesh_budget(self):
        for change in [
            {"material": "x\ny"},
            {"load_n": True},
            {"extra": "no"},
            {"yield_mpa": float("nan")},
            {"direction": "up"},
            {"refinement": 1},
            {"poisson_ratio": 0.5},
            {"young_mpa": 1},
            {"mesh_mm": 0},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                structural.settings(self.config | change)
        with self.assertRaisesRegex(ValueError, "Mesh request"):
            structural.run(
                self.config | {"mesh_mm": 0.01}, self.beam(), self.path, native=True
            )

    def test_warnings_and_curved_ends(self):
        from build123d import Solid, export_step

        src = self.beam()
        report = structural.run(self.config | {"load_n": 500}, src, self.path)
        message = " ".join(report["warnings"])
        self.assertIn("yield", message)
        self.assertIn("limit", message)
        self.assertIn("5%", message)
        export_step(Solid.make_cylinder(10, 4), src / "model.step")
        with self.assertRaisesRegex(ValueError, "flat faces"):
            structural.geometry(src / "model.step")

    def test_consistent_end_loads_and_element_order(self):
        file = self.path / "cube.msh"
        case = cube(file)
        grid = bridge.mesh(file, case)
        self.assertEqual(len(grid.fixed), 9)
        self.assertAlmostEqual(grid.volume, 1)
        np.testing.assert_allclose(grid.areas, [1, 1])
        np.testing.assert_allclose(grid.weights @ grid.points, [1, 0.5, 0.5])
        np.testing.assert_allclose(
            sorted(grid.weights[grid.weights > 0]), [1 / 6] * 4 + [1 / 3]
        )
        self.assertFalse(np.any(grid.weights[:8]))
        ip = solver.locations(grid)
        np.testing.assert_allclose(
            ip.mean(axis=1), grid.points[grid.cells[:, :4]].mean(axis=1)
        )
        self.assertEqual(ip.shape, (6, 4, 3))
        file_inp = self.path / "cube.inp"
        bridge.deck(file_inp, grid, self.config)
        loads = file_inp.read_text().split("*CLOAD\n")[1].split("*NODE")[0].splitlines()
        self.assertEqual({line.split(",")[1] for line in loads}, {"3"})
        self.assertAlmostEqual(sum(float(line.split(",")[2]) for line in loads), -10)
        for change in [
            {"volume_mm3": 1.1},
            {"areas_mm2": [1, 1.5]},
            {"bounds": [[0] * 3, [2] * 3]},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                bridge.mesh(file, case | change)
        file.write_text(file.read_text().replace(" 11 2 ", " 4 2 "))
        with self.assertRaisesRegex(ValueError, "ten-node"):
            bridge.mesh(file, case)

    def test_stress_invariants_and_dat_parser(self):
        samples = np.array(
            [[3, 3, 3, 0, 0, 0], [-2, 0, 0, 0, 0, 0], [0, 0, 0, 0, 4, 0]]
        )
        np.testing.assert_allclose(solver.mises(samples), [0, 2, 4 * math.sqrt(3)])
        path = self.path / "sample.dat"
        grid = bridge.Mesh(
            np.zeros((2, 3)), np.zeros((1, 10)), np.array([0]), None, 0, [], 0
        )
        valid = """displacements
2 1 2 3
1 0 0 0
forces
1 0 0 10
stresses
1 3 33 0 0 0 0 0
1 1 11 0 0 0 0 0
1 4 44 0 0 0 0 0
1 2 22 0 0 0 0 0
"""
        path.write_text(valid)
        u, rf, s = solver.read_dat(path, grid)
        np.testing.assert_allclose(s[0, :, 0], [11, 22, 33, 44])
        np.testing.assert_allclose(u[1], [1, 2, 3])
        np.testing.assert_allclose(rf, [[0, 0, 10]])
        for broken in [
            valid.replace("1 3 33", "1 4 33"),
            valid.replace("44", "nan"),
            valid.replace("2 1 2", "1 1 2"),
            valid + valid,
            valid[:-6],
        ]:
            path.write_text(broken)
            with self.assertRaises(ValueError):
                solver.read_dat(path, grid)

    def test_balance_and_constraints_are_independently_checked(self):
        points = np.array([[0, 0, 1], [0, 0, -1], [1, 0, 0]])
        grid = bridge.Mesh(
            points, np.zeros((1, 10)), np.arange(2), np.array([0, 0, 1]), 1, [1, 1], 1
        )
        stress = np.ones((1, 4, 6))
        u = np.zeros((3, 3))
        u[2, 2] = -0.1
        support = np.array([[-5, 0, 5], [5, 0, 5]])

        def solve(r):
            return solver.evaluate(grid, self.config, u, r, stress)

        self.assertEqual(solve(support).summary["reaction_n"], 10)
        with self.assertRaisesRegex(ValueError, "force"):
            solve(support / 2)
        with self.assertRaisesRegex(ValueError, "moment"):
            solve(support[::-1])
        u[0, 1] = 0.01
        with self.assertRaisesRegex(ValueError, "Clamped"):
            solve(support)

    def test_invoke_version_reports_exit_status_on_empty_failure(self):
        failed = subprocess.CompletedProcess(["gmsh", "-info"], returncode=3221225781)
        with (
            patch.object(tools, "command", return_value=["gmsh"]),
            patch.object(solver.subprocess, "run", return_value=failed),
            self.assertRaisesRegex(
                ValueError,
                r"^Cannot identify the gmsh version \(exit status 3221225781\); "
                r"verify the native installation or set CAD_GMSH\.$",
            ),
        ):
            solver.invoke("gmsh", ["-info"], self.path, version=True)

    def test_native_reference_beam(self):
        try:
            for executable in ("gmsh", "ccx"):
                tools.command(executable)
                solver.invoke(
                    executable,
                    ["-info" if executable == "gmsh" else "-v"],
                    self.path,
                    version=True,
                )
        except ValueError as exc:
            self.skipTest(str(exc))
        src = self.beam()
        for direction, expected in [
            ("+x", 10 * 80 / (69000 * 50)),
            ("-z", 0.23744927536),
        ]:
            with self.subTest(direction=direction):
                output = self.path / ("axial" if direction == "+x" else "bending")
                output.mkdir()
                result = structural.run(
                    self.config | {"direction": direction, "poisson_ratio": 0},
                    src,
                    output,
                    native=True,
                )
                simulation.check_result(result)
                self.assertIn("CalculiX", result["engine"])
                self.assertAlmostEqual(result["reaction_n"], 10, places=3)
                self.assertAlmostEqual(
                    result["tip_displacement_mm"],
                    expected,
                    delta=expected * (1e-5 if direction == "+x" else 0.01),
                )
                if direction == "+x":
                    self.assertAlmostEqual(result["peak_stress_mpa"], 0.2, places=4)
                else:
                    self.assertAlmostEqual(result["peak_stress_mpa"], 19.2, delta=3)
                coarse, fine = result["meshes"]
                self.assertGreater(fine["elements"], coarse["elements"])
                self.assertLess(fine["moment_residual_n_mm"], 0.01)
                with (output / "hotspots.csv").open() as f:
                    top = next(csv.DictReader(f))
                self.assertAlmostEqual(
                    float(top["von_mises_mpa"]), result["peak_stress_mpa"]
                )
                self.assertEqual(
                    int(top["integration_point"]),
                    result["hotspot"]["integration_point"],
                )
                self.assertTrue((output / "model.html").is_file())
                self.assertIn("C3D10", (output / "fine.inp").read_text())
