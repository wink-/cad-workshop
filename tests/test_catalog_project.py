"""Read-only project suggestions based on real CAD and cut revisions."""

import csv
import hashlib
import json
import unittest
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests import fixtures
from workshop import core, cutting, wood
from workshop.catalog.project import demand, demand_for
from workshop.parts.catalog import hardware


class CatalogProjectTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="catalog projects ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.home = cls.root / "projects"
        data = core.read_toml(core.ROOT / "library/catalog/stock.toml")
        cls.catalog = {item["id"]: item for item in data["items"]}
        cls.catalog["M4"] = {
            "id": "M4",
            "category": "fastener",
            "dimensions": asdict(hardware()["M4"]),
        }
        for name, kind, kwargs in (
            ("shed", "building", {"cutting_kwargs": {}}),
            ("bench", "wood", {"family": "workbench", "cutting_kwargs": {}}),
            ("case", "cabinet", {"cutting_kwargs": {"kerf_mm": 3, "trim_mm": 8}}),
            ("flange", "part", {"part": "flange"}),
            ("coupon", "part", {"part": "coupon"}),
        ):
            fixtures.copy_built(cls.home, kind, name, **kwargs)
        cls.case_cut = next((cls.home / "case/out").glob("cutting-*Z"))
        core.new_project("plan", "rooms", base=cls.home)

    def plan(self, name, items=None):
        with patch.object(core, "ROOT", self.root):
            result = demand(name, self.catalog if items is None else items)
        self.assertEqual(result["project"], name)
        self.assertTrue(result["revision"])
        for row in result["lines"]:
            self.assertIs(type(row["quantity"]), int)
            self.assertGreater(row["quantity"], 0)
            self.assertTrue(row["reason"])
        json.dumps(result, allow_nan=False)
        return result

    def test_mixed_full_stock_and_fitting_counts(self):
        result = self.plan("bench")
        self.assertEqual(result["kind"], "wood")
        lines = {line["id"]: line for line in result["lines"]}
        for category, expected in (("lumber", 8), ("sheet", 9), ("cabinet", 52)):
            self.assertEqual(
                sum(
                    row["quantity"]
                    for uid, row in lines.items()
                    if self.catalog[uid]["category"] == category
                ),
                expected,
            )
        self.assertEqual(lines["slide"]["quantity"], 4)
        self.assertEqual(lines["shelf-pin"]["quantity"], 8)
        self.assertNotIn("slide-450", lines)
        self.assertEqual(lines["spf-2x4-12ft"]["length_mm"], 3657.6)
        self.assertEqual(lines["spf-2x4-10ft"]["quantity"], 5)
        self.assertEqual(lines["spf-2x4-12ft"]["quantity"], 3)
        panel = lines["birch-ply-18-4x8"]
        self.assertEqual(
            (panel["length_mm"], panel["width_mm"], panel["grain"]),
            (2438.4, 1219.2, True),
        )
        self.assertFalse(lines["hardboard-6-4x8"]["grain"])

    def test_slide_sizes_survive_build_cut_and_catalog_matching(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "drawers"
            folder.mkdir()
            (folder / "src").mkdir()
            design = wood.starter("drawers", "workshop").replace(
                "slide_length_mm = 500", "slide_length_mm = [500, 500, 450, 400]"
            )
            (folder / "design.toml").write_text(design, encoding="utf8")
            build, _ = wood.build(folder)
            cut, report = cutting.build(folder)
            with (build / "hardware.csv").open(encoding="utf8") as f:
                lengths = {
                    row["id"]: float(row["length_mm"])
                    for row in csv.DictReader(f) if row["kind"] == "slide"
                }
            self.assertEqual(len(lengths), 8)
            self.assertEqual(lengths["case-right-slide-04"], 400)
            with (cut / "shopping.csv").open(encoding="utf8") as f:
                rails = [row for row in csv.DictReader(f) if row["group"] == "slide"]
            self.assertEqual(
                [(float(r["x_mm"]), int(r["quantity"])) for r in rails],
                [(400, 2), (450, 2), (500, 4)],
            )
            for row in rails:
                for uid in row["ids"].split():
                    self.assertEqual(lengths[uid], float(row["x_mm"]))
            self.assertEqual(report["hardware_count"], 20)
            result = demand_for(folder, self.catalog)
            counts = {line["id"]: line["quantity"] for line in result["lines"]}
            self.assertEqual((counts["slide"], counts["slide-450"]), (4, 2))
            self.assertIn("2 slide fittings (length_mm=400", " ".join(result["warnings"]))

    def test_full_metric_sheets_and_unpriced_scope(self):
        before = {
            p.relative_to(self.home): p.stat().st_mtime_ns for p in self.home.rglob("*")
        }
        result = self.plan("case")
        after = {
            p.relative_to(self.home): p.stat().st_mtime_ns for p in self.home.rglob("*")
        }
        self.assertEqual(before, after)
        self.assertEqual(
            {r["id"]: r["quantity"] for r in result["lines"]},
            {
                "birch-ply-18-2440": 1,
                "hardboard-6-2440": 1,
                "shelf-pin": 12,
                "case-screw": 8,
            },
        )
        warnings = " ".join(result["warnings"])
        for detail in ("tip-restraint", "back-bond", "3 mm kerf", "8 mm trim"):
            self.assertIn(detail, warnings)

    def test_ambiguous_missing_and_wrong_grain(self):
        catalog = deepcopy(self.catalog)
        catalog["birch-ply-18-2440"]["grain"] = False
        catalog["other"] = {**catalog["hardboard-6-2440"], "id": "other"}
        catalog["shelf-pin"]["dimensions"]["pin_diameter_mm"] = 3
        result = self.plan("case", catalog)
        self.assertEqual([r["id"] for r in result["lines"]], ["case-screw"])
        notes = " ".join(result["warnings"])
        self.assertIn("Ambiguous", notes)
        self.assertIn("birch-ply", notes)
        self.assertIn("shelf-pin", notes)
        self.assertFalse(self.plan("case", {})["lines"])

    def test_bore_suggestions_exclude_gauges_and_center(self):
        case = self.plan("flange")
        self.assertEqual([(r["id"], r["quantity"]) for r in case["lines"]], [("M4", 6)])
        self.assertIn("suggestions only", " ".join(case["warnings"]))
        self.assertEqual(self.plan("coupon")["lines"], [])
        self.assertEqual(self.plan("flange", {})["lines"], [])

    def test_changed_source_settings_or_cut_files_rejected(self):
        folder = self.home / "case"
        for file in (
            folder / "design.toml",
            folder / "src/cutting.toml",
            self.case_cut / "stock.csv",
            self.case_cut / "shop.csv",
        ):
            old = file.read_bytes() if file.exists() else None
            try:
                file.write_bytes((old or b"") + b"\nsheet_size_mm=[2550,1250]\n")
                with self.subTest(file=file), self.assertRaises(ValueError):
                    self.plan("case")
            finally:
                if old is None:
                    file.unlink()
                else:
                    file.write_bytes(old)

    def test_missing_and_outdated_plan_rejected(self):
        folder = fixtures.copy_built(self.home, "wood", "joint", family="dowel")
        with self.assertRaisesRegex(ValueError, "cad cut"):
            self.plan("joint")
        cutting.build(folder)
        self.assertEqual(
            {r["id"]: r["quantity"] for r in self.plan("joint")["lines"]},
            {"dowel-5-16x1p5-in": 3, "maple-2p5x0p75-8ft": 1},
        )
        core.workflow("wood").build(folder)
        with self.assertRaisesRegex(ValueError, "cad cut"):
            self.plan("joint")

    def test_framing_is_section_only(self):
        folder = self.home / "shed"
        cut_dir = next((folder / "out").glob("cutting-*Z"))
        report = json.loads((cut_dir / "checks.json").read_text(encoding="utf8"))
        catalog = {k: v for k, v in self.catalog.items() if k.startswith("spf-2x4-")}
        plan = self.plan("shed", catalog)
        count = sum(line["quantity"] for line in plan["lines"])
        self.assertGreater(count, 0)
        self.assertLess(count, report["stock_count"])
        warnings = " ".join(plan["warnings"])
        self.assertIn("Concept framing", warnings)
        self.assertIn("No exact catalog match", warnings)
        self.assertTrue(all(line["id"] in catalog for line in plan["lines"]))

    def test_bore_role_tampering_with_rehashed_schedule(self):
        revision = next((self.home / "coupon/out").glob("build-*Z"))
        bores, checks = revision / "bores.csv", revision / "checks.json"
        original, raw = bores.read_bytes(), checks.read_bytes()
        try:
            changed = original.replace(b"gauge", b"fastener", 1)
            self.assertNotEqual(original, changed)
            bores.write_bytes(changed)
            report = json.loads(raw)
            report["sha256"]["bores.csv"] = hashlib.sha256(changed).hexdigest()
            checks.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.plan("coupon")
        finally:
            bores.write_bytes(original)
            checks.write_bytes(raw)

    def test_unsupported_project(self):
        with self.assertRaisesRegex(ValueError, "Catalog plans"):
            self.plan("rooms")

    def test_imperial_1x_pine_and_handy_panel_matching(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "nightstand"
            folder.mkdir()
            (folder / "src").mkdir()
            (folder / "design.toml").write_text(
                """
name = "nightstand"
kind = "wood"
family = "table"
frame = "explicit"
units = "in"
currency = "USD"
width_in = 20.0
depth_in = 14.5
height_in = 24.0
material = "pine"
thickness_in = 0.75

[[extra_boards]]
id = "top-a"
material = "pine"
origin_in = [0.0, 0.0, 23.25]
size_in = [20.0, 7.25, 0.75]
role = "top"

[[extra_boards]]
id = "top-b"
material = "pine"
origin_in = [0.0, 7.25, 23.25]
size_in = [20.0, 7.25, 0.75]
role = "top"

[[extra_boards]]
id = "leg-fl"
material = "pine"
origin_in = [1.0, 1.0, 0.0]
size_in = [0.75, 1.5, 23.25]
role = "leg"

[[extra_panels]]
id = "drawer-bottom"
material = "hardboard"
origin_in = [2.0, 2.0, 12.0]
size_in = [14.0, 12.0, 0.25]
grain = "none"
role = "drawer-box"
""".strip()
                + "\n",
                encoding="utf8",
            )
            (folder / "src/cutting.toml").write_text(
                """
kerf_in = 0.125
trim_in = 0.25
board_lengths_in = [48, 72, 96]
sheet_size_in = [96, 48]
sheet_sizes_in = [[96, 48], [48, 24], [24, 24]]
rotate = true
currency = "USD"
""".strip()
                + "\n",
                encoding="utf8",
            )
            wood.build(folder)
            cutting.build(folder)
            result = demand_for(folder, self.catalog)
            counts = {line["id"]: line["quantity"] for line in result["lines"]}
            self.assertEqual(
                counts,
                {
                    "pine-1x2-4ft": 1,
                    "pine-1x8-4ft": 1,
                    "hardboard-1-4in-2x2": 1,
                },
            )
            self.assertFalse(
                any("No exact catalog match" in w for w in result["warnings"])
            )
