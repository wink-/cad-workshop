"""Unit tests for local cad lab studio size, samples, denoise, and camera-side options."""

import unittest

from workshop.lab import studio


class StudioRenderOptionsTests(unittest.TestCase):
    def test_parse_local_size_valid_and_invalid(self):
        self.assertIsNone(studio._parse_local_size(None))
        self.assertEqual(studio._parse_local_size("1280x720"), (1280, 720))
        self.assertEqual(studio._parse_local_size("1920X1080"), (1920, 1080))
        for bad in ("1280", "100x500", "4000x1000", "axb"):
            with self.assertRaises(ValueError):
                studio._parse_local_size(bad)

    def test_resolve_camera_side_auto_detects_wall_vs_cube(self):
        wall_scene = {
            "objects": [
                {
                    "id": "osb",
                    "points": [[0, 0, 0], [4876, 0, 0], [4876, 0, 2438], [0, 0, 2438]],
                },
                {
                    "id": "cleat",
                    "points": [[0, 11, 900], [4876, 29, 900], [4876, 29, 989], [0, 11, 989]],
                },
            ]
        }
        # Thin wide wall with backing on Y=0 and cleats projecting toward +Y => "+y"
        self.assertEqual(studio.resolve_camera_side(wall_scene, "auto"), "+y")
        self.assertEqual(studio.resolve_camera_side(wall_scene, "-y"), "-y")
        self.assertEqual(studio.resolve_camera_side(wall_scene, "+y"), "+y")

        cube_scene = {
            "objects": [
                {
                    "id": "box",
                    "points": [[0, 0, 0], [600, 0, 0], [600, 600, 0], [0, 600, 600]],
                }
            ]
        }
        self.assertEqual(studio.resolve_camera_side(cube_scene, "auto"), "-y")
