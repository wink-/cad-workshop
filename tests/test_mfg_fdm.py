"""Integration with the validated print meshes, plus analytical FDM checks."""

import csv
import json
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

import numpy as np

from tests import fixtures
from workshop import core
from workshop.manufacturing import fdm
from workshop.manufacturing.fdm import mesh
from workshop.parts import catalog
from workshop.parts.catalog import profile
from workshop.parts.inspection import triangles_3mf
from workshop.review import records


def box(w=20, d=10, h=5):
    points = np.array(
        [
            (0, 0, 0),
            (w, 0, 0),
            (w, d, 0),
            (0, d, 0),
            (0, 0, h),
            (w, 0, h),
            (w, d, h),
            (0, d, h),
        ],
        float,
    )
    faces = [
        (0, 3, 2, 1),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 0, 4, 7),
    ]
    return points[[tri for a, b, c, e in faces for tri in ([a, b, c], [a, c, e])]]


class Orientation(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="CAD printing ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        fixtures.copy_built(cls.root, "custom", "tray")
        cls.source = next((cls.root / "tray/out").glob("custom-*Z"))
        cls.printer = profile("generic-pla")
        cls.cfg = core.read_toml(core.ROOT / "examples/manufacturing/fdm.toml")

    def setUp(self):
        tmp = TemporaryDirectory(dir=self.root, prefix="FDM packet ")
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def test_box_solid_filament_and_balance(self):
        cfg = self.cfg | {
            "infill_percent": 100,
            "density_g_cm3": 1.24,
            "filament_diameter_mm": 2,
        }
        row = fdm.evaluate(box() + [3000, -456, 21], self.printer, cfg, "z-up", False)
        self.assertEqual(row["contact_mm2"], 200)
        self.assertEqual(row["balance_margin_mm"], 5)
        self.assertEqual(row["support_g"], 0)
        self.assertAlmostEqual(row["filament_g"], 1.24)
        self.assertAlmostEqual(row["filament_m"], 1 / math.pi)
        self.assertEqual(row["layers"], 25)
        self.assertEqual(row["exclusions"], "")
        self.assertLess(
            fdm.evaluate(box(), self.printer, self.cfg, "z-up", False)["filament_g"],
            row["filament_g"],
        )

    def test_rigid_transforms_and_optional_quarter_turn(self):
        original = box()
        for key, axes in mesh.AXES.items():
            with self.subTest(orientation=key):
                oriented, matrix, shift, yaw = mesh.place(original, axes, self.printer)
                self.assertEqual(yaw, 0)
                self.assertEqual(np.linalg.det(matrix), 1)
                self.assertEqual(
                    matrix[2, "xyz".index(key[0])], 1 if key.endswith("up") else -1
                )
                self.assertEqual(oriented[:, :, 2].min(), 0)
                np.testing.assert_allclose((oriented - shift) @ matrix, original)
        narrow = replace(self.printer, build_mm=[20, 30, 100])
        rotated = fdm.evaluate(original, narrow, self.cfg, "z-up", False)
        self.assertEqual(rotated["yaw_deg"], 90)
        self.assertEqual(rotated["exclusions"], "")
        self.assertIn(
            "bed",
            fdm.evaluate(box(20, 11, 5), narrow, self.cfg, "z-up", False)["exclusions"],
        )
        self.assertIn(
            "layers",
            fdm.evaluate(box(20, 10, 0.4), narrow, self.cfg, "z-up", False)[
                "exclusions"
            ],
        )
        self.assertIn(
            "layers",
            fdm.evaluate(box(20, 10, 101), narrow, self.cfg, "z-up", False)[
                "exclusions"
            ],
        )
        self.assertIn(
            "correction",
            fdm.evaluate(original, self.printer, self.cfg, "x-up", True)["exclusions"],
        )

    def test_cantilever_balance_and_threshold(self):
        # A massive cantilever projects the solid center beyond its narrow base.
        panels = np.vstack((box(2, 10, 5), box(20, 10, 3) + [0, 0, 5]))
        row = fdm.evaluate(panels, self.printer, self.cfg, "z-up", False)
        self.assertLess(row["balance_margin_mm"], 0)
        self.assertIn("balance", row["exclusions"])
        self.assertIsNone(row["score"])
        normals = np.array([[1, 0, -1], [1, 0, -1.01], [0, 0, -1]])
        triangles = np.ones((3, 3, 3))
        triangles[2, :, 2] = 0
        contact, unsupported = mesh.masks(triangles, normals, 45)
        self.assertEqual(contact.tolist(), [False, False, True])
        self.assertEqual(unsupported.tolist(), [False, True, False])

    def test_cable_port_rests_on_wall_not_bed(self):
        result = fdm.run(self.cfg, self.source, self.out)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result["usable_mm"], [210, 210, 250])
        self.assertEqual(result["selected"], "z-up")
        row, inverted = result["orientations"][:2]
        # Port begins 9 mm off the bed and is 10 high, 18 wide, through 2.4 mm.
        self.assertAlmostEqual(row["overhang_projection_mm2"], 18 * 2.4)
        self.assertAlmostEqual(row["support_space_mm3"], 18 * 2.4 * 10)
        self.assertAlmostEqual(row["support_g"], 432 * 0.15 * 1.24 / 1000)
        self.assertGreater(inverted["support_g"], row["support_g"])
        self.assertGreater(inverted["score"], row["score"])
        with (self.out / "orientations.csv").open(
            encoding="utf8", newline=""
        ) as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 6)
        self.assertEqual(
            [r["orientation"] for r in rows if r["selected"] == "True"], ["z-up"]
        )
        ElementTree.parse(self.out / "preview.svg")
        actual = triangles_3mf(self.out / "oriented.3mf")
        np.testing.assert_allclose(actual.min((0, 1)), [64, 79, 0])
        np.testing.assert_allclose(actual.max((0, 1)), [156, 141, 27])

    def test_profile_and_part_handoff(self):
        src_root = Path(self.enterContext(TemporaryDirectory(dir=self.root)))
        for kind, name in [("part", "fixture"), ("profile", "pattern")]:
            folder = fixtures.copy_built(
                src_root,
                kind,
                name,
                **({"part": "plate"} if kind == "part" else {}),
            )
            dest = self.out / name
            dest.mkdir()
            source = records.read(folder).directory
            result = fdm.run(self.cfg | {"orientation": "x-down"}, source, dest)
            self.assertEqual(result["recommended"], "z-up")
            self.assertEqual(result["selected"], "x-down")
            self.assertIn("overrides", " ".join(result["warnings"]))
            original = triangles_3mf(source / "print.3mf")
            rotated = triangles_3mf(dest / "oriented.3mf")
            np.testing.assert_allclose(
                (rotated - result["translation_mm"]) @ result["rotation"],
                original,
                atol=1e-7,
            )

    def test_faceted_cylinder_cannot_balance_on_curved_side(self):
        src_root = Path(self.enterContext(TemporaryDirectory(dir=self.root)))
        folder = fixtures.copy_built(src_root, "part", "ring", part="spacer")
        source = records.read(folder).directory
        result = fdm.run(self.cfg, source, self.out)
        eligible = [
            r["orientation"] for r in result["orientations"] if not r["exclusions"]
        ]
        self.assertEqual(eligible, ["z-up", "z-down"])
        self.assertIn("no CAD flat", " ".join(result["warnings"]))

    def test_corrected_bores_remain_vertical_and_unmodified(self):
        folder = core.new_project("part", "corrected", base=self.root, part="plate")
        calibrated = replace(self.printer, hole_correction_mm=0.15)
        with patch.object(catalog, "profile", return_value=calibrated):
            source, record = core.workflow("part").build(folder, "calibrated")
        self.assertAlmostEqual(record["mesh_bores_mm"][0], 4.65)
        with self.assertRaisesRegex(ValueError, "correction"):
            fdm.run(self.cfg | {"orientation": "x-up"}, source, self.out)
        result = fdm.run(self.cfg, source, self.out)
        self.assertEqual(result["metrics"]["Eligible orientations"], 2)
        self.assertIn("correction", " ".join(result["warnings"]))
        centered = triangles_3mf(self.out / "oriented.3mf") - result["translation_mm"]
        np.testing.assert_allclose(
            centered, triangles_3mf(source / "print.3mf"), atol=1e-7
        )

    def test_reject_invalid_options(self):
        for updates in [
            {"density_g_cm3": True},
            {"infill_percent": 101},
            {"overhang_deg": 0},
            {"orientation": ["z-up"]},
            {"support_percent": float("nan")},
            {"filament_diameter_mm": "2"},
            {"unknown": 42},
        ]:
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                fdm.run(self.cfg | updates, self.source, self.out)
        self.assertFalse(list(self.out.iterdir()))

    def test_corrupt_oriented_mesh_and_unusable_volume(self):
        target = self.out / "test.3mf"
        body = box()
        placed, matrix, shift, _ = mesh.place(body, mesh.AXES["z-up"], self.printer)
        mesh.write(target, placed + [1, 0, 0])
        with self.assertRaisesRegex(ValueError, "rigid transform"):
            mesh.verify(target, body, matrix, shift, self.printer)
        mesh.write(target, placed[:-1])
        with self.assertRaises(ValueError):
            mesh.verify(target, body, matrix, shift, self.printer)
        record = json.loads((self.source / "checks.json").read_text(encoding="utf8"))
        record["printer"]["build_mm"] = [35, 35, 250]
        (self.out / "checks.json").write_text(json.dumps(record), encoding="utf8")
        (self.out / "print.3mf").write_bytes((self.source / "print.3mf").read_bytes())
        (self.out / "model.step").write_bytes((self.source / "model.step").read_bytes())
        with self.assertRaisesRegex(ValueError, "No stable flat orientation"):
            fdm.run(self.cfg, self.out, self.out / "unused")

    def test_small_horizontal_bores_and_platter_packing(self):
        from workshop import custom
        from workshop.manufacturing.fdm import platter

        p1 = core.new_project("custom", "bore-a", base=self.root)
        (p1 / "design.toml").write_text(
            """name = "bore-a"
kind = "custom"
units = "mm"
profile = "generic-pla"

[parameters]
w = 40
d = 24
h = 16

[estimate]
density_g_cm3 = 1.24
deposited_fraction = 0.5
extra_percent = 5
price_per_kg = 22
currency = "USD"
flow_mm3_s = 5
setup_min = 5
machine_per_hour = 0.3

[[features]]
id = "body"
op = "add"
shape = "box"
at = [0, 0, 0]
size = ["w", "d", "h"]

[[features]]
id = "cross-hole"
op = "cut"
shape = "cylinder"
axis = "y"
at = [20, -1, 8]
diameter = 4.5
height = 26
""",
            encoding="utf8",
        )
        p2 = core.new_project("part", "pin-b", base=self.root, part="standoff", fastener="M4")
        b1, _ = custom.build(p1)
        core.workflow("part").build(p2, "generic-pla")
        out_fdm = self.out / "fdm-bore"
        out_fdm.mkdir()
        res = fdm.run(self.cfg, b1, out_fdm)
        self.assertGreaterEqual(res["small_horizontal_bores"], 1)
        self.assertTrue(any("self-bridge" in w for w in res["warnings"]), res["warnings"])

        platter_out = self.out / "platter"
        pres = platter.pack([p1, p2], spacing_mm=8.0, output=platter_out, archive=True)
        self.assertTrue(pres["ok"])
        self.assertEqual(pres["parts"], 2)
        svg = (platter_out / "preview.svg").read_text(encoding="utf8")
        self.assertIn("#2", svg)
        self.assertIn("pin-b", svg)

        # Ensure mfg-fdm-platter-* written inside p1/out/ never breaks single-job --check.
        from workshop import manufacturing

        self.assertTrue(manufacturing.project_run(p1, "fdm", init=True)["ok"])
        self.assertTrue(manufacturing.project_run(p1, "fdm", pack=True)["ok"])
        self.assertTrue(platter.pack([p1, p2], spacing_mm=8.0, archive=True)["ok"])
        self.assertTrue(manufacturing.project_run(p1, "fdm", check=True, pack=True)["ok"])

        from workshop.app import services

        jobs = services.recent_manufacturing(p1)
        self.assertEqual(len(jobs), 2)
        self.assertTrue(any(j["is_platter"] and j["has_platter_3mf"] for j in jobs))
        platter_job = next(j for j in jobs if j["is_platter"])
        raw_3mf = services.manufacturing_artifact(p1, platter_job["folder"], "platter.3mf")
        self.assertGreater(len(raw_3mf), 100)
        with self.assertRaises(ValueError):
            services.manufacturing_artifact(p1, "../escape", "platter.3mf")
        with self.assertRaises(ValueError):
            services.manufacturing_artifact(p1, platter_job["folder"], "secret.toml")
        self.assertTrue((platter_out / "platter.3mf").exists())
        self.assertTrue((platter_out / "package.zip").exists())

