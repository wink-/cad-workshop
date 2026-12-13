"""Door geometry, closed-form response, and optional real PyChrono checks."""

import csv
import json
import math
import os
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

from workshop import architecture, core
from workshop.simulation import motion


class DoorMotion(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.design = tomllib.loads(architecture.starter("garage"))
        cls.config = core.read_toml(core.ROOT / "examples/simulation/motion.toml")
        cls.tables = architecture.tables(architecture.parse(cls.design))

    def setUp(self):
        tmp = TemporaryDirectory(prefix="Door study ")
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "source"
        self.output = Path(tmp.name) / "out"
        self.source.mkdir()
        self.output.mkdir()
        for name in ("openings.csv", "elements.csv"):
            (self.source / name).write_bytes(self.tables[name])

    def simulate(self, *, native=False, **options):
        result = motion.run(
            self.config | options, self.source, self.output, native=native
        )
        json.dumps(result, allow_nan=False)
        self.assertTrue(all(v is True for v in result["checks"].values()))
        return result

    def trajectory(self):
        with (self.output / "motion.csv").open(encoding="utf8", newline="") as f:
            return list(csv.DictReader(f))

    def test_known_undamped_solution_and_tip(self):
        result = self.simulate(drag_nm_s_per_rad=0, target_deg=90)
        values = result["metrics"]
        mass = 1 * 2.15 * 0.044 * 330
        inertia = mass * (1 / 3 + 0.044**2 / 12)
        self.assertAlmostEqual(values["Door mass (kg)"], mass)
        self.assertAlmostEqual(values["Hinge inertia (kg m²)"], inertia)
        self.assertAlmostEqual(
            values["Time to target (s)"], math.sqrt(math.pi * inertia / 12)
        )
        self.assertAlmostEqual(values["Final kinetic energy (J)"], math.pi * 6)
        self.assertEqual(values["Viscous loss (J)"], 0)
        records = self.trajectory()
        self.assertEqual(len(records), 201)
        self.assertEqual(float(records[100]["opening_deg"]), 22.5)
        self.assertEqual(float(records[0]["tip_y_mm"]), 9400)
        self.assertEqual(float(records[-1]["tip_x_mm"]), 6225.2)
        self.assertEqual(float(records[-1]["tip_y_mm"]), 8400)
        self.assertNotIn("chrono_deg", records[0])
        self.assertEqual(result["door"]["pivot_xy_mm"], [7225.2, 8400])

    def test_viscous_solution_and_native_case(self):
        result = self.simulate()
        values = result["metrics"]
        self.assertAlmostEqual(values["Time to target (s)"], 1.86312771889)
        self.assertAlmostEqual(values["Edge speed at target (m/s)"], 1.14163052931)
        self.assertAlmostEqual(
            values["Viscous loss (J)"] + values["Final kinetic energy (J)"],
            values["Drive work (J)"],
        )
        self.assertGreater(values["Viscous loss (J)"], 0)
        data = json.loads((self.output / "chrono-input.json").read_bytes())
        self.assertTrue(all(type(v) in (int, float) for v in data.values()))
        self.assertEqual(data["width_m"], 1)
        self.assertEqual(data["thickness_m"], 0.044)
        self.assertEqual(
            (self.output / "chrono_door.py").read_bytes(), motion.DRIVER.read_bytes()
        )
        ElementTree.parse(self.output / "plot.svg")
        zero = motion.response(2, 10, 5, 0)
        tiny = motion.response(2, 10, 5, 1e-12)
        for a, b in zip(zero, tiny, strict=True):
            self.assertAlmostEqual(a, b, places=11)

    def test_hinge_and_swing_signs(self):
        for hinge, swing, y, x in (
            ("end", "left", 9400, 6225.2),
            ("end", "right", 9400, 8225.2),
            ("start", "right", 8400, 8225.2),
        ):
            data = tomllib.loads(architecture.starter("garage"))
            item = next(o for o in data["openings"] if o["id"] == "D02")
            item.update(hinge=hinge, swing=swing)
            table = architecture.tables(architecture.parse(data))["openings.csv"]
            (self.source / "openings.csv").write_bytes(table)
            result = self.simulate(target_deg=90)
            self.assertEqual(result["door"]["pivot_xy_mm"][1], y)
            self.assertEqual(float(self.trajectory()[-1]["tip_x_mm"]), x)

    def test_reject_bad_case_and_geometry(self):
        for params in (
            {"door_id": "D01"},
            {"door_id": "W01"},
            {"door_id": "unknown"},
            {"density_kg_m3": math.nan},
            {"drag_nm_s_per_rad": -1},
            {"target_deg": True},
            {"drive_torque_nm": 0},
            {"drive_torque_nm": 0.01, "drag_nm_s_per_rad": 500},
            {"native_command": "anything"},
        ):
            with self.subTest(params), self.assertRaises(ValueError):
                self.simulate(**params)
        data = self.tables["elements.csv"]
        self.assertIn(b"0.0946", data)
        (self.source / "elements.csv").write_bytes(data.replace(b"0.0946", b"0.01"))
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.simulate()
        self.assertFalse(list(self.output.iterdir()))

    def test_native_errors_do_not_fall_back(self):
        with (
            patch("os.environ", dict(os.environ, CAD_PYCHRONO="relative-python")),
            self.assertRaisesRegex(ValueError, "absolute"),
        ):
            self.simulate(native=True)
        ref = [(1.0, 2.0, 3.0)]
        for broken in (
            [],
            [[1, 2, math.nan, 0]],
            [[1, 2, 3, 0.4]],
            [[1, 2, 4, 0]],
            [[1.5, 2, 3, 0]],
            [[1, 1.5, 3, 0]],
        ):
            with self.subTest(broken), self.assertRaises(ValueError):
                motion.compare(ref, broken, 1.0)

    def test_optional_native_trajectory(self):
        if not os.environ.get("CAD_PYCHRONO"):
            self.skipTest("Set CAD_PYCHRONO to test Project Chrono")
        result = self.simulate(native=True)
        self.assertIn("Project Chrono", result["engine"])
        self.assertLess(result["metrics"]["Maximum angle error (deg)"], 0.075)
        self.assertLess(result["metrics"]["Maximum hinge drift (mm)"], 0.1)
        self.assertAlmostEqual(
            float(self.trajectory()[-1]["chrono_deg"]), 75, delta=0.075
        )
