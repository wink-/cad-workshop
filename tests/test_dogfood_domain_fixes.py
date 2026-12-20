"""Cross-domain simulation coverage for buildings and actionable error guidance."""

import csv
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from tests import fixtures
from workshop import core
from workshop import manufacturing as mfg
from workshop import simulation as sim
from workshop.simulation import structural


class BuildingSimulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="building-sim-")
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        cls.building_master = fixtures.copy_built(
            cls.base / "original", "building", "test-shed"
        )

    def _copy(self, name="test-shed"):
        tmp = TemporaryDirectory(dir=self.base)
        self.addCleanup(tmp.cleanup)
        return shutil.copytree(self.building_master, Path(tmp.name) / name)

    def test_building_thermal_round_trip(self):
        folder = self._copy()
        init = sim.project_run(folder, "thermal", init=True)
        self.assertTrue(init["ok"])
        run = sim.project_run(folder, "thermal")
        self.assertTrue(run["ok"])
        self.assertGreater(run["metrics"]["Net opaque wall area (m²)"], 0)
        self.assertGreater(run["metrics"]["Outward heat flow (W)"], 0)
        self.assertTrue(all(run["checks"].values()))
        self.assertTrue(
            any("conceptual" in w.lower() for w in run["warnings"]),
            run["warnings"],
        )
        html_path = Path(run["file"])
        self.assertTrue(html_path.is_file())
        ElementTree.parse(html_path.with_name("plot.svg"))
        checked = sim.project_run(folder, "thermal", check=True)
        self.assertEqual(checked["metrics"], run["metrics"])
        with html_path.with_name("wall-heat.csv").open(encoding="utf8") as f:
            wall_rows = list(csv.DictReader(f))
        self.assertEqual(
            {row["wall"] for row in wall_rows}, {"south", "north", "west", "east"}
        )

    def test_building_energy_round_trip(self):
        folder = self._copy()
        init = sim.project_run(folder, "energy", init=True)
        self.assertTrue(init["ok"])
        run = sim.project_run(folder, "energy")
        self.assertTrue(run["ok"])
        self.assertGreater(run["metrics"]["Conditioned net area (m²)"], 0)
        self.assertGreater(
            run["metrics"]["Outdoor heat transfer including air (W/K)"], 0
        )
        self.assertGreater(run["metrics"]["Winter heating (kWh/day)"], 0)
        self.assertGreater(run["metrics"]["Summer cooling (kWh/day)"], 0)
        self.assertTrue(all(run["checks"].values()))
        html_path = Path(run["file"])
        self.assertTrue(html_path.is_file())
        idf = html_path.with_name("model.idf").read_text(encoding="ascii")
        self.assertEqual(idf.count("BuildingSurface:Detailed,"), 6)
        ElementTree.parse(html_path.with_name("plot.svg"))
        checked = sim.project_run(folder, "energy", check=True)
        self.assertEqual(checked["metrics"], run["metrics"])

    def test_building_excludes_interior_partition_and_supports_mm(self):
        with TemporaryDirectory(dir=self.base) as tmp:
            root = Path(tmp)
            folder = core.new_project("building", "mm-shed", base=root, units="mm")
            text = (folder / "design.toml").read_text(encoding="utf8")
            # Add an interior divider wall running north-south with a door,
            # placed at x = 1750.0 mm clear of D1 (610-1524), W3 (1981-2896), and W1 (2896-3810).
            divider = (
                '  { id = "divider", start = [1750.0, 44.45], '
                'end = [1750.0, 3613.15], thickness = 88.9 },\n'
            )
            inner_door = (
                '  { id = "D2", wall = "divider", offset = 1000.0, '
                'width = 812.8, height = 2032.0, hinge = "start", swing = "left" },\n'
            )
            text = text.replace("walls = [\n", "walls = [\n" + divider, 1)
            text = text.replace("doors = [\n", "doors = [\n" + inner_door, 1)
            text = text.replace(
                'rooms = [\n  { name = "Workshop", at = [2438.4, 1828.8] },\n]',
                'rooms = [\n  { name = "West", at = [900.0, 2600.0] },\n  { name = "East", at = [3300.0, 1828.8] },\n]',
            )
            (folder / "design.toml").write_text(text, encoding="utf8")
            core.workflow("building").build(folder)

            sim.project_run(folder, "thermal", init=True)
            t_run = sim.project_run(folder, "thermal")
            with Path(t_run["file"]).with_name("wall-heat.csv").open(
                encoding="utf8"
            ) as f:
                t_walls = {r["wall"] for r in csv.DictReader(f)}
            self.assertEqual(t_walls, {"south", "north", "west", "east"})

            sim.project_run(folder, "energy", init=True)
            e_run = sim.project_run(folder, "energy")
            with Path(e_run["file"]).with_name("envelope.csv").open(
                encoding="utf8"
            ) as f:
                env_rows = list(csv.DictReader(f))
            self.assertNotIn("divider", {r["boundary"] for r in env_rows})
            self.assertEqual(
                {r["boundary"] for r in env_rows if r["assembly"] == "wall"},
                {"south", "north", "west", "east"},
            )


class ActionableErrorGuidanceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="guidance-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_router_on_wood_guidance(self):
        wood = core.new_project("wood", "bench", base=self.root)
        with self.assertRaisesRegex(
            ValueError,
            r"for woodworking 1:1 router templates, run: cad templates <name> --all",
        ):
            mfg.project_run(wood, "router", init=True)

    def test_sheetmetal_on_flange_guidance(self):
        flange = core.new_project("part", "pipe-flange", base=self.root, part="flange")
        with self.assertRaisesRegex(
            ValueError,
            r"Sheet metal requires a plate web \(start with: cad new sheetmetal <name>\)",
        ):
            mfg.project_run(flange, "sheetmetal", init=True)

    def test_structural_on_wood_guidance(self):
        wood = core.new_project("wood", "desk", base=self.root)
        with self.assertRaisesRegex(
            ValueError, r"woodworking frame checks run during cad validate"
        ):
            sim.project_run(wood, "structural", init=True)

    def test_structural_on_cylindrical_flange_guidance(self):
        flange = fixtures.copy_built(self.root, "part", "flange", part="flange")
        step = max((flange / "out").glob("build-*Z")) / "model.step"
        with self.assertRaises(ValueError) as ctx:
            structural.geometry(step)
        message = str(ctx.exception)
        self.assertIn("flat faces", message)
        self.assertIn("plate/coupon for cylindrical flanges/spacers", message)

    def test_mortise_tenon_accepts_appearance_table(self):
        from workshop import wood

        folder = core.new_project("wood", "mt-walnut", base=self.root, family="mortise-tenon")
        toml_path = folder / "design.toml"
        toml_path.write_text(
            toml_path.read_text(encoding="utf-8") + '\n[appearance]\nfinish = "walnut"\n',
            encoding="utf-8",
        )
        job = wood.parse(core.read_toml(toml_path))
        self.assertIsNotNone(job.appearance)
        self.assertEqual(job.appearance["finish"], "natural")
        self.assertEqual(job.appearance["frame_color"], "walnut")

    def test_cnc_init_autosizes_flute_for_tall_spacer_and_packs(self):
        import tomllib

        folder = core.new_project("part", "tall-spacer", base=self.root, part="spacer", fastener="M8")
        toml_path = folder / "design.toml"
        txt = toml_path.read_text(encoding="utf-8").replace("outside_mm = 17", "outside_mm = 20").replace("height_mm = 10", "height_mm = 22")
        toml_path.write_text(txt, encoding="utf-8")
        core.workflow("part").build(folder, "generic-pla")
        init = mfg.project_run(folder, "cnc", init=True)
        cfg = tomllib.loads(Path(init["file"]).read_text(encoding="utf-8"))
        self.assertGreaterEqual(cfg["flute_mm"], 24)
        self.assertGreaterEqual(cfg["stickout_mm"], cfg["flute_mm"] + 6)
        packed = mfg.project_run(folder, "cnc", pack=True)
        self.assertTrue(packed["ok"])

        # Explicit insufficient flute error names the fields to raise
        Path(init["file"]).write_text(
            Path(init["file"]).read_text(encoding="utf-8").replace(f"flute_mm = {cfg['flute_mm']}", "flute_mm = 10"),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, r"Insufficient flute length.*flute_mm and stickout_mm"):
            mfg.project_run(folder, "cnc", pack=True)

    def test_router_nonconvex_and_airflow_custom_hints(self):
        link = core.new_project("profile", "l-link", base=self.root)
        (link / "design.toml").write_text(
            """name = "l-link"
kind = "profile"
units = "mm"
profile = "generic-pla"
scale = 1.0
thickness_mm = 3.0
outline_mm = [[0, 0], [100, 0], [100, 28], [36, 28], [36, 80], [0, 80]]
holes_mm = [[14, 14, 6], [86, 14, 6], [18, 66, 6]]
""",
            encoding="utf-8",
        )
        core.workflow("profile").build(link)
        mfg.project_run(link, "router", init=True)
        with self.assertRaisesRegex(ValueError, r"Choose a convex pocket silhouette.*--process laser"):
            mfg.project_run(link, "router", pack=True)

        custom = core.new_project("custom", "manifold", base=self.root)
        with self.assertRaisesRegex(ValueError, r"airflow requires a project of type part.*circular through-bores"):
            sim.project_run(custom, "airflow", init=True)

    def test_building_motion_study_imperial_and_metric(self):
        for name, units in (("bldg-motion-in", "in"), ("bldg-motion-mm", "mm")):
            with self.subTest(units=units):
                plan = core.new_project("plan", f"{name}-p", base=self.root, units=units)
                core.workflow("plan").build(plan)
                folder = core.new_project("building", name, base=self.root, from_plan=f"{name}-p")
                core.workflow("building").build(folder)
                sim.project_run(folder, "motion", init=True)
                res = sim.project_run(folder, "motion")
                self.assertTrue(res["ok"])
                self.assertGreater(res["metrics"]["Time to target (s)"], 0)
                chk = sim.project_run(folder, "motion", check=True)
                self.assertTrue(chk["ok"])
