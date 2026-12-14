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
