"""Phase 3 geometry, paper scale, export read-back and revision tests."""

import csv
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

import ezdxf
from pypdf import PdfReader, PdfWriter
from shapely import Point

from workshop import core
from workshop.plans import dxf, inspect, model, workflow
from workshop.plans.annotations import annotations
from workshop.plans.starter import starter


def sample(units="in"):
    return tomllib.loads(starter("studio", units))


class LayoutTests(TestCase):
    def test_net_and_gross(self):
        plan = model.parse(sample())
        self.assertAlmostEqual(plan.envelope.area / 304.8**2, 432)
        self.assertAlmostEqual(plan.net / 25.4**2, 172 * 204 + 100 * 112 + 100 * 88)
        self.assertEqual(len(plan.rooms), 3)
        self.assertFalse(plan.solid.covers(Point(42 * 25.4, 3 * 25.4)))
        self.assertTrue(plan.solid.covers(Point(72 * 25.4, 3 * 25.4)))
        self.assertFalse(plan.solid.covers(Point(120 * 25.4, 3 * 25.4)))
        self.assertAlmostEqual(
            plan.solid.area + plan.net + sum(o.cut.area for o in plan.openings),
            plan.envelope.area,
            4,
        )

    def test_units(self):
        inch, metric = map(model.parse, (sample(), sample("mm")))
        self.assertAlmostEqual(inch.solid.symmetric_difference(metric.solid).area, 0)
        self.assertEqual(inch.length(11.999 * 25.4), "1'-0\"")
        self.assertEqual(inch.length(12.375 * 25.4), "1'-0 3/8\"")
        self.assertEqual(metric.length(1234.567), "1234.57")
        self.assertEqual(inch.area(inch.net), "382.6 ft²")

    def test_partition_edit_recalculates(self):
        data = sample()
        for end in ("start", "end"):
            data["walls"][4][end][0] += 12
        data["walls"][5]["start"][0] += 12
        plan = model.parse(data)
        self.assertAlmostEqual(plan.rooms[0].polygon.area / 25.4**2, 184 * 204)
        self.assertAlmostEqual(plan.openings[1].leaf[0][0] / 25.4, 194)
        self.assertEqual(len(plan.rooms), 3)

    def test_wrong_wall_geometry(self):
        for key, value, error in (
            ("end", [0, 3], "Unjoined"),
            ("end", [200, 100], "horizontal"),
            ("end", [3, 3], "nonzero"),
            ("thickness", 0, "dimension"),
        ):
            data = sample()
            data["walls"][0][key] = value
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, error):
                model.parse(data)
        data = sample()
        data["walls"].append(dict(data["walls"][0], id="duplicate"))
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            model.parse(data)

    def test_bad_openings(self):
        for key, value, reason in (
            ("id", "D1", "duplicate"),
            ("wall", "none", "unknown wall"),
            ("offset", 30, "overlaps"),
            ("offset", 150, "junction"),
            ("width", 600, "within"),
            ("sill", -1, "valid dimensions"),
        ):
            data = sample()
            data["windows"][0][key] = value
            with (
                self.subTest(key=key, value=value),
                self.assertRaisesRegex(ValueError, reason),
            ):
                model.parse(data)

    def test_door_handing(self):
        for hinge in ("start", "end"):
            for swing in ("left", "right"):
                data = sample()
                data["doors"][0].update(hinge=hinge, swing=swing)
                door = model.parse(data).openings[0]
                center, a, b = door.arc
                self.assertEqual((b - a) % 360, 90)
                self.assertAlmostEqual(center[0] / 25.4, 24 if hinge == "start" else 60)
                self.assertAlmostEqual(
                    door.leaf[2][1] / 25.4, 42 if swing == "left" else -36
                )

    def test_swing_collision_with_partition_and_other_door(self):
        data = sample()
        data["walls"].append(
            dict(id="cross", start=[3, 18], end=[180, 18], thickness=4)
        )
        data.pop("rooms")
        with self.assertRaisesRegex(ValueError, "swing intersects"):
            model.parse(data)
        data = sample()
        data["doors"].append(
            dict(
                id="D4",
                wall="west",
                offset=8,
                width=32,
                height=80,
                hinge="start",
                swing="right",
            )
        )
        with self.assertRaisesRegex(ValueError, "swing overlaps"):
            model.parse(data)

    def test_room_label_must_be_in_clear_space(self):
        data = sample()
        data["rooms"][0]["at"] = [0, 0]
        with self.assertRaisesRegex(ValueError, "distinct enclosed"):
            model.parse(data)
        data.pop("rooms")
        self.assertEqual(len(model.parse(data).rooms), 3)

    def test_syntax_errors(self):
        for overrides in (
            dict(units="cm"),
            dict(scale=True),
            dict(paper="folio"),
            dict(walls=[]),
            dict(dimensions=[{"axis": "z", "start": [0, 1], "end": [5, 2], "at": 7}]),
            dict(typo=5),
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                model.parse(sample() | overrides)

    def test_automatic_chain_suppression(self):
        plan = model.parse(sample(), scale=100)
        self.assertIn("south", annotations(plan).omitted)
        self.assertGreaterEqual(len(annotations(plan).dimensions), 2)


class ExportTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "drafting tests"
        self.folder = core.new_project("plan", "studio", self.base)
        self.source = self.folder / "design.toml"

    def test_real_files_at_quarter_inch_scale(self):
        out, info = workflow.build(self.folder)
        self.assertEqual(workflow.validate(self.folder), (out, info))
        self.assertEqual(info["checks"]["pdf"]["bar_mm"], 25.4)
        self.assertEqual(info["checks"]["dxf"]["dimensions"], 18)
        self.assertEqual(info["checks"]["dxf"]["swings"], 3)
        doc = ezdxf.readfile(out / "plan.dxf")
        dims = doc.modelspace().query("DIMENSION")
        self.assertAlmostEqual(max(d.get_measurement() for d in dims), 7315.2)
        page = PdfReader(out / "plan.pdf").pages[0]
        self.assertEqual((page.mediabox.width, page.mediabox.height), (792, 612))
        self.assertTrue(
            any(
                abs(b[0] - a[0] - 152.4) < 0.001 and abs(b[1] - a[1]) < 0.001
                for a, b in inspect.segments(page)
            )
        )
        self.assertIn("24'-0\"", inspect.pdf_texts(out / "plan.pdf")[0])
        self.assertTrue(
            ElementTree.parse(out / "review.svg").getroot().tag.endswith("svg")
        )
        with (out / "openings.csv").open(encoding="utf8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 8)
        self.assertEqual(float(rows[0]["width_mm"]), 914.4)
        with (out / "rooms.csv").open(encoding="utf8") as f:
            self.assertAlmostEqual(
                sum(float(r["net_m2"]) for r in csv.DictReader(f)), info["net_m2"], 5
            )

    def test_different_scales_preserve_model(self):
        for sheet, scale in (
            ("a4", 50),
            ("tabloid", 32),
            ("a3", 32),
            ("a2", 24),
            ("arch-d", 12),
        ):
            with self.subTest(sheet=sheet):
                dest, info = workflow.build(self.folder, paper=sheet, scale=scale)
                self.assertEqual(info["size_mm"], [7315.2, 5486.4])
                self.assertEqual(workflow.validate(self.folder)[0], dest)
                self.assertEqual(info["checks"]["pdf"]["denominator"], scale)

    def test_metric_and_custom_dimension(self):
        self.source.write_text(
            starter("studio", "mm").replace(
                "dimensions = []",
                "dimensions = [{ axis='x', start=[152.4, 1000], end=[4521.2,1000], at=1200 }]",
            )
        )
        dest, info = workflow.build(self.folder)
        self.assertEqual(info["checks"]["pdf"]["bar_mm"], 20)
        self.assertEqual(info["checks"]["pdf"]["dimensions_verified"], 19)
        self.assertIn("4368.8", inspect.pdf_texts(dest / "plan.pdf")[0])

    def test_no_openings(self):
        source = self.source.read_text()
        self.source.write_text(source[: source.index("doors =")])
        out, info = workflow.build(self.folder)
        self.assertEqual(info["checks"]["dxf"]["wall_rings"], 4)
        self.assertEqual(info["checks"]["pdf"]["openings_verified"], 0)
        self.assertEqual(info["checks"]["dxf"]["dimensions"], 2)

    def test_edited_and_damaged_outputs(self):
        first, _ = workflow.build(self.folder)
        self.source.write_text(
            self.source.read_text().replace(
                "offset = 21, width = 36", "offset = 27, width = 36"
            )
        )
        with self.assertRaisesRegex(ValueError, "Design changed"):
            workflow.validate(self.folder)
        second, _ = workflow.build(self.folder)
        self.assertNotEqual(first, second)
        self.assertTrue((first / "plan.pdf").exists())
        (second / "openings.csv").write_text("stale")
        with self.assertRaisesRegex(ValueError, "files changed"):
            workflow.validate(self.folder)

    def test_invalid_sheet_or_partial_build_is_not_published(self):
        dest, _ = workflow.build(self.folder)
        with self.assertRaisesRegex(ValueError, "does not fit"):
            workflow.build(self.folder, scale=24)
        with patch.object(inspect, "verify", side_effect=ValueError("wrong scale")):
            with self.assertRaisesRegex(ValueError, "wrong scale"):
                workflow.build(self.folder)
        self.assertEqual(list((self.folder / "out").iterdir()), [dest])

    def test_rescaled_vectors_rejected_even_when_page_size_is_unchanged(self):
        dest, _ = workflow.build(self.folder)
        pdf = PdfWriter(clone_from=dest / "plan.pdf")
        pdf.pages[0].add_transformation((0.95, 0, 0, 0.95, 0, 0))
        pdf.write(dest / "small.pdf")
        plan = model.parse(sample())
        with self.assertRaisesRegex(ValueError, "rescaled PDF"):
            inspect.verify_pdf(dest / "small.pdf", plan, annotations(plan))

    def test_bad_swing_in_export_rejected(self):
        dest, _ = workflow.build(self.folder)
        doc = ezdxf.readfile(dest / "plan.dxf")
        doc.modelspace().query("ARC")[0].dxf.radius = 5
        doc.saveas(dest / "wrong.dxf")
        plan = model.parse(sample())
        with self.assertRaisesRegex(ValueError, "swing geometry"):
            dxf.verify(dest / "wrong.dxf", plan, annotations(plan))
