"""Exercise study publication, input invalidation and constrained design selection."""

import json
import os
import shutil
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import core
from workshop import simulation as sim
from workshop.__main__ import main
from workshop.review import records
from workshop.simulation import optimization, tools


class StudyTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="Engineering tests ")
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        cls.master = fixtures.copy_built(
            cls.base / "original", "part", "fixture", part="plate"
        )
        cls.revision = records.read(cls.master).directory.name
        cls.master_ran = shutil.copytree(cls.master, cls.base / "ran" / "fixture")
        sim.project_run(cls.master_ran, "structural", init=True)
        sim.project_run(cls.master_ran, "structural")

    def _use(self, master, *, init=False):
        if hasattr(self, "folder") and self.folder.exists():
            shutil.rmtree(self.folder)
        self.folder = shutil.copytree(master, self._work / "fixture")
        self.source = self.folder / "out" / self.revision
        if init:
            self.config = Path(
                sim.project_run(self.folder, "structural", init=True)["file"]
            )
        else:
            self.config = self.folder / "src" / "structural.toml"

    def setUp(self):
        tmp = TemporaryDirectory(dir=self.base)
        self.addCleanup(tmp.cleanup)
        self._work = Path(tmp.name)
        self._use(self.master, init=True)

    def invoke(self, *args):
        with (
            patch.object(core, "project", return_value=self.folder),
            patch.object(sys, "argv", ["cad", "simulate", "fixture", "--json", *args]),
            redirect_stdout(StringIO()) as capture,
        ):
            self.assertEqual(main(), 0)
            return json.loads(capture.getvalue())

    def test_cli_round_trip_and_existing_inputs(self):
        with self.assertRaises(FileExistsError):
            self.invoke("--init")
        self.assertEqual(
            self.config.read_bytes(), sim.template("structural").read_bytes()
        )
        with self.assertRaisesRegex(ValueError, "No previous"):
            self.invoke("--check")
        result = self.invoke()
        self.assertEqual(result, self.invoke("--check"))
        self.assertEqual(result["revision"], self.revision)
        with self.assertRaisesRegex(ValueError, "native solver"):
            self.invoke("--check", "--native")
        path = Path(result["file"])
        self.assertTrue(path.is_file())
        self.assertNotIn(str(self.base), path.read_text(encoding="utf8"))
        self.assertIn("shape.step", sim.read(path.with_name("checks.json"))["sha256"])

    def test_mismatched_project_and_import(self):
        for study in ("motion", "energy", "thermal", "../core"):
            with self.assertRaises(ValueError):
                sim.project_run(self.folder, study, init=True)
        with self.assertRaisesRegex(ValueError, "--init"):
            sim.project_run(self.folder, "optimization")

    def test_tampering_and_newest_revision(self):
        self._use(self.master_ran)
        old = self.invoke("--check")
        path = Path(old["file"])
        raw = path.read_bytes()
        path.write_bytes(raw + b"!")
        with self.assertRaisesRegex(ValueError, "files changed"):
            self.invoke("--check")
        path.write_bytes(raw)
        self.config.write_bytes(self.config.read_bytes() + b"\n# new conditions")
        with self.assertRaisesRegex(ValueError, "settings"):
            self.invoke("--check")
        self.config.write_bytes(sim.template("structural").read_bytes())
        newer = shutil.copytree(
            self.source, self.source.with_name("build-99991231-120000-000000Z")
        )
        with self.assertRaisesRegex(ValueError, "revision changed"):
            self.invoke("--check")
        (newer / "model.step").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "model.step"):
            self.invoke()

    def test_stale_master(self):
        self._use(self.master_ran)
        old = self.invoke("--check")
        self.assertTrue(old["ok"])
        design = self.folder / "design.toml"
        design.write_bytes(design.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "Design changed"):
            self.invoke("--check")

    def test_no_partial_publication_or_silent_fallback(self):
        self._use(self.master_ran)
        old = self.invoke("--check")
        with (
            patch("os.environ", dict(os.environ, CAD_GMSH="missing-executable")),
            self.assertRaisesRegex(ValueError, "CAD_GMSH"),
        ):
            self.invoke("--native")
        self.assertEqual(self.invoke("--check"), old)
        with patch.object(sim.module("structural"), "run") as run:

            def mutate(*args, **kwargs):
                self.config.write_bytes(b"")
                (args[2] / "output.csv").touch()
                return sim.read(Path(old["file"]).with_name("results.json"))

            run.side_effect = mutate
            with self.assertRaisesRegex(ValueError, "changed during"):
                self.invoke()
        self.assertEqual(len(list((self.folder / "out").iterdir())), 2)

    def test_result_contract(self):
        valid = {
            "engine": "example",
            "metrics": {"N": 1},
            "checks": {"balance": True},
            "assumptions": ["static"],
            "limitations": ["one axis"],
        }
        for change in (
            {"checks": {"missing": False}},
            {"metrics": {"N": True}},
            {"extra": [float("inf")]},
            {"limitations": []},
            {"assumptions": "x"},
            {"engine": ""},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                sim.check_result(valid | change)

    def test_stock_rebuild_uses_step_volume_and_retains_interfaces(self):
        self.invoke("--study", "optimization", "--init")
        before = sim.inventory(self.folder)
        path = Path(self.invoke("--study", "optimization")["file"])
        self.assertTrue(self.invoke("--study", "optimization", "--check")["ok"])
        data = sim.read(path.with_name("results.json"))
        self.assertEqual(data["candidate_mm"], 3)
        self.assertAlmostEqual(data["metrics"]["Mass reduction (%)"], 40)
        self.assertAlmostEqual(
            data["metrics"]["Continuous beam minimum (mm)"], 2.913622, places=5
        )
        mass = (
            sim.read(self.source / "checks.json")["checks"]["step"]["volume_mm3"]
            * 0.0027
        )
        self.assertAlmostEqual(data["baseline"]["mass_g"], mass)
        self.assertTrue(path.with_name("candidate.step").is_file())
        expected = core.read_toml(self.folder / "design.toml")
        expected["dimensions"]["height_mm"] = 3
        self.assertEqual(expected, core.read_toml(path.with_name("candidate.toml")))
        self.assertEqual(before, sim.revisions.hashes(self.folder, before))
        self.assertIn("Provisional", data["warnings"][0])

    def test_no_candidate_when_limits_exceeded(self):
        c = core.read_toml(sim.template("optimization"))
        dest = self.folder / "test"
        dest.mkdir()
        result = optimization.run(c | {"load_n": 1000}, self.source, dest)
        self.assertIsNone(result["candidate_mm"])
        self.assertFalse((dest / "candidate.step").exists())
        self.assertTrue(result["warnings"])

    def test_withhold_when_factored_fem_stress_too_high(self):
        c = core.read_toml(sim.template("optimization"))
        dest = self.folder / "test"
        dest.mkdir()
        result = {
            "engine": "fixture",
            "tip_displacement_mm": 0.1,
            "peak_stress_mpa": 144,
            "yield_ratio": 0.6,
            "displacement_ratio": 0.34,
        }
        with patch.object(optimization, "fem", return_value=result) as fem:
            study = optimization.run(c, self.source, dest, native=True)
        self.assertEqual(fem.call_count, 2)
        self.assertIsNone(study["candidate_mm"])
        self.assertIn("Withheld", study["warnings"][-1])
        self.assertFalse((dest / "candidate.step").exists())

    def test_stock_ranges(self):
        c = core.read_toml(sim.template("optimization"))
        for change in (
            {"gauges_mm": [1, 1]},
            {"gauges_mm": [True, 4]},
            {"density_kg_m3": 0},
            {"yield_factor": 0.9},
            {"extra": 1},
            {"material": "x\ny"},
            {"load_n": float("nan")},
            {"young_mpa": 20},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                optimization.settings(c | change)

    def test_explicit_tools_and_fail_closed(self):
        with patch("os.environ", dict(os.environ, CAD_CCX=sys.executable)):
            self.assertEqual(tools.command("ccx"), [sys.executable])
        with self.assertRaises(ValueError):
            tools.command("custom-script")
        with (
            patch("os.environ", {}),
            patch.object(tools.apps, "locate", return_value=None),
            patch("shutil.which", return_value=None),
            self.assertRaisesRegex(ValueError, "CAD_GMSH"),
        ):
            tools.command("gmsh")
