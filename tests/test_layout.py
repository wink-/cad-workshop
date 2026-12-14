"""Furnished layouts stay linked to a checked local plan revision."""

import argparse
import csv
import io
import json
import shutil
import tomllib
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ezdxf
from pypdf import PdfReader

from tests import fixtures
from workshop import core, layout, revisions
from workshop.layout import drawing, model
from workshop.plans import workflow
from workshop.plans.annotations import annotations
from workshop.plans.model import parse
from workshop.plans.starter import starter
from workshop.review.records import read

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "layout" / "studio.toml"


def custom(key, at, **values):
    return {"id": key, "kind": "custom", "at": at, "size": [10, 10], **values}


def items(*rows):
    return model.parse({"units": "in", "items": list(rows)})


class Footprints(TestCase):
    def setUp(self):
        self.plan = parse(tomllib.loads(starter("studio")))

    def test_rotation_and_units(self):
        row = custom("A", [50, 100], size=[10, 20], angle=90, clearance=[12, 8, 4, 6])
        obj = items(row)[0]
        for shape, bounds in [
            (obj.body, (40, 95, 60, 105)),
            (obj.zone, (36, 89, 72, 113)),
        ]:
            for actual, expected in zip(shape.bounds, bounds):
                self.assertAlmostEqual(actual, expected * 25.4)
        self.assertEqual(
            items({"id": "K", "kind": "workbench", "at": [50, 100]})[0].size,
            (1829, 762),
        )

    def test_touch_and_shared_access(self):
        parts = items(
            custom("A", [80, 110], clearance=[20, 0, 0, 0]),
            custom("B", [80, 80], angle=180, clearance=[20, 0, 0, 0]),
            custom("C", [90, 80]),
        )
        self.assertFalse(model.inspect(self.plan, parts))
        summary = model.areas(self.plan, parts)["Studio"]
        self.assertAlmostEqual(summary["occupied_m2"], 300 * 25.4**2 / 1e6, 6)
        self.assertAlmostEqual(summary["service_m2"], 200 * 25.4**2 / 1e6, 6)
        self.assertAlmostEqual(
            summary["unallocated_m2"],
            summary["net_m2"] - summary["occupied_m2"] - summary["service_m2"],
            5,
        )

    def test_locate_clearance_collisions_and_door_sweeps(self):
        parts = items(
            custom("A", [30, 30]),
            custom("B", [180, 70]),
            custom("C", [80, 16], clearance=[10, 0, 0, 0]),
            custom("D", [36, 55], clearance=[20, 0, 0, 0]),
            custom("E", [75, 75]),
            custom("F", [79, 78]),
            custom("G", [75, 90], clearance=[20, 0, 0, 0]),
        )
        issues = model.inspect(self.plan, parts)
        self.assertEqual(
            {i["code"] for i in issues},
            {
                "outside-room",
                "clearance-outside-room",
                "collision",
                "door-sweep",
                "blocked-clearance",
                "clearance-door",
            },
        )
        self.assertTrue(any(i["location"] == "A / D1" for i in issues))
        self.assertTrue(
            all(i["action"] and len(i["evidence"]["at_mm"]) == 2 for i in issues)
        )

    def test_opposite_door_approach_is_optional(self):
        parts = items(custom("Cart", [165, 40]))
        self.assertFalse(model.inspect(self.plan, parts))
        approaches = model.approaches(self.plan, 24 * 25.4)
        self.assertEqual(set(approaches), {"D2", "D3"})
        (issue,) = model.inspect(self.plan, parts, approaches)
        self.assertEqual(issue["code"], "door-approach")
        self.assertEqual(issue["location"], "Cart / D2")
        self.assertFalse(model.approaches(self.plan, 0))
        with self.assertRaisesRegex(ValueError, "approach"):
            model.parse(
                {"units": "in", "approach": -1, "items": [custom("Cart", [165, 40])]}
            )

    def test_reject_ambiguous_input(self):
        row = custom("A", [80, 110])
        for change in [
            {"size": None},
            {"size": [True, 1]},
            {"angle": 90.0},
            {"angle": 45},
            {"at": [0, float("nan")]},
            {"id": "=sum()"},
            {"extra": 1},
            {"kind": "unknown"},
            {"clearance": [1, 0, -1, 0]},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                items({**row, **change})
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            items(row, {**row, "id": "a"})
        with self.assertRaisesRegex(ValueError, "units"):
            model.parse({"units": "ft", "items": [row]})

    def test_example_and_deterministic_autoplacement(self):
        for unit in ("in", "mm"):
            plan = parse(tomllib.loads(starter("studio", unit)))
            auto = model.starter(plan)
            self.assertEqual(auto, model.starter(plan))
            for raw in (EXAMPLE.read_bytes(), auto):
                data = tomllib.loads(raw.decode())
                parts = model.parse(data)
                approaches = model.approaches(
                    plan, data["approach"] * model.UNITS[data["units"]]
                )
                self.assertFalse(model.inspect(plan, parts, approaches))
                self.assertEqual(
                    {p.room for p in parts}, {"Studio", "Storage", "Office"}
                )


class LayoutRevisions(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="plan with spaces ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.projects = self.root / "projects"
        self.folder = self.projects / "studio"
        self.source = self.folder / "src" / "layout.toml"

    def cli(self, *args):
        parser = argparse.ArgumentParser()
        layout.register(parser.add_subparsers())
        with (
            patch.object(core, "ROOT", self.root),
            redirect_stdout(io.StringIO()) as buf,
        ):
            code = layout.run(parser.parse_args(["layout", *args, "--json"]))
        return code, json.loads(buf.getvalue())

    def test_scoped_snapshot_and_reproducible_plots(self):
        core.new_project("plan", "studio", base=self.projects)
        base, _ = workflow.build(self.folder, paper="a3", scale=50)
        first, report = layout.build(self.folder, init=True)
        self.assertTrue(report["passed"])
        self.assertEqual(report["source"]["revision"], base.name)
        self.assertEqual(report["paper"], "a3")
        self.assertEqual(report["scale"], 50)
        self.assertEqual(
            report["checks"]["pdf"]["footprint_edges"], 4 * report["items"]
        )
        self.assertEqual(revisions.hashes(first, layout.FILES), report["sha256"])
        self.assertIn("A-102", PdfReader(first / "layout.pdf").pages[0].extract_text())
        doc = ezdxf.readfile(first / "layout.dxf")
        self.assertTrue(all(layer in doc.layers for layer in drawing.LAYERS))
        self.assertEqual(
            len(doc.modelspace().query('LWPOLYLINE[layer=="A-FURN"]')), report["items"]
        )
        self.assertEqual(read(self.folder).directory, base)
        self.assertEqual(self.source.read_bytes(), (first / "layout.toml").read_bytes())
        with self.assertRaisesRegex(ValueError, "already exists"):
            layout.build(self.folder, init=True)
        second, _ = layout.build(self.folder)
        self.assertNotEqual(first, second)
        for path in ["layout.pdf", "review.svg", "items.csv"]:
            self.assertEqual((first / path).read_bytes(), (second / path).read_bytes())

    def test_failure_report_and_full_item_schedule(self):
        fixtures.copy_built(self.projects, "plan", "studio")
        self.source.write_text(
            'units = "in"\nitems = [{ id = "WIDEWWWW", kind = "custom", at = [30,30], size = [12,12] },{ id = "Z", kind = "chair", at = [-500,0] }]\n'
        )
        code, report = self.cli("studio")
        self.assertEqual(code, 1)
        self.assertFalse(report["passed"])
        self.assertIn("Z", report["checks"]["clipped_to_plan"])
        out = Path(report["directory"])
        with (out / "items.csv").open(encoding="utf8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([r["status"] for r in rows], ["review", "review"])
        self.assertAlmostEqual(float(rows[0]["width_mm"]), 12 * 25.4)
        self.assertTrue((out / "checks.json").is_file())
        self.assertEqual(self.cli("--catalog")[0], 0)

    def test_stale_or_modified_design_rejected_before_init(self):
        core.new_project("plan", "studio", base=self.projects)
        with self.assertRaisesRegex(ValueError, "cad build"):
            layout.build(self.folder, True)
        shutil.rmtree(self.folder)
        fixtures.copy_built(self.projects, "plan", "studio")
        base = read(self.folder).directory
        design = self.folder / "design.toml"
        raw = design.read_bytes()
        design.write_bytes(raw + b"\n")
        with self.assertRaisesRegex(ValueError, "Rebuild"):
            layout.build(self.folder, True)
        design.write_bytes(raw)
        (base / "plan.pdf").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Modified"):
            layout.build(self.folder, True)
        self.assertFalse(self.source.exists())

    def test_pdf_readback_rejects_wrong_center(self):
        fixtures.copy_built(self.projects, "plan", "studio")
        out, _ = layout.build(self.folder, True)
        plan = parse(core.read_toml(self.folder / "design.toml"))
        items = model.parse(core.read_toml(self.source))
        x, y = items[0].at
        items[0].at = (x + 100, y)
        with self.assertRaisesRegex(ValueError, "plotted line"):
            drawing.verify_pdf(out / "layout.pdf", plan, annotations(plan), items)

    def test_failed_readback_leaves_no_partial_revision(self):
        fixtures.copy_built(self.projects, "plan", "studio")
        with (
            patch.object(drawing, "verify_pdf", side_effect=ValueError("readback")),
            self.assertRaisesRegex(ValueError, "readback"),
        ):
            layout.build(self.folder, True)
        self.assertFalse(self.source.exists())
        self.assertEqual(list((self.folder / "out").glob("layout-*")), [])
