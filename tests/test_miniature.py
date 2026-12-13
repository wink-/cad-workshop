"""Scale models use verified source records and actual exchange geometry."""

import argparse
import io
import json
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

from build123d import import_step

from workshop import core, miniature, revisions
from workshop.parts.inspection import triangles_3mf
from workshop.review import records


class Miniature(TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = TemporaryDirectory(prefix="CAD miniatures ")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name)
        cls.plan = core.new_project("plan", "studio", base=cls.root / "projects")
        cls.shed = core.new_project(
            "building", "shed", base=cls.root / "projects", units="mm"
        )
        cls.source, _ = core.workflow("plan").build(cls.plan)
        core.workflow("building").build(cls.shed)

    def test_plan_partitions_openings_and_scale(self):
        # Drawing is 1:48 in inches. The physical model has its own scale.
        dest, result = miniature.build(self.plan, 50, "generic-pla")
        self.assertEqual(result["source"], records.read(self.plan).identity())
        self.assertEqual(result["profile"], "generic-pla")
        self.assertEqual(result["scale"], "1:50")
        self.assertEqual(result["preflight"]["longest_bridge_mm"], 30.48)
        self.assertEqual(list(result["pieces"]), ["body"])
        part = result["pieces"]["body"]
        self.assertEqual(part["size_mm"], [146.304, 109.728, 50.768])
        self.assertEqual(part["step"]["solids"], 1)
        for fmt in ("stl", "3mf"):
            self.assertEqual(part[fmt]["verified_openings"], 8)
            self.assertEqual(part[fmt]["euler_characteristic"], -14)
        shape = import_step(dest / "body.step")

        def inside(x, y, z):
            return shape.is_inside(((x - 144) * 25.4 / 50, (y - 108) * 25.4 / 50, z))

        self.assertTrue(inside(180, 90, 20))  # partition
        self.assertFalse(inside(180, 45, 20))  # door through partition
        self.assertTrue(inside(180, 45, 48))  # lintel
        self.assertTrue(inside(180, 45, 1))  # floor
        self.assertEqual(result["sha256"], revisions.hashes(dest, result["sha256"]))
        self.assertEqual(
            set(result["sha256"]),
            {"body.step", "body.stl", "body.3mf", "review.svg", "model.html"},
        )
        ElementTree.parse(dest / "review.svg")
        self.assertIn(
            "Assembled view", (dest / "model.html").read_text(encoding="utf8")
        )
        self.assertEqual(records.history(self.plan), [self.source.name])

    def test_building_has_a_second_plate_and_a_removable_roof(self):
        dest, result = miniature.build(self.shed, 50, "generic-pla")
        self.assertEqual(
            result["roof_contact"], {"gap_mm": 0.0, "solid_overlap": False}
        )
        roof = result["pieces"]["roof"]
        self.assertEqual(roof["3mf"]["euler_characteristic"], 2)
        self.assertAlmostEqual(roof["size_mm"][2], 109.728)
        self.assertAlmostEqual(roof["size_mm"][1], 85.344)
        self.assertAlmostEqual(result["pieces"]["body"]["size_mm"][2], 71.12)
        self.assertIn("roof-zone", (dest / "model.html").read_text(encoding="utf8"))
        other, report = miniature.build(self.shed, 50, "generic-pla", no_roof=True)
        self.assertNotEqual(other, dest)
        self.assertEqual(report["pieces"]["body"], result["pieces"]["body"])
        self.assertFalse((other / "roof.3mf").exists())
        self.assertTrue((dest / "roof.3mf").is_file())
        with self.assertRaisesRegex(ValueError, "plans only"):
            miniature.build(self.shed, 50, "generic-pla", floor_mm=100)
        short = replace(miniature.profile("generic-pla"), build_mm=[220, 220, 95])
        with (
            patch.object(miniature, "profile", return_value=short),
            self.assertRaisesRegex(ValueError, "Roof exceeds build volume on Z"),
        ):
            miniature.build(self.shed, 50, "short")

    def test_cli_l_shaped_example_and_height_override(self):
        p = core.new_project("plan", "corner-studio", base=self.root / "projects")
        copyfile(core.ROOT / "examples/miniature/corner-studio.toml", p / "design.toml")
        core.workflow("plan").build(p)
        parser = argparse.ArgumentParser()
        miniature.register(parser.add_subparsers())
        args = parser.parse_args(
            [
                "miniature",
                "corner-studio",
                "--scale",
                "1:40",
                "--height-mm",
                "2600",
                "--floor-mm",
                "120",
                "--json",
            ]
        )
        with (
            patch.object(core, "ROOT", self.root),
            patch.object(
                miniature.machine, "load", return_value={"printer": "generic-pla"}
            ),
            redirect_stdout(io.StringIO()) as stream,
        ):
            self.assertEqual(miniature.run(args), 0)
        data = json.loads(stream.getvalue())
        dest = Path(data.pop("directory"))
        self.assertEqual(
            data, json.loads((dest / "checks.json").read_text(encoding="utf8"))
        )
        self.assertEqual(data["pieces"]["body"]["size_mm"], [150, 112.5, 68])
        shape = import_step(dest / "body.step")
        self.assertFalse(shape.is_inside((52.5, 31.25, 1)))  # outer recess
        self.assertTrue(shape.is_inside((52.5, 0, 1)))
        self.assertFalse(shape.is_inside((-30, 54.75, 40)))  # window
        self.assertTrue(shape.is_inside((-30, 54.75, 10)))  # sill

    def test_process_limits_and_atomic_failure(self):
        before = set((self.plan / "out").iterdir())
        for options, reason in [
            ({"scale": 0}, "positive integer"),
            ({"scale": 20}, "build volume"),
            ({"scale": 80}, "Wall spine"),
            ({"height_mm": 2100}, "Lintel"),
            ({"floor_mm": 30}, "Floor"),
        ]:
            with self.subTest(options), self.assertRaisesRegex(ValueError, reason):
                miniature.build(self.plan, profile_name="generic-pla", **options)
        with (
            patch(
                "workshop.miniature.inspection.triangles_3mf",
                side_effect=lambda p: triangles_3mf(p)[:-1],
            ),
            self.assertRaisesRegex(ValueError, "open"),
        ):
            miniature.build(self.plan, profile_name="generic-pla")
        self.assertEqual(before, set((self.plan / "out").iterdir()))

    def test_select_older_revision(self):
        p = core.new_project("plan", "prior", base=self.root / "projects")
        src, _ = core.workflow("plan").build(p)
        design = p / "design.toml"
        design.write_bytes(design.read_bytes().replace(b"Garden studio", b"New title"))
        core.workflow("plan").build(p)
        dest, result = miniature.build(
            p, scale=48, profile_name="generic-pla", revision=src.name
        )
        self.assertEqual(result["source"]["revision"], src.name)
        self.assertIn("Garden studio", (dest / "review.svg").read_text(encoding="utf8"))
        self.assertIn(b"New title", design.read_bytes())

    def test_reject_modified_design_and_damaged_source(self):
        p = core.new_project("plan", "stale", base=self.root / "projects")
        src, _ = core.workflow("plan").build(p)
        raw = (p / "design.toml").read_bytes()
        (p / "design.toml").write_bytes(raw + b"\n")
        with self.assertRaisesRegex(ValueError, "Design changed"):
            miniature.build(p)
        (p / "design.toml").write_bytes(raw)
        (src / "walls.csv").write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "Modified revision"):
            miniature.build(p)
        self.assertEqual(list((p / "out").iterdir()), [src])
