"""Offset sign, contact envelope, printable scale and guide export checks."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import ezdxf
from pypdf import PdfWriter

from tests import fixtures
from workshop import core, manufacturing
from workshop.manufacturing import router
from workshop.manufacturing.laser.geometry import Loop, Pattern
from workshop.manufacturing.router import drawing
from workshop.review import records


class Template(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        folder = fixtures.copy_built(
            cls.root / "projects", "part", "fixture", part="plate"
        )
        cls.source = records.read(folder).directory
        cls.config = core.read_toml(manufacturing.template("router"))
        cls.guide = router.design(cls.config, router.read(cls.source))
        cls.dest = cls.root / "guide"
        cls.dest.mkdir()
        cls.result = router.run(cls.config, cls.source, cls.dest)

    def test_radial_compensation(self):
        g = self.guide
        self.assertEqual(g.offset, 3)
        self.assertLess(g.deviation, 0.01)
        self.assertLess(g.missed, 0.01)
        for computed, expected in zip(
            g.opening.bounds, (-43.2, -28.2, 43.2, 28.2), strict=True
        ):
            self.assertAlmostEqual(computed, expected, places=2)
        self.assertIn("internal bore", self.result["warnings"][0])

    def test_case_with_sharp_corners(self):
        loop = Loop(((0, 0), (62, 0), (62, 46), (0, 46)))
        guide = router.design(self.config, Pattern(loop, (), 4))
        self.assertGreater(guide.missed, 1)
        self.assertLess(guide.deviation, 0.025)

    def test_invalid_and_unsafe_settings(self):
        for change in (
            {"bit_mm": 8.99},
            {"thickness_mm": 4},
            {"projection_mm": True},
            {"bit_mm": float("nan")},
            {"margin": 1},
            {"registration_mm": 8, "border_mm": 10},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                router.design(self.config | change, router.read(self.source))
        with self.assertRaisesRegex(ValueError, "collapses"):
            router.design(self.config, Pattern(Loop(((0, 0),), 1.5), (), 1))
        with self.assertRaisesRegex(ValueError, "convex"):
            router.design(
                self.config,
                Pattern(Loop(((0, 0), (40, 0), (40, 32), (15, 14), (0, 32))), (), 1),
            )

    def test_no_auto_rescale(self):
        g = router.design(self.config | {"border_mm": 48}, router.read(self.source))
        with self.assertRaisesRegex(ValueError, "exceeds"):
            drawing.positions(g)
        drawing.positions(
            router.design(g.config | {"paper": "a3"}, router.read(self.source))
        )

    def test_scaled_pdf_refused(self):
        writer = PdfWriter(clone_from=self.dest / "router-guide.pdf")
        writer.pages[0].scale_by(0.98)
        other = self.root / "scaled.pdf"
        writer.write(other)
        with self.assertRaisesRegex(ValueError, "scale"):
            drawing.verify_pdf(other, self.guide)

    def test_broken_dxf(self):
        doc = ezdxf.readfile(self.dest / "router-guide.dxf")
        list(doc.modelspace())[1].closed = False
        path = self.root / "open.dxf"
        doc.saveas(path)
        with self.assertRaisesRegex(ValueError, "contour"):
            drawing.verify_dxf(path, self.guide)
