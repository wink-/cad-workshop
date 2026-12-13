"""Raster floor-plan calibration, topology and source-reference checks."""

import json
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from xml.etree import ElementTree

import cv2
import numpy as np

from workshop.capture import capture, check, floorplan
from workshop.plans.model import parse
from workshop.plans.workflow import validate
from workshop.review.access import routes


class PlanTrace(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="plan trace ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "input scan.png"
        floorplan.sample(self.source)

    def scan(self, **opts):
        return floorplan.trace(self.source, name="studio", **opts)

    def write(self, image):
        ok, blob = cv2.imencode(".png", image)
        self.assertTrue(ok)
        self.source.write_bytes(blob.tobytes())

    def test_outside_calibration_and_unclassified_gaps(self):
        original = self.source.read_bytes()
        raw, meta = self.scan(width_mm=7200)
        self.assertEqual(self.scan(mm_per_px=12)[0], raw)
        self.assertEqual(self.scan(width_mm=7200), (raw, meta))
        self.assertEqual(self.source.read_bytes(), original)
        json.dumps(meta, allow_nan=False)
        self.assertEqual(meta["size_px"], [680, 480])
        self.assertEqual(meta["origin_px"], [40, 440])
        self.assertEqual(meta["size_mm"], [7200, 4800])
        self.assertEqual(meta["mm_per_px"], 12)
        plan = parse(tomllib.loads(raw))
        self.assertEqual(plan.bounds, (0, 0, 7200, 4800))
        self.assertEqual(len(plan.rooms), 3)
        self.assertEqual(len(plan.walls), 6)
        self.assertEqual(plan.walls["H2"].thickness, 96)
        self.assertEqual(plan.walls["V2"].start, (4260, 60))
        self.assertEqual(len(meta["gaps"]), 4)
        gap = meta["gaps"][0]
        self.assertEqual(
            (gap["wall"], gap["offset_mm"], gap["width_mm"]), ("H1", 720, 900)
        )
        for gap in meta["gaps"]:
            wall = plan.walls[gap["wall"]]
            for tag, delta in [("start_px", 0), ("end_px", gap["width_mm"])]:
                x, y = wall.at(gap["offset_mm"] + delta)
                self.assertEqual(gap[tag], [40 + x / 12, 440 - y / 12])
        self.assertFalse(plan.openings)
        self.assertEqual(len(routes(plan)["unreachable"]), 3)

    def test_uniform_override_preserves_source_registration(self):
        raw, meta = self.scan(width_mm=7200, wall_mm=180)
        plan = parse(tomllib.loads(raw))
        self.assertAlmostEqual(plan.bounds[2], 7200)
        self.assertEqual({w.thickness for w in plan.walls.values()}, {180})
        x, y = plan.walls["V2"].start
        left, bottom = meta["origin_px"]
        self.assertAlmostEqual(left + x / meta["mm_per_px"], 395, 5)
        self.assertAlmostEqual(bottom - y / meta["mm_per_px"], 435, 5)
        with self.assertRaisesRegex(ValueError, "room count"):
            self.scan(width_mm=7200, wall_mm=2500)

    def test_light_strokes_noise_and_dimension_lines(self):
        page = cv2.imdecode(
            np.frombuffer(self.source.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE
        )
        cv2.rectangle(page, (2, 2), (677, 477), 0, 1)
        cv2.line(page, (5, 22), (670, 22), 0, 1)
        noise = np.random.default_rng(42).random(page.shape) < 0.01
        page[noise] = 255 - page[noise]
        self.write(255 - page)
        raw, meta = self.scan(mm_per_px=12, invert=True, threshold=127)
        self.assertEqual(parse(tomllib.loads(raw)).bounds, (0, 0, 7200, 4800))
        self.assertEqual(meta["room_count"], 3)
        self.assertGreater(meta["discarded_runs"], 0)

    def test_collinear_corners_are_not_an_opening(self):
        page = np.full((600, 800), 255, np.uint8)
        path = np.array(
            [
                (40, 40),
                (640, 40),
                (640, 440),
                (390, 440),
                (390, 240),
                (290, 240),
                (290, 440),
                (40, 440),
            ]
        )
        cv2.polylines(page, [path], True, 0, 10)
        self.write(page)
        raw, meta = self.scan(width_mm=7200)
        plan = parse(tomllib.loads(raw))
        self.assertEqual(len(plan.walls), 8)
        self.assertEqual(len(plan.rooms), 1)
        self.assertFalse(meta["gaps"])
        self.assertLess(plan.envelope.area, plan.envelope.envelope.area)

    def test_do_not_invent_an_enclosure(self):
        page = np.full((300, 550), 255, np.uint8)
        for mode in ("blank", "open", "multiple"):
            with self.subTest(mode=mode):
                if mode == "open":
                    cv2.polylines(
                        page,
                        [np.array([(10, 10), (10, 250), (240, 250), (240, 10)])],
                        False,
                        0,
                        9,
                    )
                elif mode == "multiple":
                    cv2.rectangle(page, (10, 10), (240, 250), 0, 9)
                    cv2.rectangle(page, (280, 10), (510, 250), 0, 9)
                self.write(page)
                with self.assertRaises(ValueError):
                    self.scan(width_mm=7200)

    def test_calibration_errors(self):
        for opts in (
            {},
            {"width_mm": 7200, "mm_per_px": 12},
            {"mm_per_px": 0},
            {"width_mm": True},
            {"width_mm": float("inf")},
            {"width_mm": 300, "wall_mm": 300},
            {"width_mm": 7200, "threshold": -1},
        ):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.scan(**opts)

    def test_capture_overlay_and_verified_plan_revision(self):
        folder, report = capture(
            "studio", self.source, "plan", base=self.root / "projects", width_mm=7200
        )
        validate(folder)
        self.assertTrue(check(folder)["matches_original"])
        refs = folder / "references" / "capture"
        preview = ElementTree.parse(refs / "overlay.svg").getroot()
        self.assertEqual(preview.attrib["viewBox"], "0 0 680 480")
        self.assertEqual(len(preview.findall(".//{*}path")), 10)
        self.assertEqual(report["trace"]["room_count"], 3)
        out = folder / "out" / report["revision"]
        self.assertTrue((out / "plan.pdf").is_file())
        self.assertTrue((out / "plan.dxf").is_file())
