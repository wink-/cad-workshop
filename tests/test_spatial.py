"""Local fixtures for mesh sections and point-cloud footprint extraction."""

import json
import struct
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from build123d import Box, Pos, export_stl
from shapely import Polygon

from workshop import capture, profile
from workshop.capture.spatial import example, trace


class Spatial(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="CAD import ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def capture(self, path, mode, units="mm", **kwargs):
        result = trace(path, mode=mode, units=units, **kwargs)
        json.dumps(result, allow_nan=False)
        return result

    def test_binary_and_ascii_stl_recover_bores_and_match_volume(self):
        p = example(self.root / "plate.stl")
        p.write_bytes(b"solid " + p.read_bytes()[6:])
        result = self.capture(p, "stl")
        self.assertEqual(result["format"], "binary STL")
        self.assertTrue(result["constant_section"])
        self.assertEqual(result["thickness_mm"], 6)
        self.assertEqual(result["profile_bounds_mm"], [-40, -24, 40, 24])
        np.testing.assert_allclose(
            result["holes_mm"], [[-25, 0, 8], [25, 0, 8]], atol=1e-4
        )
        self.assertLess(abs(result["volume_delta_percent"]), 0.01)
        self.assertLess(result["section_fit_error_mm"], 0.01)
        source = profile.source(
            "plate", result["outline_mm"], result["holes_mm"], result["thickness_mm"]
        )
        model = profile.resolve(tomllib.loads(source))
        self.assertAlmostEqual(model.volume, result["profile_volume_mm3"], places=5)

        p = self.root / "ASCII.STL"
        export_stl(Pos(3, 2, 1) * Box(2, 3, 0.25), p, ascii_format=True)
        result = self.capture(p, "stl", "in", axis="x")
        self.assertEqual(result["format"], "ASCII STL")
        self.assertEqual(result["plane"], "yz")
        self.assertAlmostEqual(result["thickness_mm"], 50.8)
        self.assertAlmostEqual(result["width_mm"], 76.2)
        self.assertAlmostEqual(result["depth_mm"], 6.35)

    def test_step_is_approximate_and_non_circular_void_refused(self):
        path = self.root / "stepped.stl"
        shape = Box(80, 50, 8) + Pos(0, 0, 7) * Box(18, 20, 6)
        export_stl(shape, path)
        with self.assertRaisesRegex(ValueError, "--slice-mm"):
            self.capture(path, "stl")
        result = self.capture(path, "stl", slice_mm=7)
        self.assertFalse(result["constant_section"])
        self.assertEqual(result["profile_bounds_mm"], [-9, -10, 9, 10])
        self.assertLess(result["volume_delta_percent"], -60)
        self.assertIn("Approximation", " ".join(result["notes"]))
        with self.assertRaisesRegex(ValueError, "inside"):
            self.capture(path, "stl", slice_mm=-10)
        export_stl(Box(80, 50, 8) - Box(12, 12, 20), path)
        with self.assertRaisesRegex(ValueError, "circle"):
            self.capture(path, "stl")

    def test_invalid_mesh_and_parameters(self):
        path = example(self.root / "bad.stl")
        raw = path.read_bytes()
        path.write_bytes(raw[:-11])
        with self.assertRaises(ValueError):
            self.capture(path, "stl")
        path.write_bytes(
            raw[:80] + struct.pack("<I", (len(raw) - 84) // 50 - 1) + raw[84:-50]
        )
        with self.assertRaisesRegex(ValueError, "watertight"):
            self.capture(path, "stl")
        for options in [
            {"units": "cm"},
            {"axis": "q"},
            {"tolerance_mm": 0},
            {"slice_mm": np.nan},
        ]:
            with self.subTest(options), self.assertRaises(ValueError):
                self.capture(path, "stl", **options)

    def test_xyz_and_slice_outlier_rejection(self):
        path = example(self.root / "wall.xyz", "cloud")
        with path.open("a", encoding="utf8") as f:
            f.write("8 7 6\n")
        result = self.capture(path, "cloud", "m", slice_mm=2)
        self.assertEqual(result["profile_bounds_mm"], [0, 0, 80, 48])
        self.assertEqual(result["isolated_points"], 1)
        self.assertEqual(result["thickness_mm"], 6)
        self.assertAlmostEqual(result["profile_area_mm2"], 3104)
        self.assertEqual(result["holes_mm"], [])
        self.assertLess(result["points_in_selection"], result["points_read"])
        with self.assertRaisesRegex(ValueError, "Too few"):
            self.capture(path, "cloud", "m", slice_mm=1)
        # Repeated wall returns with lateral jitter must not form thin ribbons.
        xyz = np.loadtxt(path)[:-1] * 1000
        xyz[:, :2] += np.random.default_rng(9).normal(0, 0.05, (len(xyz), 2))
        np.savetxt(path, xyz)
        noisy = self.capture(path, "cloud")
        self.assertAlmostEqual(noisy["profile_area_mm2"], 3104, delta=160)
        self.assertTrue(Polygon(noisy["outline_mm"]).is_valid)

    def test_phone_scale_and_measurement_publish_an_editable_profile(self):
        path = example(self.root / "phone.xyz", "cloud")
        points = np.loadtxt(path)
        points[:, :2] *= 65
        np.savetxt(path, points)
        dest, report = capture.capture(
            "room-model",
            path,
            "cloud",
            base=self.root / "projects",
            units="m",
            slice_mm=2,
            scale=0.02,
            thickness_mm=150,
            profile="generic-pla",
        )
        data = tomllib.loads((dest / "design.toml").read_text(encoding="utf8"))
        self.assertEqual(report["trace"]["width_mm"], 5200)
        self.assertEqual(data["thickness_mm"], 3.0)
        self.assertEqual(Polygon(data["outline_mm"]).bounds, (0.0, 0.0, 104.0, 62.4))
        self.assertTrue(capture.check(dest)["matches_original"])

    def test_csv_y_axis_and_flat_depth_warning(self):
        path = self.root / "survey.csv"
        path.write_text(
            "index,Z,X,Y\n0,0,0,20\n1,10,0,20\n2,10,30,20\n3,0,30,20\n", encoding="utf8"
        )
        result = self.capture(path, "cloud", axis="y")
        self.assertTrue(result["placeholder_thickness"])
        self.assertEqual(result["measured_span_mm"], 0)
        self.assertEqual(result["thickness_mm"], 3)
        self.assertEqual(result["profile_bounds_mm"], [0, 0, 10, 30])
        self.assertIn("placeholder", " ".join(result["notes"]))
        for invalid in (
            "1,2,3\n4,5,6\n7,8,9\n",
            "1 2 3\n4 5 8\nnan 3 4\n",
            "x y z\n0 0 0",
        ):
            path.write_text(invalid, encoding="utf8")
            with self.assertRaises(ValueError):
                self.capture(path, "cloud")

    def test_ply_vertex_properties_and_face_list(self):
        path = self.root / "phone.ply"
        points = [(0, 0, 0, 245), (0, 30, 0, 240), (0, 30, 20, 200), (0, 0, 20, 180)]
        for fmt, endian in (
            ("ascii", None),
            ("binary_little_endian", "<"),
            ("binary_big_endian", ">"),
        ):
            header = f"""ply
format {fmt} 1.0
comment Synthetic point cloud
element vertex 4
property double z
property float x
property float y
property uchar red
element face 1
property list uchar int vertex_indices
end_header
""".encode("ascii")
            if endian:
                vertices = b"".join(struct.pack(endian + "dffB", *p) for p in points)
                face = struct.pack(endian + "Biii", 3, 0, 1, 2)
            else:
                vertices = b"".join(
                    (" ".join(map(str, p)) + "\n").encode("ascii") for p in points
                )
                face = b"3 0 1 2\n"
            with self.subTest(fmt):
                path.write_bytes(header + vertices + face)
                result = self.capture(path, "cloud")
                self.assertEqual(result["points_read"], 4)
                self.assertEqual(result["profile_area_mm2"], 600)
                path.write_bytes(header + vertices[: len(vertices) // 2])
                with self.assertRaisesRegex(ValueError, "Truncated"):
                    self.capture(path, "cloud")
