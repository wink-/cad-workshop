"""Exercise exact contours, nesting and rejected jobs against built parts."""

import csv
import json
import math
import shutil
import tempfile
import tomllib
import unittest
from itertools import combinations
from pathlib import Path
from xml.etree import ElementTree

import ezdxf
from build123d import Rectangle, export_step, extrude
from shapely import Polygon

from workshop import core
from workshop.manufacturing import laser
from workshop.manufacturing.laser.geometry import Loop, Pattern

CONFIG = Path(__file__).resolve().parents[1] / "examples/manufacturing/laser.toml"


class LaserJobTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="laser checks ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        profile = core.new_project("profile", "pattern", base=cls.root)
        cls.pattern, _ = core.workflow("profile").build(profile)
        plate = core.new_project("part", "plate", base=cls.root, part="plate")
        cls.plate, _ = core.workflow("part").build(plate, "generic-pla")
        cls.config = tomllib.loads(CONFIG.read_text(encoding="utf8"))

    def setUp(self):
        self.out = self.root / self._testMethodName
        self.out.mkdir()

    def rows(self, name):
        with (self.out / name).open(encoding="utf8", newline="") as stream:
            return list(csv.DictReader(stream))

    def drawing(self, name):
        doc = ezdxf.readfile(self.out / name)
        self.assertEqual(doc.units, ezdxf.units.MM)
        return list(doc.modelspace())

    def test_pattern(self):
        report = laser.run(self.config, self.pattern, self.out)
        self.assertTrue(all(v is True for v in report["checks"].values()))
        metrics = report["metrics"]
        area = 80 * 40 - 12**2 - math.pi * (2 * 2.5**2 + 6**2)
        self.assertAlmostEqual(metrics["Finished area per part (mm²)"], area)
        self.assertEqual(metrics["Closed contours"], 48)
        self.assertAlmostEqual(
            metrics["Stock utilization (%)"], 100 * 12 * area / (300 * 200), places=5
        )
        nominal = self.drawing("nominal.dxf")
        compensated = self.drawing("compensated.dxf")
        self.assertEqual([e.dxf.radius for e in nominal[:3]], [2.5, 2.5, 6])
        self.assertEqual([e.dxf.radius for e in compensated[:3]], [2.4, 2.4, 5.9])
        self.assertEqual(
            [e.dxf.layer for e in nominal], ["CUT_INNER"] * 3 + ["CUT_OUTER"]
        )
        for drawing in (nominal, compensated):
            self.assertTrue(drawing[-1].closed)
        paths = [Polygon(d[-1].get_points("xy")) for d in (nominal, compensated)]
        self.assertAlmostEqual(paths[0].exterior.distance(paths[1].exterior), 0.1)
        self.assertAlmostEqual(
            paths[0].length, 80 + 2 * 28 + 56 + 2 * math.hypot(12, 12)
        )
        length = 12 * (paths[1].length + math.pi * (4.8 * 2 + 11.8))
        self.assertAlmostEqual(metrics["Compensated length (m)"], length / 1000)
        self.assertAlmostEqual(
            float(self.rows("sheets.csv")[0]["centerline_length_mm"]), length
        )
        self.assertAlmostEqual(
            12
            * sum(float(r["compensated_length_mm"]) for r in self.rows("contours.csv")),
            length,
        )
        self.assertEqual(len(self.rows("placements.csv")), 12)
        sheet = self.drawing("sheet-001.dxf")
        self.assertEqual(len(sheet), 48)
        outlines = [Polygon(e.get_points("xy")) for e in sheet[-12:]]
        for a, b in combinations(outlines, 2):
            self.assertGreaterEqual(a.distance(b) + 1e-7, 2.5 + 0.2)
        for outline in outlines:
            left, bottom, right, top = outline.bounds
            self.assertGreaterEqual(
                min(left, bottom, 300 - right, 200 - top) + 1e-7, 5 + 0.1
            )
        ElementTree.parse(self.out / "preview.svg")

    def test_rounded_plate(self):
        laser.run(dict(self.config, quantity=1), self.plate, self.out)
        nominal = self.drawing("nominal.dxf")
        shifted = self.drawing("compensated.dxf")
        self.assertEqual([e.dxf.radius for e in nominal[:-1]], [2.25] * 4)
        for shape, radius in ((nominal, 5), (shifted, 5.1)):
            edges = list(shape[-1].virtual_entities())
            self.assertEqual(len(edges), 8)
            arcs = [e for e in edges if e.dxftype() == "ARC"]
            self.assertEqual(len(arcs), 4)
            for arc in arcs:
                self.assertAlmostEqual(arc.dxf.radius, radius)
                self.assertAlmostEqual(
                    (arc.dxf.end_angle - arc.dxf.start_angle) % 360, 90
                )
        out = self.out / "flat reference.dxf"
        laser.nominal_dxf(self.plate, out)
        self.assertEqual(len(self.drawing(out.name)), 5)
        with self.assertRaisesRegex(ValueError, "already exists"):
            laser.nominal_dxf(self.plate, out)

    def test_rotation_and_exact_margin(self):
        # Only fits at 90 degrees with precisely 2 mm beyond each beam edge.
        config = dict(self.config, quantity=2, sheet_mm=[44.4, 84.4], edge_margin_mm=2)
        for change in ({"rotate": False}, {"sheet_mm": [44.399, 84.4]}):
            with self.assertRaisesRegex(ValueError, "stock"):
                laser.run({**config, **change}, self.pattern, self.out)
        laser.run(config, self.pattern, self.out)
        self.assertEqual(len(self.rows("sheets.csv")), 2)
        for row in self.rows("placements.csv"):
            self.assertEqual(row["turn_ccw_deg"], "90")
            circle = self.drawing(row["sheet"] + ".dxf")[0]
            self.assertAlmostEqual(
                circle.dxf.center.x, float(row["translate_x_mm"]) - 15
            )
            self.assertAlmostEqual(
                circle.dxf.center.y, float(row["translate_y_mm"]) + 12
            )

    def test_strict_settings(self):
        for change in (
            {"quantity": True},
            {"quantity": 101},
            {"rotate": 1},
            {"tool": 1},
            {"kerf_mm": float("nan")},
            {"sheet_mm": [0, 40]},
            {"sheet_mm": "40x80"},
            {"spacing_mm": 0},
            {"min_web_mm": False},
            {"edge_margin_mm": -5},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                laser.run({**self.config, **change}, self.pattern, self.out)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_web_and_hole_loss(self):
        for change, error in (
            ({"min_web_mm": 10}, "web"),
            ({"kerf_mm": 5}, "consumes"),
        ):
            with self.assertRaisesRegex(ValueError, error):
                laser.run({**self.config, **change}, self.pattern, self.out)
        holes = (Loop(((4, 5),), 1), Loop(((6.5, 5),), 1))
        shape = Pattern(Loop(((5, 5),), 5), holes, 2)
        with self.assertRaisesRegex(ValueError, "between holes"):
            shape.compensate(0.2, 0.6)
        self.assertAlmostEqual(shape.compensate(0.2, 0.5).outside.radius, 5.1)

    def test_reject_invalid_contours(self):
        neck = (
            (0, 0),
            (4, 0),
            (4, 4),
            (8, 4),
            (8, 0),
            (12, 0),
            (12, 9),
            (8, 9),
            (8, 5),
            (4, 5),
            (4, 9),
            (0, 9),
        )
        with self.assertRaisesRegex(ValueError, "neck"):
            Pattern(Loop(neck), (), 2).compensate(0.2, 1.5)
        crossed = ((0, 0), (4, 4), (0, 4), (4, 0))
        with self.assertRaisesRegex(ValueError, "simple"):
            Loop(crossed).offset(0.2)
        slit = (
            (0, 0),
            (10, 0),
            (10, 10),
            (5.3, 10),
            (5.3, 6),
            (5, 6),
            (5, 10),
            (0, 10),
        )
        with self.assertRaisesRegex(ValueError, "topology|notch"):
            Pattern(Loop(slit), (), 2).compensate(0.2, 1)

    def test_cad_hole_order_and_target(self):
        source = self.out / "checked input"
        source.mkdir()
        shutil.copyfile(self.pattern / "model.step", source / "model.step")
        data = json.loads((self.pattern / "checks.json").read_bytes())
        data["holes_mm"].reverse()
        (source / "checks.json").write_text(json.dumps(data), encoding="utf8")
        laser.nominal_dxf(source, self.out / "ordered.dxf")
        self.assertEqual(self.drawing("ordered.dxf")[0].dxf.radius, 6)
        data["holes_mm"][0][-1] += 0.1
        (source / "checks.json").write_text(json.dumps(data), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "disagrees"):
            laser.nominal_dxf(source, self.out / "bad.dxf")

    def test_sheared_extrusion_rejected(self):
        slant = extrude(Rectangle(10, 10), amount=5, dir=(1, 0, 1))
        self.assertTrue(export_step(slant, self.out / "model.step"))
        with self.assertRaisesRegex(ValueError, "vertical"):
            laser.nominal_dxf(self.out, self.out / "unsupported.dxf")
