"""Checks for 1D fin screening, CalculiX DC3D10 thermal decks, energy balance, and viewer."""

import csv
import itertools
import json
import math
import tempfile
import unittest
import xml.etree.ElementTree as ET
from base64 import b64decode
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

import numpy as np

from setup import privacy
from workshop import core, evidence
from workshop.simulation import fea_view, solid_thermal, tools
from workshop.simulation.solid_thermal import calculix_thermal as solver
from workshop.simulation.structural import calculix as mech_solver
from workshop.simulation.structural import mesh_to_inp as bridge

ROOT = Path(__file__).resolve().parents[1]


def _write_tet10_msh(path, points, tets):
    """Write an ASCII Gmsh 2.2 C3D10/DC3D10 mesh from corners + auto midsides."""
    pts = [tuple(float(v) for v in p) for p in points]
    # Gmsh type-11 orders edges (2,3) before (1,3).
    gmsh_edges = ((0, 1), (1, 2), (2, 0), (0, 3), (2, 3), (1, 3))
    cells = []
    for corners in tets:
        verts = list(corners)
        for a, b in gmsh_edges:
            u, v = pts[corners[a]], pts[corners[b]]
            mid = tuple((x + y) / 2.0 for x, y in zip(u, v, strict=True))
            if mid not in pts:
                pts.append(mid)
            verts.append(pts.index(mid))
        cells.append(verts)
    lines = [
        "$MeshFormat",
        "2.2 0 8",
        "$EndMeshFormat",
        "$Nodes",
        str(len(pts)),
        *(f"{i} {x} {y} {z}" for i, (x, y, z) in enumerate(pts, 1)),
        "$EndNodes",
        "$Elements",
        str(len(cells)),
        *(
            f"{i} 11 2 1 1 " + " ".join(str(v + 1) for v in c)
            for i, c in enumerate(cells, 1)
        ),
        "$EndElements",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def cube_msh(path, scale=(1.0, 1.0, 1.0), subdivisions=1):
    """Subdivided rectilinear box of positive ten-node tetrahedra sharing midsides."""
    sx, sy, sz = scale
    nx = ny = nz = subdivisions
    pts = []
    idx = {}
    for ix in range(nx + 1):
        for iy in range(ny + 1):
            for iz in range(nz + 1):
                key = (ix, iy, iz)
                idx[key] = len(pts)
                pts.append((sx * ix / nx, sy * iy / ny, sz * iz / nz))
    tets = []
    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                c = [
                    idx[(ix + (b & 1), iy + ((b >> 1) & 1), iz + ((b >> 2) & 1))]
                    for b in range(8)
                ]
                for i, j, k in itertools.permutations(range(3)):
                    verts = [c[0], c[1 << i], c[7 - (1 << k)], c[7]]
                    if (j - i) % 3 == 2:
                        verts[1], verts[2] = verts[2], verts[1]
                    tets.append(verts)
    _write_tet10_msh(path, pts, tets)
    return {
        "volume_mm3": sx * sy * sz,
        "areas_mm2": [sy * sz, sy * sz],
        "bounds": [[0.0, 0.0, 0.0], [sx, sy, sz]],
    }


class _HtmlInspector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.external = []
        self.script_body = ""
        self._capture = False

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "script":
            self.scripts.append(attr.get("type"))
            if attr.get("id") == "study":
                self._capture = True
        if tag in ("script", "link", "img", "iframe") and (
            "src" in attr or "href" in attr
        ):
            self.external.append((tag, attr.get("src") or attr.get("href")))

    def handle_data(self, data):
        if self._capture:
            self.script_body += data

    def handle_endtag(self, tag):
        if tag == "script":
            self._capture = False


class SolidThermalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from build123d import Cylinder, Location, Solid, export_step

        cls._tmp = tempfile.TemporaryDirectory(prefix="solid thermal class ")
        cls.addClassCleanup(cls._tmp.cleanup)
        base = Path(cls._tmp.name)
        export_step(Solid.make_box(80.0, 10.0, 5.0), base / "box80.step")
        export_step(Solid.make_box(20.0, 10.0, 5.0), base / "box20.step")
        export_step(Solid.make_box(40.0, 20.0, 20.0), base / "box40.step")
        hole = Solid.make_box(80.0, 20.0, 5.0) - Location((40.0, 10.0, 0.0)) * Cylinder(
            3.0, 5.0
        )
        export_step(hole, base / "plate_hole.step")
        export_step(Solid.make_cylinder(10.0, 4.0), base / "cyl.step")
        cls._steps = {p.stem: p.read_bytes() for p in base.glob("*.step")}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="solid thermal ")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.config = core.read_toml(ROOT / "examples/simulation/solid_thermal.toml")

    def _project(self, step_key, name="block", kind="custom", units="mm"):
        src = self.path / f"{name}_src"
        src.mkdir(exist_ok=True)
        (src / "design.toml").write_text(
            f'name = "{name}"\nkind = "{kind}"\nunits = "{units}"\n', encoding="ascii"
        )
        (src / "model.step").write_bytes(self._steps[step_key])
        return src

    def test_settings_validation_and_bounds(self):
        solid_thermal.settings(self.config)
        for bad in (
            {"material": "bad\nline"},
            {"material": ""},
            {"conductivity_w_mk": 0.005},
            {"conductivity_w_mk": 6000},
            {"heat_load_w": 0},
            {"heat_load_w": True},
            {"ambient_c": -60},
            {"ambient_c": 160},
            {"convection_w_m2k": 0.1},
            {"max_temp_c": 25.0},
            {"max_temp_c": 20.0},
            {"max_temp_c": float("nan")},
            {"mesh_mm": 0},
            {"refinement": 0.3},
            {"refinement": 1.0},
            {"extra": 1},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                solid_thermal.settings(self.config | bad)

    def test_fin_analytical_profile_and_p0_limit(self):
        src = self._project("box80")
        with patch.object(tools, "command", side_effect=AssertionError):
            result = solid_thermal.run(self.config, src, self.path)
        evidence.check_result(result)
        self.assertEqual(
            set(result["checks"]),
            {"Geometry units", "Energy conservation", "Maximum temperature limit"},
        )
        self.assertTrue(all(result["checks"].values()))

        # Independent closed-form check on 80x10x5 mm box
        L, ac, alat, atip = 0.08, 5e-5, 2.4e-3, 5e-5
        k, q, tamb, h = 167.0, 12.0, 25.0, 18.0
        p = alat / L
        m = math.sqrt(h * p / (k * ac))
        beta = (h / (m * k)) * (atip / ac)
        denom = math.sinh(m * L) + beta * math.cosh(m * L)
        t_hot = (
            tamb
            + (q / (m * k * ac))
            * (math.cosh(m * L) + beta * math.sinh(m * L))
            / denom
        )
        t_cold = tamb + (q / (m * k * ac)) / denom
        self.assertAlmostEqual(result["peak_temp_c"], t_hot, places=9)
        self.assertAlmostEqual(result["cold_temp_c"], t_cold, places=9)
        self.assertAlmostEqual(
            result["screening"]["q_lat_w"] + result["screening"]["q_tip_w"],
            q,
            places=10,
        )

        # CSV and SVG output checks
        with (self.path / "thermal_profile.csv").open(encoding="utf8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 25)
        self.assertEqual(
            list(rows[0].keys()), ["x_mm", "temp_c", "rise_c", "flux_w_m2"]
        )
        self.assertAlmostEqual(float(rows[0]["flux_w_m2"]), q / ac, places=6)
        self.assertAlmostEqual(float(rows[0]["temp_c"]), t_hot, places=6)
        ET.parse(self.path / "plot.svg")
        self.assertTrue((self.path / "shape.step").is_file())
        self.assertIn("DC3D10", (self.path / "reproduce.md").read_text(encoding="utf8"))

        # P = 0 limit (insulated sides)
        p0_case = {
            **self.config,
            "bounds": [[0.0, 0.0, 0.0], [100.0, 10.0, 10.0]],
            "size_mm": [100.0, 10.0, 10.0],
            "areas_mm2": [100.0, 100.0],
            "volume_mm3": 10000.0,
            "surface_mm2": 200.0,  # A_lat == 0 -> P == 0
        }
        s0 = solid_thermal.screen(p0_case)
        self.assertEqual(s0["q_lat_w"], 0.0)
        self.assertAlmostEqual(s0["q_tip_w"], 12.0)
        self.assertAlmostEqual(
            s0["cold_temp_c"], 25.0 + 12.0 / (18.0 * 1e-4), places=9
        )
        self.assertAlmostEqual(
            s0["peak_temp_c"],
            25.0 + 12.0 * (1.0 / (18.0 * 1e-4) + 0.1 / (167.0 * 1e-4)),
            places=9,
        )

        # Overflow safety for extreme m*L > 1000
        extreme = {
            **self.config,
            "conductivity_w_mk": 0.01,
            "convection_w_m2k": 5000.0,
            "bounds": [[0.0, 0.0, 0.0], [1000.0, 2.0, 2.0]],
            "size_mm": [1000.0, 2.0, 2.0],
            "areas_mm2": [4.0, 4.0],
            "volume_mm3": 4000.0,
            "surface_mm2": 8008.0,
        }
        se = solid_thermal.screen(extreme)
        self.assertTrue(math.isfinite(se["peak_temp_c"]))
        self.assertAlmostEqual(se["q_lat_w"] + se["q_tip_w"], 12.0, places=9)

    def test_warnings_and_geometry_rejection(self):
        # Low k + high h triggers Biot > 0.1 and peak > max_temp_c warnings
        src = self._project("box40")
        res = solid_thermal.run(
            self.config | {"conductivity_w_mk": 0.2, "convection_w_m2k": 500.0},
            src,
            self.path,
        )
        evidence.check_result(res)
        msg = " ".join(res["warnings"])
        self.assertIn("exceeds maximum temperature limit", msg)
        self.assertIn("Biot number", msg)
        self.assertLess(res["margin_c"], 0.0)
        self.assertGreater(res["biot_number"], 0.1)

        # Non-prismatic geometry suggests --native
        hole_src = self._project("plate_hole", name="holed")
        out_hole = self.path / "hole_out"
        out_hole.mkdir()
        hole_res = solid_thermal.run(self.config, hole_src, out_hole)
        self.assertTrue(any("--native" in w for w in hole_res["warnings"]))

        # Unsupported kind or non-mm units rejected
        bad_units = self._project("box40", name="inch_part", units="in")
        with self.assertRaisesRegex(ValueError, "mm"):
            solid_thermal.run(self.config, bad_units, self.path)
        bad_kind = self._project("box40", name="bldg", kind="building")
        with self.assertRaisesRegex(ValueError, "mm"):
            solid_thermal.run(self.config, bad_kind, self.path)

        # Curved X ends must fail geometry validation
        cyl_src = self._project("cyl", name="cyl")
        with self.assertRaisesRegex(ValueError, "flat faces"):
            solid_thermal.run(self.config, cyl_src, self.path)

    def test_calculix_face_numbering_weights_and_deck_units(self):
        # Single positive-Jacobian tet:
        #   0=(0,0,0), 1=(1,0,0), 2=(0,1,0), 3=(0,0,1)
        # CalculiX faces:
        #   F1: (0,1,2) -> z=0
        #   F2: (0,3,1) -> y=0
        #   F3: (1,3,2) -> slanted
        #   F4: (2,3,0) -> x=0 (heated X-min face!)
        msh = self.path / "single.msh"
        _write_tet10_msh(
            msh,
            [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)],
            [(0, 1, 2, 3)],
        )
        xyz, tet = bridge.read_mesh(msh)
        grid = bridge.Mesh(
            xyz, tet, np.array([0, 2, 3]), np.zeros(len(xyz)), 1.0 / 6.0, [0.5, 0.0], 1.0
        )
        tet_case = {"bounds": [[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]]}
        # Outward normals of FULL_FACES must point away from opposite vertex
        for f_idx in range(4):
            tri = tet[0, solver.FULL_FACES[f_idx]]
            opp = list(set(tet[0, :4]) - set(tri[:3]))[0]
            inward = np.cross(xyz[tri[1]] - xyz[tri[0]], xyz[tri[2]] - xyz[tri[0]])
            to_opp = xyz[opp] - xyz[tri[:3]].mean(axis=0)
            self.assertGreater(float(np.dot(inward, to_opp)), 0.0)
        cards, film_tris = solver.convection_faces(grid, tet_case)
        self.assertEqual(cards, [(1, 1), (1, 2), (1, 3)])  # F4 (x=0) excluded!
        self.assertEqual(len(film_tris), 3)

        # 6-tet unit cube checks: 12 boundary faces minus 2 on X-min = 10 film faces
        cube_file = self.path / "cube.msh"
        cube_case = {**self.config, **cube_msh(cube_file)}
        cgrid = bridge.mesh(cube_file, cube_case)
        weights, left = solver.hot_weights(cgrid, cube_case)
        self.assertEqual(len(left), 2)
        np.testing.assert_allclose(weights @ cgrid.points, [0.0, 0.5, 0.5])
        np.testing.assert_allclose(
            sorted(weights[weights > 0]), [1.0 / 6.0] * 4 + [1.0 / 3.0]
        )
        self.assertFalse(np.any(weights[:8]))
        cube_cards, _ = solver.convection_faces(cgrid, cube_case)
        self.assertEqual(len(cube_cards), 10)

        inp = self.path / "cube.inp"
        solver.deck(inp, cgrid, cube_case)
        text = inp.read_text(encoding="ascii")
        self.assertIn("*ELEMENT,TYPE=DC3D10,ELSET=PART", text)
        self.assertIn("*CONDUCTIVITY\n0.167\n", text)
        self.assertIn("*INITIAL CONDITIONS,TYPE=TEMPERATURE\nNALL,25\n", text)
        self.assertIn("*HEAT TRANSFER,STEADY STATE\n", text)
        self.assertIn("*NODE PRINT,NSET=NALL\nNT,RFL\n", text)
        cflux = text.split("*CFLUX\n")[1].split("*FILM\n")[0].splitlines()
        self.assertEqual({row.split(",")[1] for row in cflux}, {"11"})
        self.assertAlmostEqual(sum(float(row.split(",")[2]) for row in cflux), 12.0)
        film = text.split("*FILM\n")[1].split("*NODE PRINT")[0].splitlines()
        self.assertEqual(len(film), 10)
        for row in film:
            _, label, sink, h_mm2 = row.split(",")
            self.assertIn(label, {"F1", "F2", "F3", "F4"})
            self.assertEqual(float(sink), 25.0)
            self.assertAlmostEqual(float(h_mm2), 18.0 * 1e-6)

        # Linear temperature field -> exact gradient heat flux at all 4 Gauss points
        linear_t = 100.0 - 0.5 * cgrid.points[:, 0]
        q_ip = solver.element_flux(cgrid, linear_t, 100.0)
        np.testing.assert_allclose(q_ip, 50000.0, rtol=1e-12)

    def test_dat_parser_and_energy_balance_checks(self):
        cube_file = self.path / "cube.msh"
        case = {**self.config, **cube_msh(cube_file)}
        grid = bridge.mesh(cube_file, case)
        n = len(grid.points)
        # Uniform temperature matching energy balance: convected = h * A_conv * dT = 12 W
        dt = 12.0 / (18.0 * 5e-6)
        temp_val = 25.0 + dt
        dat = self.path / "cube.dat"
        valid = (
            ["temperatures for set NALL and time  0.1000000E+01"]
            + [f"{i} {temp_val:.12e}" for i in range(n, 0, -1)]
            + ["heat generation for set NALL and time  0.1000000E+01"]
            + [f"{i} 0.0" for i in range(1, n + 1)]
        )
        dat.write_text("\n".join(valid) + "\n", encoding="ascii")
        temp, heat = solver.read_dat(dat, grid)
        sol = solver.evaluate(grid, case, temp, heat)
        self.assertAlmostEqual(sol.summary["convected_w"], 12.0, delta=1e-6)
        self.assertAlmostEqual(sol.summary["mean_temp_c"], temp_val, delta=1e-6)

        # Below-ambient temperature fails
        with self.assertRaisesRegex(ValueError, "ambient"):
            solver.evaluate(grid, case, np.full(n, 24.0), np.zeros(n))

        # Unbalanced convected energy (> 2%) fails
        with self.assertRaisesRegex(ValueError, "energy balance"):
            solver.evaluate(grid, case, np.full(n, temp_val * 1.1), np.zeros(n))

        # Unbalanced RFL fails
        bad_rfl = np.zeros(n)
        bad_rfl[0] = 1.0
        with self.assertRaisesRegex(ValueError, "reactions"):
            solver.evaluate(grid, case, np.full(n, temp_val), bad_rfl)

        # Broken .dat cases fail cleanly
        for broken in (
            valid[:-1],
            valid + valid,
            [valid[0], "1 nan", *valid[2:]],
            [valid[0], f"{n + 1} 30.0", *valid[2:]],
        ):
            dat.write_text("\n".join(broken) + "\n", encoding="ascii")
            with self.assertRaises(ValueError):
                solver.read_dat(dat, grid)

    def test_mocked_native_run_and_convergence(self):
        size = (20.0, 10.0, 5.0)
        src = self._project("box20")
        # 0.5 W keeps peak ~70 °C (< 85 °C max_temp_c) so healthy run produces zero warnings
        cfg = self.config | {"heat_load_w": 0.5, "mesh_mm": 5.0, "refinement": 0.6}

        with self.assertRaisesRegex(ValueError, "Mesh request"):
            solid_thermal.run(cfg | {"mesh_mm": 0.01}, src, self.path, native=True)

        def make_invoke(sub_fine=2, slope_fine=0.04):
            def fake_invoke(executable, args, folder, *, version=False):
                if version:
                    return "4.15.2" if executable == "gmsh" else "2.23"
                if executable == "gmsh":
                    stem = Path(args[1]).stem
                    sub = 1 if stem == "coarse" else sub_fine
                    cube_msh(Path(folder) / f"{stem}.msh", scale=size, subdivisions=sub)
                    return None
                if executable == "ccx":
                    stem = args[0]
                    grid = bridge.mesh(
                        Path(folder) / f"{stem}.msh",
                        {
                            "volume_mm3": 1000.0,
                            "areas_mm2": [50.0, 50.0],
                            "bounds": [[0.0, 0.0, 0.0], list(size)],
                        },
                    )
                    case_full = {
                        **cfg,
                        "bounds": [[0.0, 0.0, 0.0], list(size)],
                        "size_mm": list(size),
                        "areas_mm2": [50.0, 50.0],
                        "volume_mm3": 1000.0,
                        "surface_mm2": 700.0,
                    }
                    _, film_tris = solver.convection_faces(grid, case_full)
                    a, b, c = grid.points[film_tris[:, :3]].transpose(1, 0, 2)
                    areas = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2.0
                    x = grid.points[:, 0]
                    slope = 0.04 if stem == "coarse" else slope_fine
                    shape_fn = 1.0 - slope * (x / size[0])
                    avg_shape = shape_fn[film_tris[:, 3:]].mean(axis=1)
                    denom = (cfg["convection_w_m2k"] * 1e-6) * np.sum(areas * avg_shape)
                    temp = cfg["ambient_c"] + (cfg["heat_load_w"] / denom) * shape_fn
                    rows = (
                        ["temperatures for set NALL and time  0.1000000E+01"]
                        + [f"{i} {val:.12e}" for i, val in enumerate(temp, 1)]
                        + ["heat generation for set NALL and time  0.1000000E+01"]
                        + [f"{i} 0.0" for i in range(1, len(temp) + 1)]
                    )
                    (Path(folder) / f"{stem}.dat").write_text(
                        "\n".join(rows) + "\n", encoding="ascii"
                    )
                    return None
                raise AssertionError(executable)

            return fake_invoke

        out1 = self.path / "native_ok"
        out1.mkdir()
        with patch.object(mech_solver, "invoke", side_effect=make_invoke()):
            result = solid_thermal.run(cfg, src, out1, native=True)
        evidence.check_result(result)
        self.assertIn("CalculiX 2.23 / Gmsh 4.15.2 / DC3D10", result["engine"])
        self.assertTrue(result["checks"]["Native mesh convergence"])
        self.assertTrue((out1 / "coarse.inp").is_file())
        self.assertTrue((out1 / "fine.inp").is_file())
        self.assertTrue((out1 / "refinement.csv").is_file())
        self.assertTrue((out1 / "model.html").is_file())
        ET.parse(out1 / "plot.svg")
        self.assertEqual(result["meshes"][0]["elements"], 6)
        self.assertEqual(result["meshes"][1]["elements"], 48)
        self.assertEqual(result["warnings"], [])

        # Inspect generated model.html viewer payload
        viewer = _HtmlInspector()
        page = (out1 / "model.html").read_bytes()
        viewer.feed(page.decode("utf8"))
        self.assertEqual(viewer.scripts, ["application/json", None])
        self.assertEqual(viewer.external, [])
        self.assertNotIn(b"innerHTML", page)
        self.assertIn(b"default-src 'none'", page)
        payload = json.loads(viewer.script_body)
        self.assertEqual(payload["field"], "temperature")
        self.assertEqual(payload["unit"], "C")
        self.assertTrue(payload["has_flux"])
        u_arr = np.frombuffer(b64decode(payload["displacement"]), dtype="<f8")
        self.assertEqual(float(np.abs(u_arr).max()), 0.0)

        # Mesh sensitivity warning (> 2% change) when coarse/fine peak rise differs
        out2 = self.path / "native_warn"
        out2.mkdir()
        with patch.object(
            mech_solver, "invoke", side_effect=make_invoke(sub_fine=2, slope_fine=0.20)
        ):
            warned = solid_thermal.run(cfg, src, out2, native=True)
        self.assertTrue(any("Refinement" in w for w in warned["warnings"]))

        # Refinement that fails to add elements is rejected
        out3 = self.path / "native_no_refine"
        out3.mkdir()
        with (
            patch.object(mech_solver, "invoke", side_effect=make_invoke(sub_fine=1)),
            self.assertRaisesRegex(ValueError, "refinement"),
        ):
            solid_thermal.run(cfg, src, out3, native=True)

    def test_thermal_html_viewer_contract_and_errors(self):
        pts = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=float)
        cells = np.array([[0, 1, 2, 3]])
        job = {"name": "Cryo <probe> & fin", "points": pts, "cells": cells}
        # Negative temperature without optional heat_flux/fixed/loaded/load
        page = fea_view.thermal_html(
            job,
            {
                "engine": "CalculiX",
                "temperature": np.array([-30.0, -35.0, -35.0, -35.0]),
            },
        )
        viewer = _HtmlInspector()
        viewer.feed(page.decode("utf8"))
        self.assertEqual(viewer.scripts, ["application/json", None])
        self.assertNotIn(b"innerHTML", page)
        payload = json.loads(viewer.script_body)
        self.assertEqual(payload["field"], "temperature")
        self.assertEqual(payload["unit"], "C")
        self.assertFalse(payload["has_flux"])
        self.assertEqual(payload["load"], [0.0, 0.0, 0.0])
        temps = np.frombuffer(b64decode(payload["temperature"]), dtype="<f8")
        np.testing.assert_allclose(temps, [-30.0, -35.0, -35.0, -35.0])

        # Validation failures
        for bad_res in (
            {"temperature": [1.0, 2.0]},
            {"temperature": [1.0, float("nan"), 3.0, 4.0]},
            {"temperature": [1.0, 2.0, 3.0, 4.0], "heat_flux": [-1.0]},
            {"temperature": [1.0, 2.0, 3.0, 4.0], "unit": "F"},
        ):
            with self.subTest(bad_res=bad_res), self.assertRaises(ValueError):
                fea_view.thermal_html(job, bad_res)

    def test_privacy_clean_on_owned_files(self):
        owned = [
            ROOT / "workshop/simulation/solid_thermal/__init__.py",
            ROOT / "workshop/simulation/solid_thermal/calculix_thermal.py",
            ROOT / "workshop/simulation/solid_thermal/plot.py",
            ROOT / "workshop/simulation/fea_view.py",
            ROOT / "workshop/simulation/fea_view.html",
            ROOT / "examples/simulation/solid_thermal.toml",
            ROOT / "docs/simulation-solid-thermal.md",
            ROOT / "tests/test_sim_solid_thermal.py",
        ]
        for file in owned:
            privacy.verify_text(file.read_bytes())
