"""Manufacturing issue checks using only generated catalog parts."""

import csv
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from xml.etree import ElementTree

import ezdxf
from pypdf import PdfReader, PdfWriter, Transformation

from workshop import core
from workshop.manufacturing import drawing
from workshop.manufacturing.drawing import book, exchange, model, plot
from workshop.parts import catalog, design, workflow


class Drawing(TestCase):
    @classmethod
    def setUpClass(cls):
        root = TemporaryDirectory(prefix="drawing checks ")
        cls.addClassCleanup(root.cleanup)
        cls.path = Path(root.name)
        folder = core.new_project(
            "part", "plate-demo", base=cls.path, part="plate", fastener="M4"
        )
        cls.source, _ = workflow.build(folder, catalog.DEFAULT_PROFILE)
        cls.config = core.read_toml(core.ROOT / "examples/manufacturing/drawing.toml")

    def setUp(self):
        tmp = TemporaryDirectory(dir=self.path, prefix="issue drawing ")
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name)

    def layout(self, part, **values):
        data = tomllib.loads(design.starter("part-demo", part, "M4"))
        data["dimensions"].update(values)
        return design.layout(data, catalog.profile(catalog.DEFAULT_PROFILE))

    def test_plate_nominal_csv_pdf_dxf_and_svg(self):
        report = drawing.run(self.config, self.source, self.output)
        self.assertEqual(report["scale"], "2:1")
        self.assertEqual(report["section_y_mm"], -15)
        self.assertTrue(all(report["checks"].values()))
        self.assertEqual(report["warnings"], [])
        with (self.output / "holes.csv").open(encoding="utf8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(
            [(float(r["x_mm"]), float(r["y_mm"])) for r in rows],
            [(-30, -15), (30, -15), (-30, 15), (30, 15)],
        )
        self.assertEqual(
            [
                float(rows[0][k])
                for k in (
                    "x_low_mm",
                    "x_high_mm",
                    "diameter_low_mm",
                    "diameter_mm",
                    "diameter_high_mm",
                )
            ],
            [-30.05, -29.95, 4.4, 4.5, 4.6],
        )
        svg = ElementTree.parse(self.output / "preview.svg").getroot()
        self.assertEqual(
            [float(el.attrib["r"]) for el in svg.findall("{*}circle")], [4.5] * 4
        )
        pdf = PdfReader(self.output / "drawing.pdf")
        text = pdf.pages[0].extract_text()
        for value in ("80 ±0.1", "60 REF", "4× Ø4.5 ±0.1", "50 mm", "H04"):
            self.assertIn(value, text)
        self.assertNotIn("4.65", text)
        lines, _ = plot.vectors(pdf.pages[0])
        self.assertTrue(
            any(abs(b - a - 160) < 0.002 and abs(y - z) < 0.001 for a, y, b, z in lines)
        )
        dxf = ezdxf.readfile(self.output / "drawing.dxf").modelspace()
        self.assertEqual(
            sorted(round(e.get_measurement(), 6) for e in dxf.query("DIMENSION")),
            [5, 30, 50, 60, 80],
        )
        self.assertEqual([e.dxf.radius for e in dxf.query("CIRCLE")], [2.25] * 4)

    def test_section_splits_holes_and_curved_end_returns(self):
        p = self.layout("plate")
        self.assertEqual(
            model.section(p), (-15, [(-40, -32.25), (-27.75, 27.75), (32.25, 40)])
        )
        p = self.layout("plate", corner_mm=15)
        _, spans = model.section(p)
        self.assertAlmostEqual(spans[-1][1], 25 + (15**2 - 5**2) ** 0.5)
        _, flange = model.section(self.layout("flange"))
        self.assertEqual(len(flange), 4)
        self.assertEqual(flange[1][1], -10)
        self.assertEqual(flange[2][0], 10)

    def test_multipage_hole_schedule_and_nonhardware_limits(self):
        p = self.layout("flange", outside_mm=190, bolt_circle_mm=170, bolt_count=48)
        spec = model.spec(self.config, p)
        rows, _ = model.schedules(p, spec)
        self.assertEqual(rows[0][10:14], [20, 0.05, 19.95, 20.05])
        self.assertEqual(rows[-1][11], 0.1)
        pages = book.write(self.output, p, spec, rows, "large-ring", "0123456789ab")
        path = self.output / "drawing.pdf"
        plot.verify(path, pages)
        pdf = PdfReader(path)
        self.assertEqual(len(pdf.pages), 3)
        self.assertIn("H49", pdf.pages[2].extract_text())

    def test_every_family_reopens_in_both_formats(self):
        for part in design.PARTS:
            with self.subTest(part=part):
                p = self.layout(part)
                s = model.spec(
                    {**self.config, "paper": "a2", "material": "Al <test> & review"}, p
                )
                rows, _ = model.schedules(p, s)
                pages = book.write(self.output, p, s, rows, "sample", "0123456789ab")
                plot.verify(self.output / "drawing.pdf", pages)
                preview = (self.output / "preview.svg").read_text(encoding="utf8")
                self.assertIn("Al &lt;test&gt; &amp; review", preview)
                path = self.output / "drawing.dxf"
                z = exchange.write(path, p, s, pages[0])
                exchange.verify(path, p, pages[0], z)

    def test_rejects_unplottable_or_ambiguous_settings(self):
        p = self.layout("plate")
        for change in (
            {"scale": "3:1"},
            {"paper": "letter"},
            {"material": "\t"},
            {"revision": "X/5"},
            {"scale": True},
            {"coordinate_tolerance_mm": 0},
            {"other_bore_tolerance_mm": float("nan")},
            {"general_tolerance_mm": False},
            {"bore_tolerance_mm": 0.9},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                model.spec({**self.config, **change}, p)

    def test_readback_rejects_rescaled_pdf_and_moved_bore(self):
        p = self.layout("plate")
        s = model.spec(self.config, p)
        rows, _ = model.schedules(p, s)
        pages = book.write(self.output, p, s, rows, "sample", "0123456789ab")
        altered = self.output / "scaled.pdf"
        pdf = PdfWriter(clone_from=self.output / "drawing.pdf")
        pdf.pages[0].add_transformation(Transformation().scale(0.98))
        pdf.write(altered)
        with self.assertRaisesRegex(ValueError, "geometry"):
            plot.verify(altered, pages)
        path = self.output / "drawing.dxf"
        z = exchange.write(path, p, s, pages[0])
        doc = ezdxf.readfile(path)
        doc.modelspace().query('CIRCLE[layer=="THRU"]')[0].dxf.center = (0, 0)
        doc.saveas(path)
        with self.assertRaisesRegex(ValueError, "bore"):
            exchange.verify(path, p, pages[0], z)
