"""Test real-size paper coordinates and assembly of overlapping wood face patterns."""

import argparse
import io
import json
import math
import tomllib
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter, Transformation

from tests import fixtures
from workshop import core, revisions
from workshop.plans.inspect import pdf_texts, segments
from workshop.review import records
from workshop.wood import furniture, joints, templates
from workshop.wood.types import Job, Op, Piece


def sample(family):
    module = joints if family in joints.FAMILIES else furniture
    return module.parse(tomllib.loads(module.starter("trial", family)))


def global_marks(tile):
    x, y = tile.origin
    return {
        (round(u - x + tile.u, 5), round(v - y + tile.v, 5))
        for u, v in tile.registration()
    }


class FullSize(TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="print test ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.pdf = self.root / "template.pdf"

    def test_joint_presets_and_scale_bars(self):
        for family, count in [
            ("dado", 2),
            ("rabbet", 2),
            ("mortise-tenon", 5),
            ("dowel", 2),
        ]:
            with self.subTest(family=family):
                guides = templates.layout(sample(family))
                templates.draw(self.pdf, "trial", guides)
                self.assertEqual(templates.verify(self.pdf, guides)["pages"], count)
                reader = PdfReader(self.pdf)
                texts = pdf_texts(self.pdf)
                self.assertEqual(len(reader.pages), len(texts))
                for p, text in zip(reader.pages, texts, strict=True):
                    lines = list(segments(p))
                    self.assertTrue(
                        any(
                            abs(b[0] - a[0] - 100) < 0.001 and abs(b[1] - a[1]) < 0.001
                            for a, b in lines
                        )
                    )
                    self.assertTrue(
                        any(
                            abs(b[1] - a[1] - 100) < 0.001 and abs(b[0] - a[0]) < 0.001
                            for a, b in lines
                        )
                    )
                    self.assertIn("Print at 100%", text)

    def test_outside_face_datum_and_real_bore_diameter(self):
        piece = Piece("sample", (22, 36, 77), (135, 93, 55), "maple")
        ops = [
            Op(f"bore-{i}", piece.id, face, (17, 25), (8,), 10, "bore")
            for i, face in enumerate(templates.FACES)
        ]
        job = Job([piece], ops, [], [])
        guides = templates.layout(job, paper="letter")
        templates.draw(self.pdf, "sample", guides)
        templates.verify(self.pdf, guides)
        for g, p, text in zip(
            guides, PdfReader(self.pdf).pages, pdf_texts(self.pdf), strict=True
        ):
            with self.subTest(face=g.face):
                tile = next(g.tiles())
                flip = g.face in ("x-", "y+", "z-")
                center = tile.origin[0] + (g.size[0] - 17 if flip else 17)
                v = tile.origin[1] + 25
                self.assertTrue(
                    any(
                        math.dist(a, (center - 4, v)) < 0.001
                        and math.dist(b, (center + 4, v)) < 0.001
                        for a, b in segments(p)
                    )
                )
                self.assertIn("lower right" if flip else "lower left", text)

    def test_shared_seams_have_two_registration_marks_and_repeat_the_cut(self):
        p = Piece("wide", (0, 0, 0), (400, 410, 18), "ply")
        op = Op("slot", p.id, "z+", (0, 198), (400, 14), 6, "dado")
        guides = templates.layout(Job([p], [op], [], []))
        (guide,) = guides
        tiles = list(guide.tiles())
        self.assertGreater(guide.cols, 1)
        self.assertGreater(guide.rows, 1)
        self.assertAlmostEqual(tiles[-1].u + tiles[-1].width, 400)
        self.assertAlmostEqual(tiles[-1].v + tiles[-1].height, 410)
        for i, t in enumerate(tiles):
            if t.col:
                left = tiles[i - 1]
                self.assertAlmostEqual(left.u + left.width - t.u, 12)
                self.assertEqual(len(global_marks(left) & global_marks(t)), 2)
            if t.row:
                previous = tiles[i - guide.cols]
                self.assertAlmostEqual(previous.v + previous.height - t.v, 12)
                self.assertEqual(len(global_marks(previous) & global_marks(t)), 2)
        self.assertGreater(sum(bool(list(t.visible())) for t in tiles), guide.cols)
        templates.draw(self.pdf, "wide", guides)
        self.assertEqual(templates.verify(self.pdf, guides)["pages"], len(tiles))

    def test_large_job_selection_and_paper_sizes(self):
        bench = sample("workbench")
        with self.assertRaisesRegex(ValueError, "--piece"):
            templates.layout(bench)
        with self.assertRaisesRegex(ValueError, "No matching"):
            templates.layout(bench, "unknown")
        with self.assertRaisesRegex(ValueError, "paper"):
            templates.layout(bench, paper="a99")
        self.assertGreater(len(templates.layout(bench, all_pages=True)), 10)
        for paper, (w, h) in templates.PAPERS.items():
            with self.subTest(paper=paper):
                (guide,) = templates.layout(bench, "top-01", "z+", paper)
                self.assertEqual(guide.size, (1828.8, 762))
                self.assertEqual(len(guide.ops), 4)
                self.assertEqual(set(guide.paper), {w, h})
                for t in guide.tiles():
                    self.assertGreaterEqual(min(t.origin), 10)
        (blank,) = templates.layout(bench, "top-01", "z-")
        self.assertFalse(blank.ops)

    def test_publish_only_after_verified_readback(self):
        folder = fixtures.copy_built(
            self.root / "projects", "wood", "joint", family="dowel"
        )
        source = records.read(folder).directory
        parser = argparse.ArgumentParser()
        templates.register(parser.add_subparsers())
        args = parser.parse_args(
            [
                "templates",
                "joint",
                "--piece",
                "front",
                "--face",
                "y+",
                "--paper",
                "Letter",
                "--json",
            ]
        )
        output = io.StringIO()
        with patch.object(core, "ROOT", self.root), redirect_stdout(output):
            self.assertEqual(templates.run(args), 0)
        result = json.loads(output.getvalue())
        dest = Path(result.pop("output"))
        self.assertEqual(
            json.loads((dest / "checks.json").read_text(encoding="utf8")), result
        )
        self.assertEqual(result["pages"], 1)
        self.assertEqual(result["paper"], "letter")
        self.assertEqual(result["faces"][0]["operations"], 3)
        self.assertEqual(result["revision"], source.name)
        pdf = PdfReader(dest / "templates.pdf")
        self.assertIn(source.name, pdf_texts(dest / "templates.pdf")[0])
        self.assertEqual(
            pdf.trailer["/Root"]["/ViewerPreferences"]["/PrintScaling"], "/None"
        )
        self.assertEqual(result["record_sha256"], records.read(folder).digest)
        self.assertEqual(result["sha256"], revisions.hashes(dest, templates.FILES))
        with (
            patch.object(templates, "verify", side_effect=ValueError("bad scale")),
            self.assertRaisesRegex(ValueError, "bad scale"),
        ):
            templates.build(folder)
        (source / "operations.csv").write_text("changed", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Modified revision"):
            templates.build(folder)
        self.assertEqual(set((folder / "out").iterdir()), {dest, source})

    def test_detect_rescaling_without_media_box_change(self):
        guides = templates.layout(sample("dowel"), piece="front")
        templates.draw(self.pdf, "trial", guides)
        writer = PdfWriter(clone_from=self.pdf)
        writer.pages[0].add_transformation(Transformation().scale(0.95))
        altered = self.root / "scaled.pdf"
        writer.write(altered)
        with self.assertRaisesRegex(ValueError, "scale"):
            templates.verify(altered, guides)
