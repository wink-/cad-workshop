"""Custom feature and round-trip tests, isolated from local projects and printers."""

import argparse
import csv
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

from workshop import core, custom, revisions
from workshop.custom.design import estimate, expression, resolve
from workshop.custom.inspection import mesh
from workshop.parts.inspection import triangles_stl

BOX = {"id": "block", "shape": "box", "op": "add", "at": [0, 0, 0], "size": [24, 12, 8]}
HOLE = {"id": "hole", "shape": "through", "op": "cut", "xy": [5, 6], "diameter": 4}


def spec(*rows):
    data = tomllib.loads(custom.starter("housing"))
    if rows:
        data["features"] = list(rows)
    return data


class Features(TestCase):
    def test_formulae(self):
        self.assertEqual(expression("-(2.5+X)*2/3", {"X": 5}), -5)
        for bad in (
            "__import__('sys')",
            "X[0]",
            "X.real",
            "-True",
            "1/0",
            "unknown+1",
            "1e90",
            "1<<8",
            "2**8",
            "(" * 170 + "1" + ")" * 170,
            "1e6*1e6",
            "(",
            float("nan"),
            True,
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                expression(bad, {"X": 42})

    def test_invalid_schema(self):
        for edit in (
            {"kind": "part"},
            {"units": "cm"},
            {"flags": {}},
            {"parameters": {"x": "hello"}},
            {"parameters": {"height": False}},
            {"features": []},
            {"features": [BOX] * 97},
            {"features": [BOX | {"extra": 1}]},
            {"features": [BOX, BOX]},
            {"features": [HOLE]},
            {"features": [BOX | {"id": "../other"}]},
        ):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                resolve(spec() | edit)

    def test_solid_and_print_limits(self):
        detached = BOX | {"id": "other", "at": [40, 0, 0]}
        plug = BOX | {"id": "plug", "at": [2, 3, 2], "size": [6, 6, 2]}
        tray = spec()["features"][0]
        for rows, error in (
            ([BOX, detached], "connected"),
            ([BOX, detached | {"op": "cut"}], "material effect"),
            ([BOX, BOX | {"op": "cut", "id": "all"}], "connected"),
            ([BOX, HOLE, plug], "blocked"),
            ([BOX, HOLE | {"xy": [0, 5]}], "full circular rims"),
            ([BOX, HOLE | {"xy": [3, 6]}], "part envelope"),
            ([BOX, HOLE, HOLE | {"id": "other", "xy": [10, 6]}], "Thin web"),
            ([BOX | {"size": [211, 100, 1]}], "printer X"),
            ([BOX | {"at": [0, 0, 1]}], "Z = 0"),
            ([BOX | {"size": [10, 10, 0.7]}], "minimum layer"),
            ([tray | {"wall": 1}], "tray wall"),
            ([tray | {"floor": 0.5}], "tray floor"),
            (
                [
                    {
                        "id": "post",
                        "shape": "cylinder",
                        "op": "add",
                        "at": [5, 6, 0],
                        "diameter": 6,
                        "height": 9,
                    },
                    HOLE,
                ],
                "concentric wall",
            ),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                resolve(spec(*rows))

    def test_side_bore_and_volume(self):
        cut = {
            "id": "cable",
            "shape": "cylinder",
            "op": "cut",
            "axis": "x",
            "at": [-1, 6, 4],
            "height": 26,
            "diameter": 3,
        }
        info = resolve(spec(BOX, cut)).info
        self.assertAlmostEqual(
            info["volume_mm3"], 24 * (12 * 8 - math.pi * 1.5**2), places=5
        )
        self.assertEqual(info["through_bores"], {})

    def test_estimate(self):
        inputs = spec()["estimate"]
        result = estimate(1000, inputs)
        self.assertEqual(result["solid_mass_g"], 1.24)
        self.assertEqual(result["part_mass_g"], 0.93)
        self.assertEqual(result["filament_g"], 1.004)
        self.assertEqual(result["time_min"], 10)
        self.assertEqual(result["total_cost"], 0.07)
        for bad in (
            {"flow_mm3_s": 0},
            {"currency": "$$"},
            {"deposited_fraction": 1.2},
            {"extra_percent": -1},
            {"price_per_kg": float("inf")},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                estimate(1000, inputs | bad)


class CustomProjects(TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="custom part ")
        self.addCleanup(temp.cleanup)
        self.folder = core.new_project("custom", "housing", base=Path(temp.name))
        self.source = self.folder / "design.toml"

    def test_preview_is_read_only(self):
        before = self.source.read_bytes()
        parser = argparse.ArgumentParser()
        custom.register(parser.add_subparsers(dest="command"))

        def preview(*args):
            stream = io.StringIO()
            with (
                patch.object(core, "project", return_value=self.folder),
                redirect_stdout(stream),
            ):
                status = custom.run(
                    parser.parse_args(["custom", "housing", "--json", *args])
                )
            self.assertEqual(status, 0)
            return json.loads(stream.getvalue())

        info = preview("--set", "width=108", "--set", "depth=64")
        self.assertEqual(info["envelope_mm"], [108, 64, 27])
        self.assertEqual(info["features"]["post-rr"]["at"], [98, 54, 3])
        self.assertEqual(info["features"]["cable-port"]["at"], [45, -1, 9])
        for args in (
            ["--set", "typo=3"],
            ["--set", "width=3", "--set", "width=5"],
            ["--set", "width=nan"],
        ):
            with self.assertRaises(ValueError):
                preview(*args)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertFalse((self.folder / "out").exists())

    def test_enclosure_and_handoff(self):
        path, report = custom.build(self.folder)
        self.assertTrue(path.name.startswith("custom-") and path.name.endswith("Z"))
        self.assertEqual(report["sha256"], revisions.hashes(path, custom.FILES))
        self.assertEqual(custom.validate(self.folder), (path, report))
        self.assertEqual(report["usable_bed_mm"], [210, 210, 250])
        volume = (
            92 * 62 * 27
            - (92 - 4.8) * (62 - 4.8) * 24
            - 18 * 2.4 * 10
            + 4 * math.pi * (4.5**2 * 8 - 1.7**2 * 11)
        )
        self.assertAlmostEqual(report["volume_mm3"], volume, places=5)
        for check in report["checks"].values():
            self.assertEqual(check["verified_bores"], 4)
        self.assertEqual(report["through_bores"]["hole-lf"]["concentric_wall_mm"], 2.8)
        self.assertEqual(report["through_bores"]["hole-rr"]["rims_z"], [0, 11])
        for key in ("3mf", "stl"):
            self.assertEqual(report["checks"][key]["euler_characteristic"], -8)
        self.assertTrue(
            ElementTree.parse(path / "review.svg").getroot().tag.endswith("svg")
        )
        self.assertIn("housing", (path / "model.html").read_text(encoding="utf8"))
        with (path / "features.csv").open(encoding="utf8", newline="") as f:
            self.assertEqual(
                [row["id"] for row in csv.DictReader(f)], list(report["features"])
            )
        output = io.StringIO()
        with (
            patch("workshop.custom.subprocess.Popen") as launch,
            redirect_stdout(output),
        ):
            custom.handoff(self.folder, False)
            launch.assert_not_called()
        self.assertIn(str(path / "print.3mf"), output.getvalue())

    def test_stale_and_damaged_files(self):
        # Use a fast block with a through bore for negative export checks.
        text = self.source.read_text(encoding="utf8")
        self.source.write_text(
            text.split("[[features]]")[0]
            + """
[[features]]
id="base"
shape="box"
op="add"
at=[0,0,0]
size=[24,12,8]

[[features]]
id="hole"
shape="through"
op="cut"
xy=[5,6]
diameter=4
""",
            encoding="utf8",
        )
        raw = self.source.read_bytes()
        path, report = custom.build(self.folder)
        self.source.write_bytes(raw + b"\n")
        with self.assertRaisesRegex(ValueError, "Design changed"):
            custom.validate(self.folder)
        self.source.write_bytes(raw)
        stl = path / "print.stl"
        data = triangles_stl(stl)
        design = resolve(core.read_toml(self.source))
        with self.assertRaises(ValueError):
            mesh(data[:, ::-1, :], design)
        with self.assertRaises(ValueError):
            mesh(data[:-1], design)
        stl.write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError, "Export files changed"):
            custom.validate(self.folder)
        report["sha256"] = revisions.hashes(path, custom.FILES)
        (path / "checks.json").write_text(json.dumps(report), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "binary STL"):
            custom.validate(self.folder)

    def test_stage_failure_publishes_nothing(self):
        with (
            patch.object(custom, "report", side_effect=ValueError("read-back failed")),
            self.assertRaisesRegex(ValueError, "read-back failed"),
        ):
            custom.build(self.folder)
        self.assertEqual(list((self.folder / "out").iterdir()), [])

    def test_prism_units_in_shell_estimate_and_bore_compensation(self):
        # One-piece 45-deg prism wedge + vertical through bore in inches + shell estimate
        data = {
            "name": "housing",
            "kind": "custom",
            "units": "in",
            "profile": "generic-pla",
            "parameters": {"w": 2.0, "d": 1.0, "h": 1.0},
            "estimate": {
                "density_g_cm3": 1.24,
                "deposited_fraction": 0.45,
                "extra_percent": 8,
                "price_per_kg": 22,
                "currency": "USD",
                "flow_mm3_s": 5.0,
                "setup_min": 5,
                "machine_per_hour": 0.3,
            },
            "features": [
                {
                    "id": "cleat-prism",
                    "shape": "prism",
                    "op": "add",
                    "axis": "x",
                    "at": [0, 0, 0],
                    "height": "w",
                    "points": [[0, 0], ["d", 0], ["d", "h"], [0.4, "h"], [0, 0.5]],
                },
                {
                    "id": "lock-hole",
                    "shape": "through",
                    "op": "cut",
                    "xy": [1.0, 0.7],
                    "diameter": 0.25,
                },
            ],
        }
        design = resolve(data)
        self.assertEqual(design.info["source_units"], "in")
        self.assertAlmostEqual(design.info["envelope_mm"][0], 50.8, places=3)
        self.assertAlmostEqual(design.info["envelope_mm"][2], 25.4, places=3)
        self.assertEqual(design.info["estimate"]["method"], "bulk_fraction")
        self.assertGreater(design.info["estimate"]["shell_infill_20_filament_g"], 0)
        # Verify mesh-only bore compensation via patched profile with +0.2 mm correction
        from workshop.parts.catalog import profile as load_profile

        comp_printer = load_profile("generic-pla")
        from dataclasses import replace

        comp_printer = replace(comp_printer, hole_correction_mm=0.2)
        with patch("workshop.custom.design.profile", return_value=comp_printer):
            comp = resolve(data)
        self.assertIsNotNone(comp.mesh_body)
        self.assertEqual(comp.info["bore_compensation_mm"], 0.2)
        self.assertAlmostEqual(comp.info["through_bores"]["lock-hole"]["diameter"], 6.35, places=4)
        self.assertAlmostEqual(comp.info["mesh_through_bores"]["lock-hole"]["diameter"], 6.55, places=4)
        self.assertLess(comp.mesh_body.volume, comp.body.volume)

