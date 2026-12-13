"""Development, formed geometry, layer separation and rejected shop settings."""

import csv
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import ezdxf
import numpy as np
from build123d import import_step

from workshop import core, evidence
from workshop.manufacturing import sheetmetal
from workshop.manufacturing.sheetmetal import exchange, plan, read_web


class SheetMetalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="metal job ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.folder = core.new_project(
            "part", "plate", base=cls.root, part="plate", fastener="M4"
        )
        workflow = core.workflow("part")
        workflow.build(cls.folder, "generic-pla")
        cls.source = workflow.validate(cls.folder)[0]
        cls.web = read_web(cls.source)
        cls.settings = core.read_toml(
            core.ROOT / "examples/manufacturing/sheetmetal.toml"
        )
        cls.output = cls.root / "two sides"
        cls.output.mkdir()
        cls.result = sheetmetal.run(cls.settings, cls.source, cls.output)

    def test_reference_dimensions(self):
        evidence.check_result(self.result, require_engine=False)
        p = plan(self.settings, self.web)
        # Outer chain = 35 + 80 + 35. Neutral radius = 5 + 0.42 * 5.
        allowance = math.pi * 7.1 / 2
        self.assertAlmostEqual(p.allowance, allowance)
        self.assertAlmostEqual(p.deduction, 20 - allowance)
        self.assertAlmostEqual(p.depth(), 150 - 2 * (20 - allowance))
        self.assertAlmostEqual(p.cut_length, 472.57520998149)
        self.assertEqual(p.span, 70)
        self.assertAlmostEqual(
            self.result["metrics"]["Net blank area (mm²)"], 9676.2941139387
        )
        for name, dims in [("flat", (80, 132.3053078405, 5)), ("folded", (80, 80, 35))]:
            body = import_step(self.output / (name + ".step"))
            self.assertEqual(len(body.solids()), 1)
            self.assertTrue(body.is_valid)
            np.testing.assert_allclose(list(body.bounding_box().size), dims, atol=1e-6)
        self.assertTrue((self.output / "folded.html").is_file())
        ElementTree.parse(self.output / "preview.svg")
        core.workflow("part").validate(self.folder)

    def test_dimensions_and_clearance_in_schedules(self):
        with (self.output / "holes.csv").open() as stream:
            holes = list(csv.DictReader(stream))
        self.assertEqual(len(holes), 4)
        for h in holes:
            self.assertAlmostEqual(float(h["diameter_mm"]), 4.5)
            self.assertAlmostEqual(float(h["upper_mm"]), 4.6)
            self.assertAlmostEqual(float(h["minimum_gap_mm"]), 30 - 15 - 2.3)
        with (self.output / "bends.csv").open() as stream:
            bends = list(csv.DictReader(stream))
        self.assertEqual([b["edge"] for b in bends], ["Y-", "Y+"])
        for side, row in zip((-1, 1), bends, strict=True):
            self.assertEqual(row["direction"], "UP")
            self.assertEqual(float(row["web_tangent_y_mm"]), side * 30)
            self.assertAlmostEqual(float(row["line_y_mm"]), side * 35.57632696)
            self.assertAlmostEqual(float(row["free_edge_y_mm"]), side * 66.15265392)

    def test_dxf_cut_only_and_annotated(self):
        for name, lines in [("cut.dxf", 0), ("flat.dxf", 2)]:
            doc = ezdxf.readfile(self.output / name)
            self.assertEqual(doc.units, ezdxf.units.MM)
            entities = doc.modelspace()
            self.assertEqual(len(entities.query("CIRCLE")), 4)
            outline = entities.query("LWPOLYLINE").first
            self.assertTrue(outline.closed)
            curves = [e for e in outline.virtual_entities() if e.dxftype() == "ARC"]
            self.assertEqual(len(curves), 4)
            for arc in curves:
                self.assertAlmostEqual(arc.dxf.radius, 5)
            self.assertEqual(len(entities.query("LINE")), lines)
            for item in entities:
                self.assertEqual(
                    item.dxf.layer, "BEND_UP" if item.dxftype() == "LINE" else "CUT"
                )

    def test_k_factor_moves_flat_and_preserves_folded(self):
        a = plan(self.settings | {"k_factor": 0.3}, self.web)
        b = plan(self.settings | {"k_factor": 0.5}, self.web)
        self.assertEqual(a.limits(True), b.limits(True))
        self.assertAlmostEqual(b.depth() - a.depth(), math.pi)
        self.assertAlmostEqual(b.volume(False), b.volume(True))
        self.assertGreater(a.volume(True), a.volume(False))

    def test_one_sided_and_unequal_legs_keep_datum(self):
        for neg, pos, expected in [
            (20, 0, (-40, 25, 30)),
            (0, 23, (-25, 40, 33)),
            (15, 32, (-40, 40, 42)),
        ]:
            with self.subTest(neg=neg, pos=pos):
                config = self.settings | {
                    "negative_y_leg_mm": neg,
                    "positive_y_leg_mm": pos,
                }
                out = self.root / f"case {neg} {pos}"
                out.mkdir()
                report = sheetmetal.run(config, self.source, out)
                folded = import_step(out / "folded.step").bounding_box()
                np.testing.assert_allclose(
                    (folded.min.Y, folded.max.Y, folded.max.Z), expected
                )
                self.assertEqual(
                    report["metrics"]["Bends"], int(neg > 0) + int(pos > 0)
                )
                flat = import_step(out / "flat.step").bounding_box()
                for side, leg, y in [(-1, neg, flat.min.Y), (1, pos, flat.max.Y)]:
                    self.assertAlmostEqual(
                        side * y, 30 + 11.15265392024 + leg if leg else 25
                    )

    def test_inspection_rejects_wrong_units_bends_and_lost_holes(self):
        p = plan(self.settings, self.web)
        path = self.root / "modified.dxf"
        for issue in ("units", "bore", "bend"):
            doc = ezdxf.readfile(self.output / "flat.dxf")
            if issue == "units":
                doc.units = ezdxf.units.IN
            elif issue == "bore":
                doc.modelspace().query("CIRCLE").first.dxf.radius = 2.5
            else:
                doc.modelspace().query("LINE").first.dxf.layer = "CUT"
            doc.saveas(path)
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                exchange.inspect_dxf(path, p, True)
        with self.assertRaisesRegex(ValueError, "dimensions"):
            exchange.inspect_step(self.output / "flat.step", p, True)

    def test_reject_invalid_and_marginal_settings(self):
        for change in [
            {"k_factor": True},
            {"k_factor": float("nan")},
            {"k_factor": 0.51},
            {"positive_y_leg_mm": -1},
            {"negative_y_leg_mm": 0, "positive_y_leg_mm": 0},
            {"positive_y_leg_mm": 14.99},
            {"inside_radius_mm": 4.99},
            {"material": "<foreignObject>"},
            {"landing_mm": 4.9},
            {"angle": 45},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan(self.settings | change, self.web)
        # Nominal diameter leaves 12.75 mm. Maximum diameter leaves only 12.70.
        with self.assertRaisesRegex(ValueError, "Hole 1"):
            plan(self.settings | {"minimum_hole_gap_mm": 12.71}, self.web)
        plan(self.settings | {"minimum_hole_gap_mm": 12.7}, self.web)

    def test_require_plate(self):
        fake = self.root / "spacer"
        fake.mkdir()
        (fake / "design.toml").write_text('part="spacer"\n')
        with self.assertRaisesRegex(ValueError, "plate"):
            read_web(fake)
