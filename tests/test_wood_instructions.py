"""Read back the illustrated assembly packets in isolation from the CAD kernel."""

import math
import tomllib
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pypdf import PdfReader, PdfWriter

from workshop import wood
from workshop.plans.inspect import pdf_texts
from workshop.wood import instructions


def example(family):
    data = tomllib.loads(wood.starter("guide-" + family, family))
    return wood.parse(data), data


class AssemblyInstructions(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="assembly test ")
        self.addCleanup(tmp.cleanup)
        self.pdf = Path(tmp.name) / "assembly.pdf"

    def test_all_starters_have_readable_verified_illustrations(self):
        for family in wood.FAMILIES:
            with self.subTest(family=family):
                job, data = example(family)
                instructions.write(self.pdf, job, data)
                checks = instructions.verify(self.pdf, job, data)
                self.assertEqual(checks["assembly_pieces"], len(job.pieces))
                self.assertEqual(checks["assembly_steps"], len(job.steps))
                self.assertGreaterEqual(checks["assembly_pages"], 2)
                for text in pdf_texts(self.pdf):
                    self.assertNotIn("Hidden in projection", text)
                if family == "workbench":
                    self.assertEqual(checks["assembly_pieces"], 60)
                    self.assertGreater(checks["assembly_pages"], 10)

    def test_rectangular_joinery_matches_machining_volume(self):
        for family in ("dado", "rabbet", "mortise-tenon"):
            job, _ = example(family)
            for p in job.pieces:
                ops = [op for op in job.operations if op.piece == p.id]
                blocks = instructions._blocks(p, ops)
                volume = sum(
                    math.prod(y - x for x, y in zip(lo, hi)) for lo, hi in blocks
                )
                removed = sum(math.prod(op.size) * op.depth for op in ops)
                self.assertAlmostEqual(math.prod(p.size) - removed, volume, 5)

    def test_updated_position_and_steps_invalidate_old_packet(self):
        job, data = example("bench")
        instructions.write(self.pdf, job, data)
        first, second = job.pieces[:2]
        # Both origins still appear, but the IDs no longer reference the same locations.
        moved = [
            replace(first, origin=second.origin),
            replace(second, origin=first.origin),
            *job.pieces[2:],
        ]
        with self.assertRaisesRegex(ValueError, "assembly piece"):
            instructions.verify(self.pdf, replace(job, pieces=moved), data)
        with self.assertRaisesRegex(ValueError, "instructions"):
            instructions.verify(
                self.pdf,
                replace(job, steps=["Check a different reference.", *job.steps[1:]]),
                data,
            )

    def test_missing_page_and_changed_joint_operation(self):
        job, data = example("mortise-tenon")
        instructions.write(self.pdf, job, data)
        op = job.operations[0]
        updated = replace(
            job, operations=[replace(op, depth=op.depth + 1), *job.operations[1:]]
        )
        with self.assertRaisesRegex(ValueError, "joint operation"):
            instructions.verify(self.pdf, updated, data)
        writer = PdfWriter()
        writer.add_page(PdfReader(self.pdf).pages[0])
        truncated = self.pdf.with_name("partial.pdf")
        writer.write(truncated)
        with self.assertRaisesRegex(ValueError, "Missing assembly"):
            instructions.verify(truncated, job, data)

    def test_multiple_shelf_sheets_and_reproducible_output(self):
        _, data = example("shelves")
        data["height_mm"] = 3100
        data["case"]["shelves"] = 10
        data["material"] = "w" * 63
        job = wood.parse(data)
        instructions.write(self.pdf, job, data)
        checks = instructions.verify(self.pdf, job, data)
        self.assertEqual(checks["assembly_pages"], 4)
        duplicate = self.pdf.with_name("same.pdf")
        instructions.write(duplicate, job, data)
        self.assertEqual(self.pdf.read_bytes(), duplicate.read_bytes())

    def test_imperial_pdf_formatting_and_coplanar_clipping(self):
        source = """name = "imp-frame"
kind = "wood"
family = "workbench"
frame = "explicit"
units = "in"
currency = "USD"
stock_preset = "us-ply-23-32"
material = "birch-ply"
width_in = 48
depth_in = 24
height_in = 10.71875
[[extra_boards]]
id = "rail-f"
material = "spf"
origin_in = [0, 0, 0]
size_in = [48, 1.5, 3.5]
role = "base-frame"
[[extra_boards]]
id = "rail-r"
material = "spf"
origin_in = [0, 22.5, 0]
size_in = [48, 1.5, 3.5]
role = "base-frame"
[[extra_panels]]
id = "deck"
material = "birch-ply"
origin_in = [0, 0, 3.5]
size_in = [48, 24, "=preset_ply_t"]
role = "top"
"""
        raw = tomllib.loads(source)
        job = wood.parse(raw)
        from workshop.wood import params

        norm = params.normalize(raw)
        instructions.write(self.pdf, job, norm)
        checks = instructions.verify(self.pdf, job, norm)
        self.assertEqual(checks["assembly_pieces"], 3)
        texts = pdf_texts(self.pdf)
        joined = " ".join(texts)
        self.assertIn("Dimensions in in.", joined)
        self.assertNotIn("Dimensions in mm.", joined)
        self.assertIn("23/32", joined)
        self.assertIn("48 × 24 ×", joined)

        # Coplanar base-frame plate must separate radially in XY (vz == 0), not shift vertically.
        plates = instructions._groups(job, norm)
        base_plate = next(p for p in plates if p.title == "base-frame")
        offsets = instructions._offsets(base_plate, norm)
        for vec in offsets.values():
            self.assertEqual(vec[2], 0.0)
        self.assertNotEqual(offsets["rail-f"][1], offsets["rail-r"][1])

        # Exploded diagram page must clip dashed offset lines to the diagram viewport.
        reader = PdfReader(self.pdf)
        base_idx = next(
            i for i, text in enumerate(texts) if "base-frame" in text and i > 0
        )
        stream = reader.pages[base_idx].get_contents().get_data()
        self.assertIn(b"re W* n", stream)

    def test_corner_notches_do_not_emit_sliver_blocks(self):
        """IEEE-754 boundary rounding on Imperial corner notches must not produce zero-width slivers."""
        source = """name = "notch-sliver"
kind = "wood"
family = "table"
frame = "explicit"
units = "in"
currency = "USD"
material = "pine"
thickness_in = 0.75
width_in = 21.5
depth_in = 10.0
height_in = 2.0
[[extra_boards]]
id = "shelf-front"
material = "pine"
origin_in = [1.0, 1.25, 0.0]
size_in = [19.5, 7.25, 0.75]
role = "shelf"
[[notches]]
id = "notch-fl"
piece = "shelf-front"
face = "z+"
uv_in = [0.0, 0.0]
size_in = [1.5, 1.5]
[[notches]]
id = "notch-fr"
piece = "shelf-front"
face = "z+"
uv_in = [18.0, 0.0]
size_in = [1.5, 1.5]
"""
        job = wood.parse(tomllib.loads(source))
        piece = job.pieces[0]
        ops = [op for op in job.operations if op.piece == piece.id]
        blocks = instructions._blocks(piece, ops)
        self.assertEqual(len(blocks), 3)
        for lo, hi in blocks:
            for a, b in zip(lo, hi):
                self.assertGreater(b - a, 1e-3)
        volume = sum(
            math.prod(y - x for x, y in zip(lo, hi)) for lo, hi in blocks
        )
        removed = sum(math.prod(op.size) * op.depth for op in ops)
        self.assertAlmostEqual(math.prod(piece.size) - removed, volume, 4)
