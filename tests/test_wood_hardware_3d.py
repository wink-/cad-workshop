"""Tests for 3D hardware primitives and tool silhouette meshes in model.html."""

import json
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from workshop import core, wood
from workshop.wood import hardware_meshes, solids
from workshop.wood.types import Hardware, Job, Keepout, Piece, Wing


def _assert_valid_mesh(testcase: TestCase, entry: dict, *, expected_role: str):
    for key in ("id", "detail", "points", "faces", "edges", "role", "color", "offset"):
        testcase.assertIn(key, entry)
    testcase.assertEqual(entry["role"], expected_role)
    testcase.assertEqual(entry["offset"], [0.0, 0.0, 0.0])
    testcase.assertEqual(len(entry["color"]), 3)
    for c in entry["color"]:
        testcase.assertTrue(0.0 <= c <= 1.0)
    pts = entry["points"]
    testcase.assertGreater(len(pts), 0)
    for pt in pts:
        testcase.assertEqual(len(pt), 3)
        for v in pt:
            testcase.assertTrue(math.isfinite(v))
            testcase.assertEqual(v, round(v, 4))
    n_pts = len(pts)
    testcase.assertGreater(len(entry["faces"]), 0)
    for tri in entry["faces"]:
        testcase.assertEqual(len(tri), 3)
        testcase.assertEqual(len(set(tri)), 3)
        for idx in tri:
            testcase.assertTrue(0 <= idx < n_pts)
    testcase.assertGreater(len(entry["edges"]), 0)
    for edge in entry["edges"]:
        testcase.assertEqual(len(edge), 2)
        testcase.assertNotEqual(edge[0], edge[1])
        for idx in edge:
            testcase.assertTrue(0 <= idx < n_pts)
    testcase.assertRegex(entry["detail"], r"\d+(?:\.\d+)?\s*×\s*\d+(?:\.\d+)?\s*×\s*\d+(?:\.\d+)?\s*mm\b")


class WoodHardware3DTests(TestCase):
    def test_drawer_mounting_fasteners_do_not_duplicate_fittings(self):
        mounts = [
            ("rail", "slide-16in", (15, 230, 90)),
            ("front-screw", "slide-screw-8-1-2", (15, 40, 90)),
            ("rear-screw", "slide-screw-8-1-2", (15, 420, 90)),
            ("pull", "handle", (250, 0, 90)),
            ("left-bolt", "handle-bolt-45mm", (200, 35, 90)),
            ("right-bolt", "handle-bolt-45mm", (300, 35, 90)),
        ]
        hardware = [Hardware(key, kind, "side", at, 1) for key, kind, at in mounts]
        side = Piece("side", (20, 25, 0), (18, 410, 180), "ply")
        job = Job(pieces=[side], operations=[], hardware=hardware, steps=[])
        rendered = {m["id"]: m for m in hardware_meshes.build_hardware_meshes(job)}
        self.assertEqual(set(rendered), {"rail", "pull"})
        ys = [pt[1] for pt in rendered["rail"]["points"]]
        self.assertAlmostEqual(min(ys), 230 - 8 * 25.4)
        self.assertAlmostEqual(max(ys), 230 + 8 * 25.4)
        self.assertEqual(len(job.hardware), len(mounts))

    def test_box_cylinder_and_combine_helpers(self):
        b = hardware_meshes.box_mesh(
            "b1",
            "b1  /  hardware (box)  ·  10.0 × 20.0 × 30.0 mm",
            (1.0, 2.0, 3.0),
            (10.0, 20.0, 30.0),
        )
        _assert_valid_mesh(self, b, expected_role="hardware")
        self.assertEqual(len(b["points"]), 8)
        self.assertEqual(len(b["faces"]), 12)
        self.assertEqual(len(b["edges"]), 12)

        c = hardware_meshes.cylinder_mesh(
            "c1",
            "c1  /  hardware (cyl)  ·  20.0 × 20.0 × 10.0 mm",
            (0.0, 0.0, 5.0),
            10.0,
            10.0,
            axis=2,
            sides=8,
        )
        _assert_valid_mesh(self, c, expected_role="hardware")
        self.assertEqual(len(c["points"]), 16)

        merged = hardware_meshes.combine_meshes(
            "m1",
            "m1  /  hardware (merged)  ·  10.0 × 20.0 × 30.0 mm",
            [b, c],
        )
        _assert_valid_mesh(self, merged, expected_role="hardware")
        self.assertEqual(len(merged["points"]), 24)
        self.assertEqual(len(merged["faces"]), len(b["faces"]) + len(c["faces"]))
        self.assertEqual(len(merged["edges"]), len(b["edges"]) + len(c["edges"]))

    def test_all_hardware_types_and_skip_tiny_fasteners(self):
        pieces = [
            Piece("caster-block-1", (0.0, 0.0, 0.0), (120.0, 100.0, 18.0), "birch-ply"),
            Piece("wing-left", (-400.0, 0.0, 745.1), (400.0, 610.0, 18.0), "birch-ply", role="wing"),
            Piece("wing-front", (0.0, -300.0, 745.1), (500.0, 300.0, 18.0), "birch-ply", role="wing"),
            Piece("cab-side-l", (0.0, 26.0, 18.0), (18.0, 500.0, 400.0), "birch-ply"),
            Piece("drawer-front-1", (20.0, 26.0, 100.0), (400.0, 18.0, 150.0), "birch-ply", role="drawer-front"),
            Piece("post-1", (26.0, 26.0, 18.0), (88.9, 38.1, 497.0), "spf", role="leg"),
        ]
        wings = [
            Wing("wing-left", "wing-left", None, "x+", (0.0, 0.0, 745.1), -90.0, 30.0, (12.7,), 150.0),
            Wing("wing-front", "wing-front", None, "y+", (0.0, 0.0, 745.1), -90.0, 30.0, (100.0,), 180.0),
        ]
        hardware = [
            Hardware("caster-01", "caster", "caster-block-1", (60.0, 50.0, 0.0), 18.0),
            Hardware("wing-left-bracket-01", "folding-bracket-16", "wing-left", (0.0, 12.7, 745.1), 18.0),
            Hardware("wing-front-bracket-01", "folding-bracket-12", "wing-front", (100.0, 0.0, 745.1), 16.0),
            Hardware("latch-01", "toggle-latch", "wing-left", (-20.0, 300.0, 745.1), 6.0),
            Hardware("pull-01", "handle", "drawer-front-1", (220.0, 26.0, 175.0), 4.0),
            Hardware("slide-01", "slide", "cab-side-l", (18.0, 250.0, 150.0), 9.0),
            Hardware("switch-01", "paddle-switch-15a", "post-1", (70.45, 26.0, 320.0), 22.0),
            Hardware("bolt-01", "carriage-bolt", "post-1", (40.0, 26.0, 200.0), 0.5),
            Hardware("tiny-case-screw", "case-screw", "cab-side-l", (9.0, 100.0, 50.0), 0.12),
            Hardware("tiny-top-screw", "top-screw", "post-1", (50.0, 40.0, 500.0), 0.15),
            Hardware("tiny-shelf-pin", "shelf-pin", "cab-side-l", (18.0, 100.0, 200.0), 0.20),
        ]
        job = Job(
            pieces=pieces,
            operations=[],
            hardware=hardware,
            steps=[],
            wings=wings,
            casters={"mounted_height_mm": 127.0, "plate_mm": [95.0, 67.0]},
        )
        meshes = hardware_meshes.build_hardware_meshes(job)
        by_mesh_id = {m["id"]: m for m in meshes}

        # Tiny fasteners skipped.
        for skipped in ("tiny-case-screw", "tiny-top-screw", "tiny-shelf-pin"):
            self.assertNotIn(skipped, by_mesh_id)

        # Expected meshes present & structurally valid.
        expected_ids = (
            "caster-01",
            "caster-01-pad",
            "wing-left-bracket-01",
            "wing-front-bracket-01",
            "latch-01",
            "pull-01",
            "slide-01",
            "switch-01",
            "switch-01-paddle",
            "bolt-01",
        )
        for mid in expected_ids:
            self.assertIn(mid, by_mesh_id)
            _assert_valid_mesh(self, by_mesh_id[mid], expected_role="hardware")

        # Caster plate below z=0, wheel resting near -127, orange leveling pad.
        caster_zs = [p[2] for p in by_mesh_id["caster-01"]["points"]]
        self.assertAlmostEqual(max(caster_zs), 0.0, places=3)
        self.assertAlmostEqual(min(caster_zs), -127.0, places=3)
        self.assertEqual(by_mesh_id["caster-01"]["color"], [0.42, 0.48, 0.54])
        self.assertGreater(by_mesh_id["caster-01-pad"]["color"][0], 0.8)

        # Folding bracket spans outward on -X (for x+ hinge_edge) and hz - arm_h .. hz.
        br_pts = by_mesh_id["wing-left-bracket-01"]["points"]
        self.assertAlmostEqual(max(p[0] for p in br_pts), 0.0, places=3)
        self.assertAlmostEqual(min(p[0] for p in br_pts), -340.0, places=3)
        self.assertAlmostEqual(min(p[2] for p in br_pts), 595.1, places=3)
        self.assertAlmostEqual(max(p[2] for p in br_pts), 745.1, places=3)
        self.assertEqual(by_mesh_id["wing-left-bracket-01"]["color"], [0.42, 0.48, 0.54])

        # Handle projects outward on -Y from at[1]=26 -> [-2, 26].
        pull_ys = [p[1] for p in by_mesh_id["pull-01"]["points"]]
        self.assertAlmostEqual(min(pull_ys), -2.0, places=3)
        self.assertAlmostEqual(max(pull_ys), 26.0, places=3)

        # Switch housing projects on -X (at[0] - 60 .. at[0]) and red paddle is colored red.
        sw_xs = [p[0] for p in by_mesh_id["switch-01"]["points"]]
        self.assertAlmostEqual(min(sw_xs), 10.45, places=3)
        self.assertAlmostEqual(max(sw_xs), 70.45, places=3)
        self.assertEqual(by_mesh_id["switch-01-paddle"]["color"], [0.85, 0.16, 0.14])

        # Only an unsized extra slide uses the illustrative 380 mm fallback.
        slide_ys = [p[1] for p in by_mesh_id["slide-01"]["points"]]
        self.assertAlmostEqual(max(slide_ys) - min(slide_ys), 380.0, places=3)

    def test_generated_slides_span_configured_length_from_case_edge(self):
        data = core.read_toml(core.ROOT / "examples/wood/workshop.toml")
        data.update(units="in", params={"upper": 18})
        data["case"].update(drawers=3, drawer_ratios=[2, 2, 1])
        del data["hardware"]["slide_length_mm"]
        for value, expected in ((20, [508] * 3), ([20, 20, "=upper"], [508, 508, 457.2])):
            with self.subTest(slide_length_in=value):
                data["hardware"]["slide_length_in"] = value
                job = wood.parse(data)
                parts = {p.id: p for p in job.pieces}
                meshes = {m["id"]: m for m in hardware_meshes.build_hardware_meshes(job)}
                for i, length in enumerate(expected, 1):
                    for side in ("left", "right"):
                        origin = parts[f"case-{side}"].origin[1]
                        mesh = meshes[f"case-{side}-slide-{i:02}"]
                        _assert_valid_mesh(self, mesh, expected_role="hardware")
                        ys = [pt[1] for pt in mesh["points"]]
                        self.assertAlmostEqual(min(ys), origin)
                        self.assertAlmostEqual(max(ys), origin + length)
                        self.assertIn(f"× {length:.1f} ×", mesh["detail"])

    def test_keepout_saw_silhouette_meshes_and_non_saw_skip(self):
        job = Job(
            pieces=[],
            operations=[],
            hardware=[],
            steps=[],
            keepouts=[
                Keepout(
                    "saw-body",
                    (120.0, 50.0, 533.0),
                    (558.8, 558.8, 330.2),
                    label="Jobsite Table Saw",
                    arsenal_ref="dewalt-dwe7491rs-saw",
                ),
                Keepout(
                    "dust-port",
                    (0.0, 0.0, 0.0),
                    (100.0, 100.0, 100.0),
                    label="Dust Hose Clearance",
                ),
            ],
        )
        meshes = hardware_meshes.build_keepout_silhouette_meshes(job)
        by_id = {m["id"]: m for m in meshes}
        for sub in ("table", "throat-plate", "blade", "fence", "roll-cage"):
            mid = f"saw-body-{sub}"
            self.assertIn(mid, by_id)
            _assert_valid_mesh(self, by_id[mid], expected_role="keepout")
            self.assertFalse(any(k.startswith("dust-port-") for k in by_id))

        # Blade protrudes 45 mm above z1 = 533.0 + 330.2 = 863.2.
        z1 = 533.0 + 330.2
        blade_zs = [p[2] for p in by_id["saw-body-blade"]["points"]]
        self.assertAlmostEqual(max(blade_zs), z1 + 45.0, places=3)
        self.assertEqual(by_id["saw-body-throat-plate"]["color"], [0.82, 0.25, 0.15])
        self.assertEqual(by_id["saw-body-roll-cage"]["color"], [0.18, 0.42, 0.62])

    def test_saw_stand_build_step_unaffected_and_hardware_fixed_when_folded(self):
        with TemporaryDirectory(prefix="wood-hw3d-") as tmpdir:
            root = Path(tmpdir)
            project = root / "saw-stand"
            project.mkdir()
            (project / "out").mkdir()
            (project / "src").mkdir()
            lines = (core.ROOT / "examples/wood/saw-stand.toml").read_text(encoding="utf8")
            lines += (
                '\n[[keepouts]]\nid = "saw-envelope"\nlabel = "DeWalt Table Saw"\n'
                'origin_mm = [120.0, 50.0, 533.0]\nsize_mm = [520.0, 510.0, 320.0]\nmode = "both"\n'
            )
            (project / "design.toml").write_text(lines, encoding="utf8")

            dest, report = wood.build(project)
            self.assertEqual(wood.validate(project), (dest, report))
            job = wood.parse(core.read_toml(project / "design.toml"))

            # Verify STEP counts & volumes are unchanged (only wood pieces in STEP).
            step_check = solids.verify(dest / "model.step", job, wood.furniture.settings(core.read_toml(project / "design.toml")))
            self.assertEqual(step_check["step_solids"], len(job.pieces))
            self.assertEqual(step_check["clashes"], 0)
            self.assertEqual(step_check["keepouts"], 1)

            # Inspect model.html sets: deployed (0) and folded (1).
            html = (dest / "model.html").read_text(encoding="utf8")
            m = re.search(r"const sets=(.*?);\n", html)
            self.assertIsNotNone(m)
            sets = json.loads(m.group(1))
            self.assertEqual(len(sets), 2)

            deployed_hw = {e["id"]: e for e in sets[0] if e["role"] == "hardware"}
            folded_hw = {e["id"]: e for e in sets[1] if e["role"] == "hardware"}
            self.assertIn("caster-01", deployed_hw)
            self.assertIn("caster-01-pad", deployed_hw)
            self.assertIn("infeed-wing-bracket-01", deployed_hw)
            self.assertIn("paddle-switch", deployed_hw)
            self.assertIn("paddle-switch-paddle", deployed_hw)
            self.assertIn("bay-01-drawer-01-face-pull", deployed_hw)
            self.assertIn("bay-01-left-slide-01", deployed_hw)

            # Fixed hardware stays put when folded, while folding wing brackets collapse flat.
            self.assertEqual(deployed_hw.keys(), folded_hw.keys())
            for hw_id, entry in deployed_hw.items():
                if "bracket" in hw_id:
                    dep_xs = [pt[0] for pt in entry["points"]]
                    fld_xs = [pt[0] for pt in folded_hw[hw_id]["points"]]
                    self.assertGreater(max(dep_xs) - min(dep_xs), 200.0)
                    self.assertLessEqual(max(fld_xs) - min(fld_xs), 30.0)
                    self.assertIn("[folded]", folded_hw[hw_id]["detail"])
                else:
                    self.assertEqual(entry["points"], folded_hw[hw_id]["points"])
                    self.assertEqual(entry["detail"], folded_hw[hw_id]["detail"])

            # Saw silhouette meshes are emitted with role="keepout".
            keepouts = {e["id"]: e for e in sets[0] if e["role"] == "keepout"}
            self.assertIn("saw-envelope", keepouts)
            self.assertIn("saw-envelope-table", keepouts)
            self.assertIn("saw-envelope-blade", keepouts)
            self.assertIn("saw-envelope-roll-cage", keepouts)

    def test_vertical_door_handle_and_knob_meshes(self):
        pieces = [
            Piece("drawer-front", (0.0, 0.0, 400.0), (400.0, 19.05, 139.7), "pine", "board", (0, 2, 1), "length", "drawer-front"),
            Piece("door-stile-r", (340.0, 0.0, 100.0), (63.5, 19.05, 298.45), "pine", "board", (0, 2, 1), "length", "door"),
        ]
        hardware = [
            Hardware("drawer-pull", "handle", "drawer-front", (200.0, 0.0, 470.0), 9.5),
            Hardware("door-pull", "handle", "door-stile-r", (371.75, 0.0, 320.0), 9.5),
            Hardware("door-knob", "black-knob", "door-stile-r", (371.75, 0.0, 200.0), 5.0),
        ]
        job = Job(pieces=pieces, operations=[], hardware=hardware, steps=[])
        by_id = {m["id"]: m for m in hardware_meshes.build_hardware_meshes(job)}

        # Drawer pull stays horizontal (100 mm along X, 12 mm along Z).
        d_xs = [p[0] for p in by_id["drawer-pull"]["points"]]
        d_zs = [p[2] for p in by_id["drawer-pull"]["points"]]
        self.assertAlmostEqual(max(d_xs) - min(d_xs), 100.0, places=3)
        self.assertAlmostEqual(max(d_zs) - min(d_zs), 12.0, places=3)

        # Vertical door stile pull auto-orients vertically (12 mm along X, 100 mm along Z).
        v_xs = [p[0] for p in by_id["door-pull"]["points"]]
        v_zs = [p[2] for p in by_id["door-pull"]["points"]]
        self.assertAlmostEqual(max(v_xs) - min(v_xs), 12.0, places=3)
        self.assertAlmostEqual(max(v_zs) - min(v_zs), 100.0, places=3)
        self.assertGreaterEqual(min(v_xs), 340.0)
        self.assertLessEqual(max(v_xs), 340.0 + 63.5)

        # Knob mesh renders with circular cap projecting along -Y.
        _assert_valid_mesh(self, by_id["door-knob"], expected_role="hardware")
        k_ys = [p[1] for p in by_id["door-knob"]["points"]]
        self.assertAlmostEqual(max(k_ys), 0.0, places=3)
        self.assertLess(min(k_ys), -20.0)
