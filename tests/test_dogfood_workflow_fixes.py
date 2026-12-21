"""Regression checks for the shop-workflow gaps found while dogfooding."""

import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import __main__, core, wood
from workshop.intelligence import agent, designer
from workshop.review import records
from workshop.wood import instructions


class DogfoodWorkflowFixes(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="dogfood workflow ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(patch.object(core, "data_root", return_value=self.root))

    def _run(self, *argv):
        out, err = StringIO(), StringIO()
        code = 0
        with (
            patch.object(sys, "argv", ["cad", *argv]),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            try:
                code = __main__.main() or 0
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        return code, out.getvalue(), err.getvalue()

    def test_wood_new_requires_family_and_records_assumptions(self):
        code, _out, err = self._run("new", "wood", "unnamed")
        self.assertNotEqual(code, 0)
        self.assertIn("--family", err)
        self.assertFalse((self.root / "projects" / "unnamed").exists())

        code, out, err = self._run("new", "wood", "named-table", "--family", "table")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[0], "projects/named-table")
        self.assertNotIn(str(self.root), out)
        brief = (self.root / "projects" / "named-table" / "brief.md").read_text(
            encoding="utf8"
        )
        self.assertIn("Starter assumptions", brief)
        self.assertIn("table", brief)

    def test_square_table_frame_keeps_fasteners(self):
        folder = core.new_project("wood", "square-table", base=self.root / "projects", family="table")
        design = folder / "design.toml"
        text = design.read_text(encoding="utf8")
        text = text.replace("thickness_in = 1.5  # measured narrow dimension (2x4)", "thickness_in = 3.5")
        design.write_text(text, encoding="utf8")
        _path, report = wood.build(folder)
        self.assertGreater(report["hardware_count"], 0)
        self.assertGreater(report["operations"], 0)
        findings = {row["code"] for row in records.describe(records.read(folder))["findings"]}
        self.assertIn("CONCEPT_ONLY", findings)
        self.assertNotIn("MISSING_HARDWARE", findings)
        svg = (max((folder / "out").glob("wood-*Z")) / "review.svg").read_text(encoding="utf8")
        self.assertIn("stroke-dasharray", svg)

    def test_cabinet_guide_lists_stock_and_steps(self):
        folder = fixtures.copy_built(self.root / "projects", "cabinet", "guide-bookcase")
        rec = records.read(folder)
        guide = designer.build_guide(folder, rec, rec.data)
        self.assertTrue(guide["prep"]["stock"])
        self.assertTrue(guide["prep"]["hardware"])
        self.assertTrue(guide["steps"])
        self.assertIn(
            "CONCEPT_ONLY",
            {row["code"] for row in records.describe(rec)["findings"]},
        )

    def test_inexact_inches_keep_the_decimal(self):
        self.assertEqual(instructions._fmt_in(4.5, quote=True), '0.177"')
        self.assertEqual(instructions._fmt_in(25.4, quote=True), '1"')

    def test_paths_outside_the_workspace_stay_openable(self):
        with TemporaryDirectory(prefix="outside workspace ") as other:
            outside = Path(other).resolve() / "print.3mf"
            self.assertEqual(core.public_path(outside), str(outside))
        inside = self.root / "projects" / "plate" / "out" / "print.3mf"
        self.assertEqual(core.public_path(inside), "projects/plate/out/print.3mf")

    def test_print_json_and_agent_family(self):
        folder = fixtures.copy_built(
            self.root / "projects", "part", "print-plate", part="plate"
        )
        code, out, err = self._run("print", folder.name, "--json")
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["project"], folder.name)
        self.assertFalse(Path(payload["file"]).is_absolute())
        self.assertTrue(payload["file"].endswith("print.3mf"))
        self.assertIsNone(
            agent._validate_create_project({"kind": "wood", "name": "bench"})
        )
        created = agent._validate_create_project(
            {"kind": "wood", "name": "bench", "family": "bench"}
        )
        self.assertEqual(created["family"], "bench")
