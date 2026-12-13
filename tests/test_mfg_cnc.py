"""Independent checks on fixture geometry, stock removal and blocked setups."""

import csv
import json
import math
import tempfile
import tomllib
import unittest
from pathlib import Path
from xml.etree import ElementTree

import ezdxf
from build123d import export_step

from workshop import profile
from workshop.manufacturing import cnc
from workshop.parts import catalog, design, geometry
from workshop.review.delta import step_solids

CONFIG = Path(__file__).resolve().parents[1] / "examples/manufacturing/cnc.toml"


class CNCSetupTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "checked source"
        self.output = self.root / "milling setup"
        self.source.mkdir()
        self.output.mkdir()
        self.config = tomllib.loads(CONFIG.read_text(encoding="utf8"))
        self.pattern = profile.starter("pattern")

    def job(self, text):
        (self.source / "design.toml").write_text(text, encoding="utf8")
        (self.source / "checks.json").write_text(
            '{"profile":"generic-pla"}', encoding="utf8"
        )
        part = cnc.layout(self.source)
        self.assertTrue(export_step(geometry.solid(part), self.source / "model.step"))
        return cnc.run(self.config, self.source, self.output)

    def rows(self):
        with (self.output / "operations.csv").open(encoding="utf8", newline="") as f:
            return list(csv.DictReader(f))

    def test_profile_work_origin_and_removed_volume(self):
        report = self.job(self.pattern)
        json.dumps(report, allow_nan=False)
        self.assertEqual(report["cad_to_setup_translation_mm"], [24, 12, -4])
        self.assertTrue(all(v is True for v in report["checks"].values()))
        self.assertIn("skin", report["warnings"][0])
        rows = self.rows()
        self.assertEqual([r["id"] for r in rows], ["H01", "H02", "H03", "P01"])
        self.assertEqual(
            [
                (float(r["x_mm"]), float(r["y_mm"]), float(r["diameter_mm"]))
                for r in rows[:-1]
            ],
            [(36, 27, 5), (92, 27, 5), (64, 34, 12)],
        )
        self.assertEqual([float(r["bottom_z_mm"]) for r in rows], [-4.25] * 3 + [-3.5])
        self.assertEqual(float(rows[-1]["retained_mm"]), 0.5)
        area = math.pi * (2 * 2.5**2 + 6**2)
        perimeter = 80 + 2 * 28 + 56 + 2 * math.hypot(12, 12)
        removed = (perimeter * 3 + math.pi * 9) * 3.5 + area * 4
        self.assertAlmostEqual(
            report["metrics"]["Stock removal (cm³)"], removed / 1000, places=6
        )
        solids = step_solids((self.output / "setup.step").read_bytes())
        self.assertEqual(len(solids), 4)
        expected = [
            128 * 64 * 4 - removed,
            152 * 64 * 12 - area * 0.25,
            20 * 18 * 9,
            20 * 18 * 9,
        ]
        for vol, target in zip(
            sorted(item.volume for item in solids), sorted(expected), strict=True
        ):
            self.assertAlmostEqual(vol, target, places=4)
        ElementTree.parse(self.output / "preview.svg")
        doc = ezdxf.readfile(self.output / "setup.dxf")
        self.assertEqual(doc.units, ezdxf.units.MM)
        self.assertEqual(
            {e.dxf.layer for e in doc.modelspace()},
            {"STOCK", "CLAMP", "PROFILE", "GROOVE_LIMIT", "BORES", "BACKING"},
        )
        self.assertEqual(len(doc.modelspace().query('CIRCLE[layer=="BORES"]')), 3)

    def test_rounded_plate_nominal_and_tolerance(self):
        report = self.job(design.starter("motor", "plate", "M4"))
        self.assertEqual(report["cad_to_setup_translation_mm"], [64, 37, -5])
        rows = self.rows()[:-1]
        self.assertEqual(len(rows), 4)
        self.assertEqual([float(r["x_mm"]) for r in rows], [34, 94] * 2)
        self.assertTrue(all(float(r["tolerance_plus_minus_mm"]) == 0.1 for r in rows))
        self.assertTrue(all(float(r["diameter_mm"]) == 4.5 for r in rows))
        doc = ezdxf.readfile(self.output / "setup.dxf")
        rounded = doc.modelspace().query('ARC[layer=="PROFILE"]')
        self.assertEqual(len(rounded), 4)
        self.assertTrue(all(abs(a.dxf.radius - 5) < 0.001 for a in rounded))

    def test_no_bores_translated_clockwise(self):
        report = self.job(
            profile.source("clear", [(-40, 30), (-40, 70), (40, 70), (40, 30)], [], 3)
        )
        self.assertEqual(report["cad_to_setup_translation_mm"], [64, -18, -3])
        self.assertEqual(report["metrics"]["Backing below deepest cut (mm)"], 12)
        self.assertEqual(len(self.rows()), 1)
        self.assertTrue(any("No bores" in w for w in report["warnings"]))

    def test_exterior_convex_radius_may_be_smaller_than_cutter_radius(self):
        raw = tomllib.loads(design.starter("plate", "plate", "M4"))
        raw["dimensions"]["corner_mm"] = 0.5
        plate = design.layout(raw, catalog.profile("generic-pla"))
        setup = cnc.plan(self.config, plate)
        self.assertEqual(setup.stock, (128, 74, 5))

    def test_inner_sharp_corner_is_inaccessible(self):
        shape = profile.source(
            "recess", [(0, 0), (60, 0), (60, 20), (30, 20), (30, 40), (0, 40)], [], 5
        )
        plate = profile.resolve(tomllib.loads(shape))
        with self.assertRaisesRegex(ValueError, "internal radius"):
            cnc.plan(self.config, plate)

    def test_displaced_bore_is_rejected_even_at_equal_volume(self):
        (self.source / "design.toml").write_text(self.pattern, encoding="utf8")
        changed = tomllib.loads(self.pattern)
        changed["holes_mm"][0][0] += 1
        shifted = profile.resolve(changed)
        self.assertTrue(
            export_step(geometry.solid(shifted), self.source / "model.step")
        )
        with self.assertRaisesRegex(ValueError, "STEP bore placement"):
            cnc.run(self.config, self.source, self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_ring_flange_and_tall_standoff(self):
        report = self.job(design.starter("hub", "flange", "M4"))
        self.assertEqual(report["metrics"]["Milling features"], 8)
        rows = self.rows()
        self.assertEqual(float(rows[0]["diameter_mm"]), 20)
        self.assertEqual(rows[0]["tolerance_plus_minus_mm"], "")
        standoff = design.layout(
            tomllib.loads(design.starter("tall", "standoff", "M4")),
            catalog.profile("generic-pla"),
        )
        with self.assertRaisesRegex(ValueError, "flute length"):
            cnc.plan(self.config, standoff)

    def test_invalid_settings(self):
        plate = profile.resolve(tomllib.loads(self.pattern))
        for override in (
            {"unexpected": 1},
            {"skin_mm": True},
            {"margin_x_mm": -1},
            {"holder_diameter_mm": float("nan")},
            {"tool_diameter_mm": 0},
            {"clamp_height_mm": "1"},
            {"flute_mm": float("inf")},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                cnc.plan(self.config | override, plate)
        del self.config["flute_mm"]
        with self.assertRaises(ValueError):
            cnc.plan(self.config, plate)

    def test_clearance_and_access_failures(self):
        plate = profile.resolve(tomllib.loads(self.pattern))
        for override, message in (
            ({"flute_mm": 4}, "flute length"),
            ({"flute_mm": 5, "stickout_mm": 5}, "tool projection"),
            ({"holder_diameter_mm": 48, "stickout_mm": 13}, "Holder envelope"),
            ({"clamp_length_mm": 65}, "contact length"),
            ({"margin_x_mm": 11}, "clamp"),
            ({"margin_y_mm": 3}, "stock along Y"),
            ({"backing_mm": 2}, "backing"),
            ({"clearance_plane_mm": 10}, "plane"),
            ({"tool_diameter_mm": 5}, "Bore H01"),
            ({"minimum_web_mm": 10}, "web"),
            ({"skin_mm": 4}, "Retaining skin"),
        ):
            with (
                self.subTest(override=override),
                self.assertRaisesRegex(ValueError, message),
            ):
                cnc.plan(self.config | override, plate)

    def test_wide_holder_allowed_if_above_clamps(self):
        plate = profile.resolve(tomllib.loads(self.pattern))
        s = cnc.plan(self.config | {"holder_diameter_mm": 48}, plate)
        self.assertLess(s.clearance["Holder to clamps X gap (mm)"], 0)
        self.assertGreater(s.clearance["Holder to clamps Z gap (mm)"], 2)
