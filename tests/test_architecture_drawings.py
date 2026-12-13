"""Drawing checks use only synthetic examples and local disposable issues."""

import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pypdf import PdfReader, PdfWriter, Transformation
from shapely import box as rectangle

from workshop.architecture import parse, sheet_views, sheets
from workshop.architecture.types import Element, prism


def example(name):
    path = (
        Path(__file__).resolve().parents[1]
        / "examples"
        / "architecture"
        / (name + ".toml")
    )
    return tomllib.loads(path.read_text(encoding="utf8"))


class Drawings(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="drawing set ")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "drawings.pdf"

    def test_all_disciplines_and_actual_paper_scale(self):
        m = parse(example("garage"))
        sheets.write(self.path, m)
        report = sheets.verify(self.path, m)
        self.assertEqual(report["drawing_pages"], 14)
        self.assertEqual(report["drawing_scales"]["C-101"], 100)
        self.assertEqual(report["drawing_bar_mm"]["C-101"], 20)
        for key in [
            "A-101",
            "A-102",
            "A-190",
            "A-201",
            "A-202",
            "A-203",
            "A-204",
            "A-301",
            "A-302",
            "E-101",
            "P-101",
        ]:
            self.assertEqual(report["drawing_scales"][key], 64)
            self.assertAlmostEqual(report["drawing_bar_mm"][key], 31.25, places=3)
        self.assertGreaterEqual(report["drawing_dimensions"], 24)
        self.assertEqual(
            report["drawing_sections"][1], {"name": "B", "axis": "X", "mm": 6260}
        )
        cut = dict(sheet_views.profile(m, ("B", 0, 6260)))
        self.assertEqual(len(cut["stair-tread"].geoms), 17)
        self.assertEqual(
            cut["slab"].intersection(rectangle(1660, 2848, 6290, 3048)).area, 0
        )
        text = [page.extract_text() for page in PdfReader(self.path).pages]
        for index, label in [
            (1, "ground-space-1"),
            (2, "loft-w3"),
            (3, "10/12"),
            (10, "switch-leg"),
            (11, "C1"),
        ]:
            self.assertIn(label, text[index])

    def test_courtyard_outward_door_and_hinge(self):
        data = example("courtyard")
        for hinge in ("start", "end"):
            for swing in ("left", "right"):
                data["openings"][0].update(hinge=hinge, swing=swing)
                m = parse(data)
                row = next(r for r in m.tables["openings.csv"] if r["id"] == "D1")
                wall = next(r for r in m.tables["walls.csv"] if r["id"] == row["wall"])
                p = sheets.Plate(m, next(sheets.sheets(m)), None)
                p.frame(m.levels["studio"].polygon.bounds)
                sheets.draw_opening(p, row, wall, False)
                start, end = p.vectors[-1]
                x = row["x1_mm" if hinge == "start" else "x2_mm"]
                y = 4640 if swing == "left" else 4800
                self.assertAlmostEqual(start[0], p.at((x, y))[0])
                self.assertAlmostEqual(start[1], p.at((x, y))[1])
                self.assertAlmostEqual(
                    end[1], p.at((x, y + (-1000 if swing == "left" else 1000)))[1]
                )
        sheets.write(self.path, m)
        self.assertEqual(sheets.verify(self.path, m)["drawing_pages"], 8)

    def test_sections_preserve_concavity_and_true_slope(self):
        slab = prism(
            "floor",
            "slab",
            "g",
            "wood",
            [(0, 0), (9, 0), (9, 7), (7, 7), (7, 2), (2, 2), (2, 7), (0, 7)],
            -1,
            1,
        )
        actual = sheet_views.section(slab, 1, 4)
        self.assertTrue(
            actual.equals(rectangle(0, -1, 2, 0).union(rectangle(7, -1, 9, 0)))
        )
        roof = Element(
            "roof",
            "roof",
            "g",
            "metal",
            ((0, 0, 10), (8, 0, 14), (8, 5, 14), (0, 5, 10)),
            (0, 0, 1),
        )
        self.assertTrue(sheet_views.section(roof, 0, 2).equals(rectangle(0, 11, 5, 12)))
        self.assertTrue(sheet_views.section(roof, 0, 10).is_empty)

    def test_stale_schedules_and_rescaled_pdf_are_rejected(self):
        m = parse(example("courtyard"))
        sheets.write(self.path, m)
        table = m.tables["walls.csv"]
        table[0]["length_mm"], table[1]["length_mm"] = (
            table[1]["length_mm"],
            table[0]["length_mm"],
        )
        with self.assertRaisesRegex(ValueError, "schedule mismatch"):
            sheets.verify(self.path, m)
        writer = PdfWriter(clone_from=self.path)
        writer.pages[0].add_transformation(Transformation().scale(0.95))
        changed = self.path.with_name("rescaled.pdf")
        writer.write(changed)
        with self.assertRaisesRegex(ValueError, "Geometry mismatch"):
            sheets.verify(changed, parse(example("courtyard")))

    def test_paper_override_and_too_large_view(self):
        d = example("courtyard")
        m = parse(dict(d, paper="letter", scale=100))
        sheets.write(self.path, m)
        self.assertEqual(sheets.verify(self.path, m)["drawing_scales"]["A-101"], 100)
        m = parse(dict(d, paper="a4", scale=16))
        with self.assertRaisesRegex(ValueError, "does not fit"):
            sheets.write(self.path, m)
