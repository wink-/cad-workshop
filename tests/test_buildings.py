"""Phase 4 links one design to real profiles, cut records and scaled projections."""

import csv
import io
import math
import tomllib
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ezdxf
from pypdf import PdfWriter
from shapely import Point, box

from workshop import core
from workshop.buildings import framing, schedules, sheets, solids, views, workflow
from workshop.buildings.model import parse_building
from workshop.buildings.starter import starter
from workshop.plans.inspect import pdf_texts
from workshop.plans.starter import starter as studio

IN = 25.4


def sample(units="in"):
    return tomllib.loads(starter("shop", units))


def roof(b):
    return next(p for p in b.frame if p.role == "rafter")


class Geometry(TestCase):
    def test_exact_shell_and_quantities(self):
        b = parse_building(sample())
        self.assertEqual(len(b.shell), 9)
        self.assertAlmostEqual(b.peak / IN, 96 + 36 + 6.125 * math.hypot(1, 0.5))
        self.assertAlmostEqual(b.floor_z / IN, -8)
        q = schedules.areas(b)
        for name, expected in [
            ("Floor deck", 192),
            ("Exterior walls", 401),
            ("Gable ends", 36),
            ("Roof deck", 18 * 14 * math.hypot(1, 0.5)),
        ]:
            self.assertAlmostEqual(q[name] / 304.8**2, expected)
        self.assertAlmostEqual(
            sum(p.volume for p in b.shell if p.role == "roof-zone"),
            b.roof_area * (b.spec.rafter_depth + b.spec.roof_deck),
            places=4,
        )

    def test_units_and_stock(self):
        a, b = (parse_building(sample(units)) for units in ("in", "mm"))
        self.assertEqual(a.spec, b.spec)
        self.assertEqual(len(a.frame), len(b.frame))
        for p, q in zip(a.frame, b.frame):
            self.assertEqual(p.id, q.id)
            self.assertAlmostEqual(p.length, q.length)
            self.assertAlmostEqual(p.volume, q.volume, places=3)
        self.assertAlmostEqual(roof(b).length / IN, 84 * math.sqrt(1.25))
        self.assertAlmostEqual(roof(b).angle_start, math.degrees(math.atan(0.5)))
        gable = next(p for p in b.frame if p.role == "gable-stud")
        self.assertAlmostEqual((gable.length - gable.short) / IN, 0.75)
        self.assertAlmostEqual(
            next(p for p in b.frame if p.role == "lookout").length / IN, 10.5
        )

    def test_members_and_rough_openings(self):
        b = parse_building(sample())
        self.assertEqual(len(b.frame), 160)
        self.assertEqual(len(set(p.id for p in b.frame)), 160)
        for run in b.runs:
            for a, c, o in run.openings:
                void = box(a, o.sill, c, o.sill + o.height)
                for part in b.shell + b.frame:
                    if part.group == run.wall.id:
                        self.assertLess(part.profile.intersection(void).area, 0.0001)
                header = next(
                    p for p in b.frame if p.opening == o.id and p.role == "header"
                )
                self.assertAlmostEqual(header.length, o.width + 2 * b.spec.face)
        rows = list(
            csv.DictReader(io.StringIO(schedules.files(b)["takeoff.csv"].decode()))
        )
        self.assertAlmostEqual(
            float(rows[0]["with_allowance"]), float(rows[0]["net"]) * 1.1, places=4
        )
        length = sum(float(r["net"]) for r in rows if r["unit"] == "m")
        self.assertAlmostEqual(length, sum(p.length for p in b.frame) / 1000, places=4)

    def test_unsupported_or_invalid(self):
        for key, value in [
            ("pitch", 0),
            ("pitch", math.nan),
            ("pitch", 25),
            ("face", 10),
            ("overhang", -10),
            ("waste_percent", -1),
            ("section_x", 1),
            ("section_y", False),
            ("wall_height", 86),
            ("unknown", 4),
        ]:
            data = sample()
            data["building"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                parse_building(data)
        with self.assertRaisesRegex(ValueError, "legacy"):
            parse_building({"kind": "building", "dimensions": {}})

    def test_corner_and_header_space(self):
        data = sample()
        data["windows"][1]["offset"] = 2
        with self.assertRaisesRegex(ValueError, "insufficient space"):
            parse_building(data)
        data = sample()
        data["windows"][0]["sill"] = 2
        with self.assertRaisesRegex(ValueError, "sill"):
            parse_building(data)
        data = sample()
        data["windows"][0]["height"] = 60
        with self.assertRaisesRegex(ValueError, "W1 head"):
            parse_building(data)

    def test_reversed_wall(self):
        data = sample()
        north = data["walls"][1]
        north["start"], north["end"] = north["end"], north["start"]
        window = data["windows"][-1]
        window["offset"] = 24
        b = parse_building(data)
        wall = next(r for r in b.runs if r.side == "north")
        self.assertAlmostEqual(wall.openings[0][0] / IN, 192 - 1.75 - 24 - 36)
        self.assertAlmostEqual(
            views.elevation(b, wall).labels[0][1] / IN, 1.75 + 24 + 18
        )

    def test_translated_plan(self):
        d = sample()
        for w in d["walls"]:
            for key in ("start", "end"):
                x, y = w[key]
                w[key] = [x - 300, y + 111]
        d["rooms"][0]["at"] = [-204, 183]
        b = parse_building(d)
        self.assertAlmostEqual(b.width / IN, 192)
        self.assertAlmostEqual(b.span / IN, 144)
        self.assertAlmostEqual(b.peak, parse_building(sample()).peak)
        for v in [views.section(b, axis) for axis in range(2)]:
            self.assertTrue(any(role == "wall" for role, p in v.shapes))

    def test_void_in_both_sections(self):
        b = parse_building(sample())
        a, c = views.section(b, 1), views.section(b, 0)

        def occupied(view, x, h):
            return any(p.covers(Point(x * IN, h * IN)) for _, p in view.shapes)

        self.assertFalse(occupied(a, 1, 50))
        self.assertTrue(occupied(a, 1, 90))
        self.assertTrue(occupied(c, 191, 30))
        self.assertFalse(occupied(c, 191, 60))
        self.assertTrue(occupied(c, 191, 81))

    def test_zero_overhang_and_no_openings(self):
        d = sample()
        del d["windows"], d["doors"]
        d["building"]["overhang"] = 0
        b = parse_building(d)
        self.assertFalse(any(p.role in ("lookout", "jack", "header") for p in b.frame))
        self.assertAlmostEqual(roof(b).length / IN, 72 * math.sqrt(1.25))

    def test_framing_overlap_detected(self):
        b = parse_building(sample())
        b.frame.append(next(p for p in b.frame if p.role == "stud"))
        with self.assertRaisesRegex(ValueError, "overlaps"):
            framing.verify_layout(b)

    def test_reject_stepped_footprint(self):
        d = sample()
        d["walls"][1]["end"][0] = 150
        d["walls"][-1]["end"][1] = 105
        d["walls"].extend(
            [
                dict(id="a", start=[150, 142.25], end=[150, 105], thickness=3.5),
                dict(id="b", start=[150, 105], end=[190.25, 105], thickness=3.5),
            ]
        )
        with self.assertRaisesRegex(ValueError, "rectangular"):
            parse_building(d)


class Projects(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / "building projects"
        self.folder = core.new_project("building", "shop", self.base)
        self.source = self.folder / "design.toml"

    def test_plan_copy_is_local_and_independent(self):
        src = core.new_project("plan", "studio", self.base, units="mm")
        original = (src / "design.toml").read_bytes()
        dest = core.new_project("building", "copy", self.base, from_plan="studio")
        data = core.read_toml(dest / "design.toml")
        self.assertEqual(data["walls"], tomllib.loads(studio("studio", "mm"))["walls"])
        b = parse_building(data)
        self.assertEqual((len(b.runs), len(b.plan.rooms), len(b.shell)), (6, 3, 11))
        self.assertGreater(schedules.areas(b)["Partition faces"], 0)
        self.assertEqual(len(list(views.groups(b))[-1][-1]), 6)
        self.assertEqual((src / "design.toml").read_bytes(), original)
        with self.assertRaises(ValueError):
            core.new_project("building", "x", self.base, from_plan="../studio")
        with self.assertRaises(ValueError):
            core.new_project("building", "x", self.base, from_plan="studio", units="in")

    def test_moved_opening_and_pitch_revision(self):
        out, old = workflow.build(self.folder)
        self.assertEqual(workflow.validate(self.folder), (out, old))
        self.assertEqual(old["checks"]["sheets"], 4)
        self.assertEqual(old["checks"]["dxf_views"], 12)
        self.assertEqual(old["checks"]["cuts"], old["checks"]["framing_solids"])
        self.assertEqual(len(old["sha256"]), len(workflow.FILES))
        content = self.source.read_text()
        self.source.write_text(
            content.replace("offset = 22.25", "offset = 50.25").replace(
                "pitch = 6", "pitch = 8"
            )
        )
        with self.assertRaisesRegex(ValueError, "Design changed"):
            workflow.validate(self.folder)
        new, updated = workflow.build(self.folder)
        self.assertGreater(updated["ridge_above_floor_mm"], old["ridge_above_floor_mm"])
        self.assertGreater(updated["roof_area_m2"], old["roof_area_m2"])
        self.assertEqual(updated["net_m2"], old["net_m2"])
        self.assertNotEqual(out, new)
        for key in (
            "model.html",
            "building.step",
            "framing.step",
            "cut-list.csv",
            "takeoff.csv",
            "plan.dxf",
            "views.dxf",
            "plan.pdf",
            "drawings.pdf",
            "components.csv",
            "openings.csv",
        ):
            self.assertNotEqual(old["sha256"][key], updated["sha256"][key])
        b = parse_building(core.read_toml(self.source))
        self.assertTrue(
            any(
                poly.covers(Point(IN, 50 * IN))
                for _, poly in views.section(b, 1).shapes
            )
        )
        self.assertIn("8 / 12", pdf_texts(new / "drawings.pdf")[1])
        with (new / "openings.csv").open() as stream:
            self.assertAlmostEqual(
                float(next(csv.DictReader(stream))["offset_mm"]) / IN, 50.25
            )
        with self.assertRaisesRegex(ValueError, "STEP profile"):
            solids.verify(out / "building.step", b.shell)
        (new / "takeoff.csv").write_text("changed")
        with self.assertRaisesRegex(ValueError, "files changed"):
            workflow.validate(self.folder)

    def test_no_publish_on_bad_sheet_or_step(self):
        with self.assertRaisesRegex(ValueError, "fit"):
            workflow.build(self.folder, paper="letter", scale=24)
        with patch.object(solids, "write", side_effect=ValueError("STEP error")):
            with self.assertRaisesRegex(ValueError, "STEP error"):
                workflow.build(self.folder)
        self.assertEqual(list((self.folder / "out").iterdir()), [])

    def test_metric_views_and_pdf_tampering(self):
        self.source.write_text(starter("shop", "mm"))
        dest, info = workflow.build(self.folder)
        self.assertEqual(info["checks"]["pdf"]["bar_mm"], 20)
        self.assertEqual(info["checks"]["envelope_solids"], 9)
        _, b, notes, groups = workflow.inputs(self.folder, None, None)
        path = dest / "drawings.pdf"
        writer = PdfWriter(clone_from=path)
        writer.pages[2].add_transformation((0.95, 0, 0, 0.95, 0, 0))
        writer.write(path)
        with self.assertRaisesRegex(ValueError, "scale mismatch"):
            sheets.verify(dest, b, groups, notes)
        doc = ezdxf.readfile(dest / "views.dxf")
        doc.modelspace().query("LWPOLYLINE")[0].translate(10, 0, 0)
        doc.saveas(dest / "views.dxf")
        with self.assertRaisesRegex(ValueError, "projection mismatch"):
            views.dxf(dest / "views.dxf", groups, b.plan, verify=True)
        (dest / "cut-list.csv").write_text("missing")
        with self.assertRaisesRegex(ValueError, "cut-list"):
            schedules.verify(dest, b)

    def test_wrong_step_even_at_equal_volume(self):
        b = parse_building(sample())
        wall = next(p for p in b.shell if p.role == "wall")
        parts = [wall, b.shell[0]]
        path = self.folder / "check.step"
        solids.write(path, parts)
        with self.assertRaisesRegex(ValueError, "profile"):
            solids.verify(
                path,
                [replace(wall, front=wall.front + 10, back=wall.back + 10), parts[1]],
            )
