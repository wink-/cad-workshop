"""End-to-end checks spanning the woodworking, review and delivery workflows."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import core, cutting, desk, revisions, variants, wood
from workshop.review import model, records
from workshop.wood import templates


class WoodWorkflow(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="CAD wood ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_default_workbench(self):
        project = core.new_project("wood", "sample", base=self.root)
        design = core.read_toml(project / "design.toml")
        self.assertEqual(design["units"], "in")
        self.assertEqual(design["width_in"], 144)
        self.assertEqual(design["stock_preset"], "baltic-birch-18")
        self.assertNotIn("width_mm", design)
        path, report = core.workflow("wood").build(project)
        self.assertEqual(report["size_mm"], [3657.6, 762, 914.4])
        self.assertEqual((report["panels"], report["boards"]), (33, 27))
        self.assertEqual(report["hardware_count"], 52)
        checks = report["checks"]
        self.assertEqual(checks["step_solids"], 60)
        self.assertEqual(checks["assembly_pieces"], 60)
        self.assertEqual(checks["verified_operations"], 136)
        self.assertEqual(checks["dxf_operations"], 136)
        self.assertEqual(checks["clashes"], 0)
        self.assertEqual(
            len(records.describe(records.read(project))["features"]), 60 + 136 + 52
        )
        self.assertIn("bay-01-left", (path / "model.html").read_text(encoding="utf-8"))
        _, estimate = cutting.build(project)
        self.assertEqual(estimate["estimated_cost"], 809.72)
        self.assertEqual(estimate["sheets"]["stock_count"], 9)
        self.assertEqual(estimate["boards"]["stock_count"], 8)

    def test_joint_portfolio_and_variants(self):
        project = core.new_project("wood", "joint", base=self.root, family="dowel")
        built = wood.build(project)
        self.assertEqual(wood.validate(project), built)
        items, _ = model.bodies(records.read(project))
        self.assertEqual(
            [i.name for i in items],
            [p.id for p in wood.parse(core.read_toml(project / "design.toml")).pieces],
        )
        viewer = model.inspection(project, False)
        self.assertIn(items[0].name, Path(viewer["viewer"]).read_text(encoding="utf8"))
        cutting.build(project)
        guide, _ = templates.build(project, paper="letter")
        with patch.object(core, "ROOT", self.root):
            portfolio, rows = desk.build(
                ["joint"], portable=True, sample_root=self.root
            )
        self.assertEqual(rows[0]["state"], "Current")
        self.assertEqual(len(rows[0]["groups"]), 3)
        contents = (portfolio / "index.html").read_text(encoding="utf8")
        for name in ("templates.pdf", "assembly.pdf", "shopping.csv", "machining.dxf"):
            self.assertIn(name, contents)
            self.assertEqual(len(list(portfolio.rglob(name))), 1)
        _, report = variants.build(project, "dowel_count", ["2", "4"])
        self.assertTrue(report["passed"], report)
        self.assertEqual(
            [x["metrics"]["costs"]["hardware"] for x in report["options"]], [0.3, 0.6]
        )
        self.assertEqual(wood.validate(project), built)
        (guide / "templates.pdf").write_bytes(b"invalid")
        stale = desk.snapshot("joint", None, {}, self.root)
        self.assertEqual(stale["state"], "Review")
        self.assertEqual(len(stale["groups"]), 2)

    def test_changed_schedule_even_with_refreshed_digest(self):
        project = core.new_project("wood", "fit", base=self.root, family="dado")
        path, report = wood.build(project)
        (path / "operations.csv").write_bytes(b"")
        report["sha256"] = revisions.hashes(path, wood.FILES)
        (path / "checks.json").write_text(json.dumps(report), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Incorrect schedule"):
            wood.validate(project)

    def test_explicit_compact_fixture_wide_wall_and_cleat_chamfer(self):
        project = core.new_project("wood", "cleat", base=self.root, family="workbench")
        toml = """name = "cleat"
kind = "wood"
units = "in"
currency = "USD"
family = "workbench"
frame = "explicit"
material = "birch-ply"
stock_preset = "us-ply-23-32"
width_in = 192.0
depth_in = 4.5
height_in = 10.0

[[extra_panels]]
id = "wall-cleat"
material = "birch-ply"
origin_in = [0.0, 0.0, 0.0]
size_in = [192.0, 0.71875, 3.5]

[[edge_profiles]]
id = "cleat-bevel-45"
piece = "wall-cleat"
face = "y-"
edges = ["z+"]
kind = "chamfer"
size_in = 0.6875
"""
        (project / "design.toml").write_text(toml, encoding="utf8")
        path, report = wood.build(project)
        self.assertEqual(report["checks"]["step_solids"], 1)
        self.assertEqual(report["checks"]["clashes"], 0)
        self.assertEqual(report["checks"]["verified_edge_profiles"], 1)
        self.assertTrue((path / "model.step").exists())
        self.assertGreater((path / "model.step").stat().st_size, 0)
        self.assertEqual(wood.validate(project)[1]["checks"]["step_solids"], 1)

    def test_explicit_workshop_and_garage_families(self):
        for fam, expected_title in (("workshop", "Workshop assembly"), ("garage", "Garage assembly")):
            project = core.new_project("wood", f"exp-{fam}", base=self.root, family="workbench")
            toml = f"""name = "exp-{fam}"
kind = "wood"
units = "in"
currency = "USD"
family = "{fam}"
frame = "explicit"
material = "birch-ply"
stock_preset = "us-ply-23-32"
width_in = 24.0
depth_in = 5.0
height_in = 12.0

[[extra_panels]]
id = "cleat-top"
material = "birch-ply"
origin_in = [0.0, 0.0, 8.5]
size_in = [24.0, 0.71875, 3.5]

[[edge_profiles]]
id = "cleat-bevel"
piece = "cleat-top"
face = "y+"
edges = ["z-"]
kind = "chamfer"
size_in = 0.6875
"""
            (project / "design.toml").write_text(toml, encoding="utf8")
            path, report = wood.build(project)
            self.assertEqual(report["family"], fam)
            self.assertEqual(report["checks"]["step_solids"], 1)
            self.assertEqual(report["checks"]["verified_edge_profiles"], 1)
            self.assertIn(expected_title, (path / "assembly.html").read_text(encoding="utf8"))
            self.assertEqual(wood.validate(project)[1]["checks"]["clashes"], 0)


