"""Mass calculations use regenerated nominal STEP evidence and no private project data."""

import json
import math
import shutil
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import core
from workshop.catalog import material, records
from workshop.parts import catalog
from workshop.review import records as rev_records


class MaterialCatalog(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = {}
        for row in records.collection(
            core.read_toml(core.ROOT / "library/catalog/materials.toml")
        ):
            records.insert(cls.items, row)

    def setUp(self):
        tmp = TemporaryDirectory(prefix="Material comparison ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.projects = self.base / "projects"

    def mass(self, name, item):
        with patch.object(core, "ROOT", self.base):
            return material.mass(name, item)

    def test_sources_and_units(self):
        self.assertGreaterEqual(len(self.items), 15)
        for item in self.items.values():
            self.assertEqual(item["category"], "material")
            self.assertIn("https://", item["source"])
            for key in item["properties"]:
                self.assertRegex(key, r"_(kg_m3|gpa|w_m_k|j_kg_k|um_m_k|c)$")
        self.assertEqual(self.items["pla"]["properties"]["density_kg_m3"], 1240)
        self.assertEqual(self.items["white-oak"]["properties"]["density_kg_m3"], 755)
        self.assertEqual(
            self.items["aluminum-6061-t6"]["properties"]["conductivity_w_m_k"], 166
        )

    def test_cube_and_range(self):
        folder = core.new_project("profile", "cube", base=self.projects)
        recipe = core.workflow("profile").source(
            "cube", [[0, 0], [10, 0], [10, 10], [0, 10]], [], 10
        )
        (folder / "design.toml").write_text(recipe, encoding="utf8")
        dest, report = core.workflow("profile").build(folder)
        result = self.mass("cube", self.items["glass-common"])
        self.assertEqual(result["revision"], dest.name)
        self.assertEqual(result["step_sha256"], report["sha256"]["model.step"])
        self.assertEqual(result["volume_mm3"], 1000)
        self.assertAlmostEqual(result["mass_g"], 2.6)
        self.assertAlmostEqual(result["mass_low_g"], 2.4)
        self.assertAlmostEqual(result["mass_high_g"], 2.8)
        json.dumps(result, allow_nan=False)
        self.assertAlmostEqual(self.mass("cube", self.items["copper"])["mass_g"], 8.96)

    def test_compensated_bore_uses_nominal_volume(self):
        folder = core.new_project("part", "ring", base=self.projects, part="spacer")
        printer = replace(catalog.profile("generic-pla"), hole_correction_mm=0.2)
        with patch.object(catalog, "profile", return_value=printer):
            _, report = core.workflow("part").build(folder, "corrected")
            result = self.mass("ring", self.items["pla"])
        volume = math.pi * (12**2 - 4.5**2) * 10 / 4
        self.assertAlmostEqual(result["volume_mm3"], volume, places=5)
        self.assertAlmostEqual(result["mass_g"], volume * 0.00124)
        self.assertNotEqual(result["volume_mm3"], report["checks"]["3mf"]["volume_mm3"])

    def test_custom_and_stale_or_tampered_build(self):
        folder = core.new_project("custom", "tray", base=self.projects)
        item = self.items["steel-1018"]
        with self.assertRaises(ValueError):
            self.mass("tray", item)
        shutil.rmtree(folder)
        folder = fixtures.copy_built(self.projects, "custom", "tray")
        rec = rev_records.read(folder)
        dest, report = rec.directory, rec.report
        self.assertEqual(
            self.mass("tray", item)["volume_mm3"],
            report["checks"]["step"]["volume_mm3"],
        )
        design = folder / "design.toml"
        raw = design.read_bytes()
        design.write_bytes(raw + b"\n")
        with self.assertRaisesRegex(ValueError, "Design changed"):
            self.mass("tray", item)
        design.write_bytes(raw)
        data = dest / "checks.json"
        report["checks"]["step"]["volume_mm3"] += 1
        data.write_text(json.dumps(report), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Validation report"):
            self.mass("tray", item)

    def test_reject_wrong_category_density_and_design(self):
        item = self.items["pla"]
        for density in (0, -1, True, float("inf"), float("nan"), "1.24"):
            with self.assertRaisesRegex(ValueError, "density"):
                self.mass("invalid", item | {"properties": {"density_kg_m3": density}})
        with self.assertRaisesRegex(ValueError, "material"):
            self.mass("invalid", item | {"category": "bearing"})
        core.new_project("plan", "rooms", base=self.projects)
        with self.assertRaisesRegex(ValueError, "Mass requires"):
            self.mass("rooms", item)
