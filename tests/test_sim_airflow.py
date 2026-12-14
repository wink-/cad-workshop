"""The airflow benchmark exercises real STEP extraction and OpenFOAM readback."""

import csv
import json
import math
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

from tests import fixtures
from workshop import core
from workshop.review import records
from workshop.simulation import airflow
from workshop.simulation.airflow import foam


class Airflow(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.config = core.read_toml(core.ROOT / "examples/simulation/airflow.toml")
        project = fixtures.copy_built(
            cls.root, "part", "ring", part="spacer", fastener="M4"
        )
        cls.source = records.read(project).directory

    def setUp(self):
        self.out = self.root / self._testMethodName
        self.out.mkdir()

    def test_spacer(self):
        with patch.object(foam, "solve", side_effect=AssertionError):
            result = airflow.run(self.config, self.source, self.out)
        self.assertNotIn(str(self.root), json.dumps(result, allow_nan=False))
        self.assertTrue(all(result["checks"].values()))
        self.assertIn("Short passage", result["warnings"][0])
        self.assertEqual(result["bore"]["diameter_mm"], 4.5)
        self.assertAlmostEqual(result["metrics"]["Poiseuille flow (L/min)"], 0.16649555)
        self.assertAlmostEqual(result["metrics"]["Reynolds number"], 52.13262, places=4)
        self.assertAlmostEqual(result["grid"]["error_ratio"], 4)
        self.assertEqual(result["case"]["steps"], 4608)
        self.assertIsNone(result["openfoam"])
        ElementTree.parse(self.out / "plot.svg")
        with (self.out / "sensitivity.csv").open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([row["case"] for row in rows], ["lower", "nominal", "upper"])
        self.assertAlmostEqual(
            float(rows[2]["flow_l_min"]) / float(rows[0]["flow_l_min"]),
            (4.6 / 4.4) ** 4,
        )
        case = self.out / "openfoam"
        self.assertIn("application icoFoam;", (case / "system/controlDict").read_text())
        self.assertEqual(len([p for p in case.rglob("*") if p.is_file()]), 7)

    def test_selected_plate_bore(self):
        plate = fixtures.copy_built(
            self.out, "part", "fixture", part="plate", fastener="M4"
        )
        source = records.read(plate).directory
        bore = airflow.passage(source, 4)
        self.assertEqual(bore["center_mm"], [30, 15])
        self.assertEqual(bore["length_mm"], 5)
        self.assertAlmostEqual(
            airflow.operating_point(self.config, bore)[0].rate * 60000, 0.3329911
        )

    def test_bore_must_match_step(self):
        copy = shutil.copytree(self.source, self.out / "broken")
        schedule = copy / "bores.csv"
        rows = schedule.read_text().splitlines()
        cells = rows[1].split(",")
        cells[2] = "0.25"
        schedule.write_text(rows[0] + "\n" + ",".join(cells) + "\n")
        with self.assertRaisesRegex(ValueError, "STEP"):
            airflow.passage(copy, 1)

    def test_whole_diameter_range_checked_before_solver(self):
        # Re is 970 nominal, over 1000 at the upper diameter.
        with (
            patch.object(foam, "solve", side_effect=AssertionError),
            self.assertRaisesRegex(ValueError, "Tolerance"),
        ):
            airflow.run(
                self.config | {"pressure_drop_pa": 0.93},
                self.source,
                self.out,
                native=True,
            )
        self.assertEqual(list(self.out.iterdir()), [])

    def test_configuration(self):
        for extra in (
            {"bore_id": True},
            {"bore_id": 2},
            {"alien": 1},
            {"pressure_drop_pa": 0},
            {"pressure_drop_pa": 2},
            {"pressure_drop_pa": float("nan")},
            {"air_temperature_c": True},
            {"outlet_absolute_pressure_pa": 150},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                airflow.run(self.config | extra, self.source, self.out)
        self.assertEqual(list(self.out.iterdir()), [])


class Momentum(TestCase):
    flow = airflow.Flow(0.001, 0.1, 8, 1000, 0.001)

    def test_closed_form_and_radial_integration(self):
        f = self.flow
        self.assertAlmostEqual(f.speed, 0.01)
        self.assertAlmostEqual(f.profile(0), 0.02)
        self.assertAlmostEqual(f.profile(f.radius), 0)
        self.assertAlmostEqual(f.reynolds, 20)
        self.assertAlmostEqual(f.rate * 1e8, math.pi)
        for n in (12, 24, 48):
            _, _, q = airflow.radial_balance(f, n)
            self.assertAlmostEqual(q / f.rate, 1 + 1 / n**2)

    def test_field_rejections(self):
        for body in ("1 (1)", "2 (0)", "2 (nan 1)", "2 (inf -1)"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                foam._values("value nonuniform List<scalar> " + body + ";", "value", 2)

    def test_velocity_pressure_and_boundary_fluxes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for step in ("1", "2"):
                (root / step).mkdir()
            case = {"end_s": 2}
            f = self.flow
            nr, nz = foam.NR, foam.NZ
            velocities = " ".join(
                f"(0 0 {f.profile(f.radius * (i + 0.5) / nr)})" for i in range(nr)
            )
            for step in ("1", "2"):
                (root / step / "U").write_text(
                    "dimensions [0 1 -1 0 0 0 0];\n"
                    f"internalField nonuniform List<vector> {nr * nz} ("
                    + (velocities + " ") * nz
                    + ");"
                )
            p = " ".join(
                str(f.dp / f.density * (1 - (j + 0.5) / nz))
                for j in range(nz)
                for _ in range(nr)
            )
            (root / "2/p").write_text(
                "dimensions [0 2 -2 0 0 0 0];\n"
                f"internalField nonuniform List<scalar> {nr * nz} ({p});"
            )
            q = f.rate * math.cos(foam.ANGLE) * math.sin(foam.ANGLE) / math.pi / nr
            phi = root / "2/phi"

            def flux(inlet):
                phi.write_text(
                    "dimensions [0 3 -1 0 0 0 0];\n"
                    + "\n".join(
                        f"{key} {{ value nonuniform List<scalar> {nr} ("
                        + (str(value) + " ") * nr
                        + "); }"
                        for key, value in [("inlet", inlet), ("outlet", q)]
                    )
                )

            flux(-q)
            result = foam.read_results(root, case, f)
            self.assertAlmostEqual(result["outflow_m3_s"] / f.rate, 1)
            flux(q)
            with self.assertRaisesRegex(ValueError, "Inlet vs outlet"):
                foam.read_results(root, case, f)
            phi.write_text("dimensions [0 2 -1 0 0 0 0];")
            with self.assertRaisesRegex(ValueError, "units"):
                foam.read_results(root, case, f)

    def test_solver_setup_and_timeout(self):
        with (
            patch("os.environ", dict(os.environ, CAD_OPENFOAM_BIN="relative")),
            self.assertRaisesRegex(ValueError, "absolute"),
        ):
            foam.executable("icoFoam")
        with (
            patch.object(foam, "executable", return_value="icoFoam"),
            patch.object(
                subprocess, "run", side_effect=subprocess.TimeoutExpired("icoFoam", 90)
            ),
            self.assertRaisesRegex(ValueError, "timeout"),
        ):
            foam._execute("icoFoam", Path("."))
