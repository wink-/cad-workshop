"""Mechanical regression checks, including the real CAD writers and mesh readers."""

import csv
import json
import math
import os
import tomllib
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np

from workshop import core
from workshop.parts import catalog, design, inspection, workflow


def spec(part="spacer", hw="M4"):
    return tomllib.loads(design.starter("sample", part, hw))


class GeometryRules(TestCase):
    def test_step_rims_accept_only_complete_horizontal_circles(self):
        from build123d import Edge, Plane, Wire

        half = Edge.make_circle(5, start_angle=0, end_angle=180)
        other = Edge.make_circle(5, start_angle=180, end_angle=360)
        expected = (0, 0, 0, 10)
        self.assertEqual(inspection._circular_rim(Wire([half, other])), expected)
        self.assertEqual(inspection._circular_rim(Wire([Edge.make_circle(5)])), expected)
        self.assertIsNone(inspection._circular_rim(Wire([half])))
        self.assertIsNone(inspection._circular_rim(Wire([Edge.make_circle(5, Plane.XZ)])))
        # A second circular arc closes the wire but has a different center.
        shallow = Edge.make_three_point_arc((-5, 0, 0), (0, -2, 0), (5, 0, 0))
        self.assertIsNone(inspection._circular_rim(Wire([half, shallow])))

    def setUp(self):
        self.profile = catalog.profile("generic-pla")

    def test_catalog(self):
        self.assertEqual(len(catalog.hardware()), 16)
        self.assertEqual(catalog.lookup("1/4-20").shank_mm, 6.35)
        self.assertEqual(catalog.lookup("#8-32").pitch_mm, 0.79375)
        self.assertEqual(catalog.lookup("M6").nut_af_mm, 10)
        self.assertEqual(catalog.lookup("M3").normal_mm, 3.4)
        with self.assertRaisesRegex(ValueError, "Unknown fastener"):
            catalog.lookup("M44")

    def test_bad_catalog(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "table"
            src = catalog.CATALOG.read_text()
            file.write_text(src + src.splitlines()[1] + "\n")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                catalog.hardware(file)
            file.write_text(src.replace("4.3,4.5,4.8", "4.3,3.5,4.8"))
            with self.assertRaisesRegex(ValueError, "clearance"):
                catalog.hardware(file)

    def test_all_starters_and_fit_classes(self):
        for part in design.PARTS:
            for key, hw in catalog.hardware().items():
                for fit in catalog.FITS:
                    with self.subTest(part=part, hardware=key, fit=fit):
                        layout = design.layout(
                            spec(part, key) | {"fit": fit}, self.profile
                        )
                        self.assertIn(
                            hw.clearance(fit), [h.diameter for h in layout.holes]
                        )
                        self.assertGreater(layout.volume, 0)

    def test_check_wall_after_compensation(self):
        data = spec()
        data["dimensions"]["outside_mm"] = 7.4
        design.layout(data, self.profile)
        with self.assertRaisesRegex(ValueError, "Minimum wall"):
            design.layout(data, replace(self.profile, hole_correction_mm=0.4))

    def test_upper_tolerance_and_bolt_seating(self):
        with self.assertRaisesRegex(ValueError, "Lower bore"):
            design.layout(spec() | {"bore_tolerance_mm": 0.5}, self.profile)
        data = spec("plate")
        data["dimensions"]["pitch_x_mm"] = 6.7
        with self.assertRaisesRegex(ValueError, "Socket heads"):
            design.layout(data, self.profile)
        data["dimensions"]["pitch_x_mm"] = 90
        with self.assertRaisesRegex(ValueError, "Minimum wall"):
            design.layout(data, self.profile)

    def test_wrong_input_cannot_generate_cad(self):
        for edit in [
            {"extra": 3},
            {"units": "inch"},
            {"fit": "press"},
            {"part": "unknown"},
            {"hardware": 4},
        ]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                design.layout(spec() | edit, self.profile)
        for bad in (0, -1, False, float("nan"), float("inf"), "17"):
            data = spec("plate")
            data["dimensions"]["width_mm"] = bad
            with self.assertRaises(ValueError):
                design.layout(data, self.profile)
        data = spec("flange")
        data["dimensions"]["bolt_count"] = 3.5
        with self.assertRaisesRegex(ValueError, "bolt_count"):
            design.layout(data, self.profile)

    def test_nozzle_bed_and_layer_limits(self):
        with self.assertRaisesRegex(ValueError, "layer_mm"):
            replace(self.profile, layer_mm=0.4)
        with self.assertRaisesRegex(ValueError, "build_mm"):
            replace(self.profile, build_mm=[120, 120])
        with self.assertRaisesRegex(ValueError, "X span"):
            design.layout(spec("plate"), replace(self.profile, build_mm=[88, 120, 120]))
        with self.assertRaisesRegex(ValueError, "Z span"):
            design.layout(spec(), replace(self.profile, build_mm=[220, 220, 9]))
        data = spec()
        data["dimensions"]["height_mm"] = 0.5
        with self.assertRaisesRegex(ValueError, "minimum printable layers"):
            design.layout(data, self.profile)

    def test_bolt_circle_and_center_bore(self):
        data = spec("flange", "M6")
        data["dimensions"]["bolt_count"] = 5
        layout = design.layout(data, self.profile)
        self.assertEqual(len(layout.holes), 6)
        for h in layout.holes[1:]:
            self.assertAlmostEqual(math.hypot(h.x, h.y), 25)
        corrected = layout.printable(replace(self.profile, hole_correction_mm=0.15))
        self.assertEqual(corrected.holes[0], layout.holes[0])
        self.assertAlmostEqual(corrected.holes[1].diameter, 6.75)


class PrintWorkflow(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "folder with spaces"
        self.base.mkdir()
        shared = catalog.PROFILES / "print/generic-pla.toml"
        profiles = self.base / "profiles"
        (profiles / "print").mkdir(parents=True)
        (profiles / "print" / shared.name).write_bytes(shared.read_bytes())
        self.enterContext(patch.object(catalog, "PROFILES", profiles))

    def project(self, part="spacer", hw="M4"):
        return core.new_project("part", part, base=self.base, part=part, fastener=hw)

    def test_invalid_project(self):
        with self.assertRaises(ValueError):
            self.project("spacer", "bogus")
        self.assertFalse((self.base / "spacer").exists())
        for key in ("../escape", "/tmp", "con"):
            with self.assertRaises(ValueError):
                workflow.project(key)
            with self.assertRaises(ValueError):
                catalog.profile(key)

    def test_3mf_uses_classic_zip_for_freecad(self):
        folder = self.project()
        dest, _ = workflow.build(folder, "generic-pla")
        file = dest / "print.3mf"
        with ZipFile(file) as package:
            self.assertIsNone(package.testzip())
            self.assertTrue(
                all(info.extract_version <= 20 for info in package.infolist())
            )
            self.assertIn("[Content_Types].xml", package.namelist())
            self.assertIn("_rels/.rels", package.namelist())
        self.assertNotIn(b"PK\x06\x07", file.read_bytes()[-42:-22])

    def test_export_round_trip(self):
        for part in design.PARTS:
            with self.subTest(part=part):
                folder = self.project(part, "1/4-20" if part == "standoff" else "M4")
                dest, report = workflow.build(folder, "generic-pla")
                self.assertEqual(
                    {p.name for p in dest.iterdir()},
                    set(workflow.FILES) | {"checks.json"},
                )
                self.assertEqual(workflow.validate(folder)[0], dest)
                self.assertEqual(1, report["checks"]["step"]["solids"])
                self.assertEqual(report["checks"]["stl"]["edge_pairing"], "passed")
                self.assertGreater(report["checks"]["3mf"]["triangles"], 300)
                self.assertTrue(
                    ET.parse(dest / "review.svg").getroot().tag.endswith("svg")
                )
                with (dest / "bores.csv").open(encoding="utf8") as stream:
                    bores = list(csv.DictReader(stream))
                self.assertEqual(len(bores), len(report["target_bores_mm"]))
                if part == "spacer":
                    self.assertEqual(bores[0]["lower_mm"], "4.4")
                    self.assertEqual(bores[0]["upper_mm"], "4.6")
                    self.assertAlmostEqual(
                        report["checks"]["step"]["volume_mm3"],
                        math.pi * (36 - 2.25**2) * 10,
                        5,
                    )

    def test_validate_latest_and_preserve_prior_revisions(self):
        folder = self.project()
        first, _ = workflow.build(folder, "generic-pla")
        data = folder / "design.toml"
        data.write_text(data.read_text().replace('fit = "normal"', 'fit = "loose"'))
        with self.assertRaisesRegex(ValueError, "Design changed"):
            workflow.validate(folder)
        second, report = workflow.build(folder, "generic-pla")
        self.assertNotEqual(first, second)
        self.assertEqual(
            json.loads((first / "checks.json").read_text())["target_bores_mm"], [4.5]
        )
        self.assertEqual(report["target_bores_mm"], [4.8])
        self.assertEqual(workflow.validate(folder)[0], second)
        (second / "print.3mf").write_bytes(b"broken")
        with patch("workshop.parts.workflow.subprocess.Popen") as popen:
            with self.assertRaisesRegex(ValueError, "print.3mf changed"):
                workflow.handoff(folder, True)
            popen.assert_not_called()

    def test_validation_failure_does_not_publish(self):
        folder = self.project("plate")
        first, _ = workflow.build(folder, "generic-pla")
        with patch.object(inspection, "inspect", side_effect=ValueError("bad export")):
            with self.assertRaisesRegex(ValueError, "bad export"):
                workflow.build(folder, "generic-pla")
        self.assertEqual(list((folder / "out").iterdir()), [first])

    def test_mesh_negative_cases(self):
        folder = self.project()
        dest, _ = workflow.build(folder, "generic-pla")
        layout = workflow.validate(folder)[4]
        triangles = inspection.triangles_stl(dest / "print.stl")
        for broken in (
            triangles * 25.4,
            triangles[:, ::-1, :],
            triangles[:-1],
            np.zeros_like(triangles),
        ):
            with self.assertRaises(ValueError):
                inspection.mesh(broken, layout)
        bad = dest / "truncated.stl"
        bad.write_bytes((dest / "print.stl").read_bytes()[:-4])
        with self.assertRaises(ValueError):
            inspection.triangles_stl(bad)

    def test_coupon_measurements_and_repeat_correction(self):
        folder = self.project("coupon")
        _, report = workflow.build(folder, "generic-pla")
        self.assertEqual(report["target_bores_mm"], [4.3, 4.4, 4.5, 4.6, 4.7])
        result = workflow.calibrate(folder, [4.15, 4.25, 4.35, 4.45, 4.55], "test-pla")
        self.assertEqual(result["suggested_mm"], 0.15)
        with self.assertRaises(FileExistsError):
            workflow.calibrate(folder, [4.15, 4.25, 4.35, 4.45, 4.55], "test-pla")
        _, report = workflow.build(folder, "test-pla")
        self.assertEqual(report["target_bores_mm"][2], 4.5)
        self.assertEqual(report["mesh_bores_mm"][2], 4.65)
        self.assertEqual(
            workflow.calibrate(folder, [4.3, 4.4, 4.5, 4.6, 4.7])["suggested_mm"], 0.15
        )
        self.assertEqual(catalog.profile("generic-pla").hole_correction_mm, 0)
        with self.assertRaisesRegex(ValueError, "smallest"):
            workflow.calibrate(folder, [4.6, 4.3, 4.4, 4.5, 4.7])
        with self.assertRaisesRegex(ValueError, "Inconsistent"):
            workflow.calibrate(folder, [4.0, 4.3, 4.4, 4.5, 4.7])
        cfg = catalog.PROFILES / "local/test-pla.toml"
        cfg.write_text(cfg.read_text().replace('material = "PLA"', 'material = "PETG"'))
        with self.assertRaisesRegex(ValueError, "Profile or hardware"):
            workflow.validate(folder)

    def test_acceptance_band_uses_target_and_omits_center(self):
        folder = self.project("flange")
        workflow.build(folder, "generic-pla")
        result = workflow.measure(folder, [4.4, 4.6, 4.5, 4.5, 4.5, 4.5])
        self.assertTrue(result["ok"])
        self.assertEqual(result["bores"][0]["id"], 2)
        self.assertFalse(workflow.measure(folder, [4.399] * 6)["ok"])
        with self.assertRaisesRegex(ValueError, "6 fastener"):
            workflow.measure(folder, [20, 4.5, 4.5, 4.5, 4.5, 4.5, 4.5])

    def test_slicer_is_opt_in(self):
        folder = self.project()
        dest, _ = workflow.build(folder, "generic-pla")
        exe = self.base / "dummy slicer"
        exe.touch()
        with (
            patch("os.environ", dict(os.environ, CAD_SLICER=str(exe))),
            patch("workshop.parts.workflow.subprocess.Popen") as launch,
            patch("builtins.print"),
        ):
            workflow.handoff(folder, False)
            launch.assert_not_called()
            workflow.handoff(folder, True)
            launch.assert_called_once_with([str(exe), str(dest / "print.3mf")])
