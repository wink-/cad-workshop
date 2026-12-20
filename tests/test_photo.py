"""Synthetic, calibrated optical traces and translated physical profile checks."""

import io
import json
import math
import tomllib
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

import cv2
import ezdxf
import numpy as np
from PIL import Image

from workshop import core, profile, revisions
from workshop.capture.image import sample, trace


class OpticalTests(TestCase):
    def setUp(self):
        work = TemporaryDirectory(prefix="flat image ")
        self.addCleanup(work.cleanup)
        self.file = Path(work.name) / "bracket.png"

    def test_photo_and_line_sketch(self):
        for sketch in (False, True):
            path = self.file.with_name(f"sample-{sketch}.png")
            sample(path, sketch)
            result = trace(path, width_mm=80, sketch=sketch)
            self.assertEqual(result["origin_px"], [50, 540])
            self.assertEqual(result["size_px"], [900, 580])
            self.assertEqual(result["span_px"], [800, 500])
            self.assertEqual(result["mm_per_px"], 0.1)
            self.assertEqual(len(result["holes_mm"]), 3)
            self.assertTrue(
                np.allclose(
                    result["holes_mm"],
                    [[12, 12, 6.4], [68, 12, 6.4], [40, 34, 14.4]],
                    atol=0.08,
                )
            )
            self.assertLess(max(result["hole_rms_px"]), 0.5)
            self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
            self.assertEqual(result, trace(path, mm_per_px=0.1, sketch=sketch))
            with self.assertRaises(FileExistsError):
                sample(path, sketch)

    def test_invert_threshold_and_alpha(self):
        page = np.full((160, 240), 60, np.uint8)
        cv2.rectangle(page, (20, 30), (220, 130), 190, -1)
        cv2.circle(page, (65, 55), 15, 60, -1)
        page[8, 4] = 190
        Image.fromarray(page).save(self.file)
        result = trace(self.file, invert=True, threshold=115, mm_per_px=0.2)
        self.assertEqual(result["outline_mm"], [[0, 0], [40, 0], [40, 20], [0, 20]])
        self.assertEqual(result["origin_px"], [20, 130])
        self.assertEqual(result["threshold"], 115)
        self.assertTrue(np.allclose(result["holes_mm"], [[9, 15, 6]], atol=0.15))
        self.assertEqual(result["ignored_contours"], 1)
        with self.assertRaisesRegex(ValueError, "frame"):
            trace(self.file, mm_per_px=0.2)
        # Alpha-only glyph on a transparent background.
        rgba = Image.new("RGBA", (240, 160))
        rgba.putalpha(Image.fromarray((page > 115).astype(np.uint8) * 255))
        rgba.save(self.file)
        self.assertEqual(trace(self.file, width_mm=40)["holes_mm"], result["holes_mm"])

    def test_jpeg_and_noise(self):
        page = np.full((250, 400), 230, np.uint8)
        cv2.rectangle(page, (20, 20), (380, 230), 30, -1)
        cv2.circle(page, (90, 60), 22, 230, -1)
        noisy = np.clip(
            page + np.random.default_rng(14).normal(0, 7, page.shape), 0, 255
        )
        jpeg = self.file.with_suffix(".jpg")
        Image.fromarray(noisy.astype(np.uint8)).save(jpeg, quality=75)
        result = trace(jpeg, width_mm=72)
        self.assertTrue(np.allclose(result["holes_mm"], [[14, 34, 8.8]], atol=0.2))

    def test_reject_ambiguous_geometry(self):
        page = np.full((140, 200), 255, np.uint8)
        cv2.rectangle(page, (24, 20), (180, 120), 0, -1)
        for description, modify in [
            ("non-circular", lambda p: cv2.rectangle(p, (50, 60), (95, 80), 255, -1)),
            ("Multiple", lambda p: cv2.circle(p, (10, 30), 6, 0, -1)),
            ("frame", lambda p: cv2.rectangle(p, (0, 70), (50, 85), 0, -1)),
            ("No clean", lambda p: np.full_like(p, 255)),
        ]:
            Image.fromarray(modify(page.copy())).save(self.file)
            with (
                self.subTest(case=description),
                self.assertRaisesRegex(ValueError, description),
            ):
                trace(self.file, width_mm=78)
        open_stroke = np.full_like(page, 255)
        cv2.rectangle(open_stroke, (25, 20), (180, 120), 0, 3)
        open_stroke[15:26, 60:70] = 255
        Image.fromarray(open_stroke).save(self.file)
        with self.assertRaisesRegex(ValueError, "closed outline"):
            trace(self.file, sketch=True, width_mm=78)

    def test_bad_parameters_and_data(self):
        sample(self.file)
        for args in (
            {},
            {"width_mm": 12, "mm_per_px": 0.1},
            {"width_mm": 0},
            {"mm_per_px": float("nan")},
            {"width_mm": True},
            {"width_mm": 10, "threshold": 256},
            {"width_mm": 12, "simplify_px": -1},
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                trace(self.file, **args)
        self.file.write_bytes(b"not an image")
        with self.assertRaisesRegex(ValueError, "Cannot decode"):
            trace(self.file, width_mm=30)


class ProfileTests(TestCase):
    def setUp(self):
        work = TemporaryDirectory(prefix="profile tests ")
        self.addCleanup(work.cleanup)
        self.folder = core.new_project("profile", "adapter", base=Path(work.name))
        self.file = self.folder / "design.toml"

    def test_round_trip_and_local_handoff(self):
        raster = self.folder / "references/bracket.png"
        sample(raster)
        meta = trace(raster, width_mm=80)
        self.file.write_text(
            profile.source(self.folder.name, meta["outline_mm"], meta["holes_mm"], 5),
            encoding="utf8",
        )
        dest, report = profile.build(self.folder)
        self.assertEqual(profile.validate(self.folder), (dest, report))
        self.assertEqual(report["kind"], "profile")
        self.assertEqual(report["envelope_mm"], [80, 50, 5])
        self.assertEqual(report["sha256"], revisions.hashes(dest, profile.FILES))
        self.assertEqual(set(report["checks"]), {"dxf", "step", "3mf", "stl"})
        self.assertTrue(
            all(check["verified_bores"] == 3 for check in report["checks"].values())
        )
        self.assertEqual(report["checks"]["stl"]["euler_characteristic"], -4)
        self.assertEqual(report["checks"]["3mf"]["edge_pairing"], "passed")
        self.assertTrue(
            ElementTree.parse(dest / "review.svg").getroot().tag.endswith("svg")
        )
        self.assertIn("adapter", (dest / "model.html").read_text(encoding="utf8"))
        log = io.StringIO()
        with patch("workshop.profile.subprocess.Popen") as launch, redirect_stdout(log):
            profile.handoff(self.folder, False)
            launch.assert_not_called()
        self.assertIn(str(dest / "print.3mf"), log.getvalue())

    def test_clockwise_off_center_scale(self):
        outline = [[-30, 10], [-30, 50], [20, 50], [20, 10], [-30, 10]]
        source = profile.source("adapter", outline, [[-20, 30, 4]], 3)
        self.file.write_text(
            source.replace("scale = 1.0", "scale = 1.5"), encoding="utf8"
        )
        dest, report = profile.build(self.folder)
        self.assertEqual(report["envelope_mm"], [75, 60, 3])
        self.assertEqual(report["holes_mm"], [[-30, 45, 6]])
        self.assertAlmostEqual(
            report["volume_mm3"], (75 * 60 - math.pi * 9) * 3, places=5
        )
        self.assertEqual(report["min_hole_web_mm"], 12)
        doc = ezdxf.readfile(dest / "profile.dxf")
        self.assertEqual(doc.units, ezdxf.units.MM)
        bore = doc.modelspace().query("CIRCLE")[0]
        self.assertEqual(tuple(bore.dxf.center), (-30, 45, 0))
        self.assertEqual(bore.dxf.radius, 3)
        self.file.write_text(source, encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Design changed"):
            profile.validate(self.folder)

    def test_missing_holes_are_allowed(self):
        self.file.write_text(
            profile.source(
                "adapter", [[0, 0], [0, 30], [40, 25], [20, 12], [32, 0]], [], 4
            ),
            encoding="utf8",
        )
        _, report = profile.build(self.folder)
        self.assertIsNone(report["min_hole_web_mm"])
        self.assertEqual(report["checks"]["step"]["verified_bores"], 0)
        self.assertEqual(report["checks"]["3mf"]["euler_characteristic"], 2)

    def test_same_volume_mesh_with_mirrored_notch(self):
        outline = [
            [0, 0],
            [30, 0],
            [30, 26],
            [22, 26],
            [22, 16],
            [16, 16],
            [16, 26],
            [0, 26],
        ]
        self.file.write_text(profile.source("adapter", outline, [], 4), encoding="utf8")
        first, original = profile.build(self.folder)
        reflected = [[30 - x, y] for x, y in outline]
        self.file.write_text(
            profile.source("adapter", reflected, [], 4), encoding="utf8"
        )
        dest, report = profile.build(self.folder)
        self.assertEqual(original["volume_mm3"], report["volume_mm3"])
        self.assertEqual(original["envelope_mm"], report["envelope_mm"])
        (dest / "print.stl").write_bytes((first / "print.stl").read_bytes())
        report["sha256"] = revisions.hashes(dest, profile.FILES)
        (dest / "checks.json").write_text(json.dumps(report), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Mesh perimeter mismatch"):
            profile.validate(self.folder)

    def test_geometry_checks_even_after_rehash(self):
        dest, report = profile.build(self.folder)
        dxf = dest / "profile.dxf"
        doc = ezdxf.readfile(dxf)
        doc.modelspace().query("CIRCLE")[0].dxf.radius += 0.2
        doc.saveas(dxf)
        with self.assertRaisesRegex(ValueError, "Export files"):
            profile.validate(self.folder)
        report["sha256"] = revisions.hashes(dest, profile.FILES)
        (dest / "checks.json").write_text(json.dumps(report), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "DXF bore"):
            profile.validate(self.folder)

    def test_invalid_design_rejected_before_export(self):
        base = tomllib.loads(profile.starter("adapter"))
        for edit in (
            {"outline_mm": [[0, 0], [0, 4], [4, 0], [4, 4]]},
            {"outline_mm": [[0, 0], [10, 0], [10, 1], [0, 1]], "holes_mm": []},
            {"outline_mm": [[0, 0], [10, 0], [10, 0], [10, 10], [0, 10]]},
            {"holes_mm": [[0, 8, 3]]},
            {"holes_mm": [[2, 5, 2]]},
            {"holes_mm": [[20, 20, 6], [26, 20, 5]]},
            {"holes_mm": [[20, 20, -3]]},
            {"holes_mm": [[20, 20, 5]] * 97},
            {"scale": 0},
            {"scale": 3},
            {"scale": float("inf")},
            {"scale": True},
            {"thickness_mm": 0.5},
            {"profile": "../unsafe"},
            {"units": "cm"},
            {"extra": 1},
        ):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                profile.resolve(base | edit)
        self.assertFalse((self.folder / "out").exists())

    def test_profile_units_in_and_bore_compensation(self):
        from dataclasses import replace
        from workshop.parts.catalog import profile as load_profile

        in_spec = {
            "kind": "profile",
            "name": "hook",
            "units": "in",
            "profile": "generic-pla",
            "scale": 1.0,
            "thickness_in": 1.0,
            "outline_in": [[0, 0], [2, 0], [2, 2], [0, 2]],
            "holes_in": [[1.0, 1.0, 0.25]],
        }
        comp_printer = replace(load_profile("generic-pla"), hole_correction_mm=0.2)
        with patch("workshop.profile.profile", return_value=comp_printer):
            plate = profile.resolve(in_spec)
        self.assertEqual(plate.info["source_units"], "in")
        self.assertAlmostEqual(plate.height, 25.4, places=4)
        self.assertAlmostEqual(plate.holes[0].diameter, 6.35, places=4)
        self.assertAlmostEqual(plate.for_mesh().holes[0].diameter, 6.55, places=4)
        self.assertLess(plate.for_mesh().volume, plate.volume)

