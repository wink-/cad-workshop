"""End-to-end IFC export against the real plan and shed workflows."""

import argparse
import csv
import io
import json
import re
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import bim, core, revisions
from workshop.buildings import workflow as buildings
from workshop.plans import workflow as plans
from workshop.review import records


def index(path):
    with (path / "elements.csv").open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


def lookup(step, row):
    tag = f"={row['ifc_class'].upper()}('{row['global_id']}',"
    return next(line.partition("=")[0] for line in step.splitlines() if tag in line)


class PlanExport(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="ifc test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = core.new_project("plan", "studio", base=self.root / "projects")
        self.revision, _ = plans.build(self.folder)
        self.design = self.folder / "design.toml"

    def test_command_and_semantic_relationships(self):
        parser = argparse.ArgumentParser()
        bim.register(parser.add_subparsers())
        output = io.StringIO()
        with patch.object(core, "ROOT", self.root), redirect_stdout(output):
            self.assertEqual(bim.run(parser.parse_args(["ifc", "studio", "--json"])), 0)
        report = json.loads(output.getvalue())
        path = Path(report["output"])
        self.assertEqual(report["height_source"], "assumed 8 ft")
        self.assertEqual(report["wall_height_mm"], 2438.4)
        self.assertEqual(
            report["sha256"], revisions.hashes(path, ["model.ifc", "elements.csv"])
        )
        self.assertEqual(report["revision"], self.revision.name)
        self.assertEqual(report["record_sha256"], records.read(self.folder).digest)
        self.assertEqual(records.history(self.folder), [self.revision.name])
        step = (path / "model.ifc").read_text(encoding="ascii")
        self.assertIn("FILE_SCHEMA(('IFC4'))", step)
        self.assertIn("IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.)", step)
        self.assertIn("IFCBUILDINGSTOREY(", step)
        self.assertIn(report["record_sha256"], step)
        self.assertIn("IFCPROPERTYSINGLEVALUE('Swing',$,IFCLABEL('right'),$)", step)
        self.assertIn("IFCRELCONTAINEDINSPATIALSTRUCTURE(", step)
        self.assertEqual(step.count("=IFCWALL("), 6)
        self.assertEqual(step.count("=IFCSPACE("), 3)
        self.assertEqual(step.count("=IFCRELVOIDSELEMENT("), 8)
        self.assertEqual(step.count("=IFCRELFILLSELEMENT("), 8)
        rows = index(path)
        self.assertEqual(len(rows), len({r["global_id"] for r in rows}))
        for row in rows:
            self.assertRegex(row["global_id"], r"^[0-3][A-Za-z0-9_$]{21}$")
            self.assertTrue(lookup(step, row))
        w = next(r for r in rows if r["id"] == "W2" and r["role"] == "window")
        wall = next(r for r in rows if r["id"] == "west")
        void = next(r for r in rows if r["id"] == "W2" and r["role"] == "opening")
        self.assertAlmostEqual(float(w["sill_mm"]), 36 * 25.4)
        self.assertAlmostEqual(float(w["y_min_mm"]), 78 * 25.4)
        self.assertRegex(
            step,
            rf"IFCRELVOIDSELEMENT\(.*,{lookup(step, wall)},{lookup(step, void)}\);",
        )
        self.assertRegex(
            step, rf"IFCRELFILLSELEMENT\(.*,{lookup(step, void)},{lookup(step, w)}\);"
        )
        self.assertEqual(bim.step.string("O'Neil\\B"), "'O''Neil\\\\B'")

    def test_reversed_host_keeps_world_opening_bounds(self):
        before, _ = bim.export(self.folder)
        source = self.design.read_text(encoding="utf8")
        reversed_axis = (
            source.replace("[3, 213], end = [285, 213]", "[285, 213], end = [3, 213]")
            .replace("offset = 57,", "offset = 165,")
            .replace("offset = 201,", "offset = 27,")
        )
        self.design.write_text(reversed_axis, encoding="utf8")
        plans.build(self.folder)
        after, _ = bim.export(self.folder)
        step = (after / "model.ifc").read_text(encoding="ascii")
        self.assertIn("IFCDIRECTION((-1.,0.,0.))", step)

        def w3(path):
            return next(
                r for r in index(path) if r["role"] == "opening" and r["id"] == "W3"
            )

        first, second = w3(before), w3(after)
        self.assertNotEqual(first.pop("offset_mm"), second.pop("offset_mm"))
        self.assertEqual(first, second)

    def test_historical_builds_and_persistent_ids(self):
        before, _ = bim.export(self.folder)
        source = self.design.read_text(encoding="utf8")
        self.design.write_text(
            source.replace("offset = 93,", "offset = 94,"), encoding="utf8"
        )
        with self.assertRaisesRegex(ValueError, "Design changed"):
            bim.export(self.folder)
        latest, _ = plans.build(self.folder)
        after, report = bim.export(self.folder, height_mm=2600)
        self.assertEqual(report["revision"], latest.name)
        self.assertEqual(report["wall_height_mm"], 2600)
        original, _ = bim.export(self.folder, revision=self.revision.name)
        self.assertNotEqual(before, original)
        self.assertEqual(index(before), index(original))
        first = {r["global_id"]: r for r in index(before)}
        second = {r["global_id"]: r for r in index(after)}
        self.assertEqual(first.keys(), second.keys())
        w = next(r for r in first.values() if r["id"] == "W1" and r["role"] == "window")
        self.assertAlmostEqual(
            float(second[w["global_id"]]["x_min_mm"]) - float(w["x_min_mm"]), 25.4
        )

    def test_reject_invalid_height_modified_input_or_failed_readback(self):
        for height in (0, float("nan"), 2000):
            with self.assertRaises(ValueError):
                bim.export(self.folder, height_mm=height)
        with self.assertRaisesRegex(ValueError, "Unknown revision"):
            bim.export(self.folder, revision="../studio")
        report = self.revision / "checks.json"
        original = report.read_bytes()
        data = json.loads(original)
        data["net_m2"] += 1
        report.write_text(json.dumps(data), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Room area mismatch"):
            bim.export(self.folder)
        report.write_bytes(original)
        (self.revision / "walls.csv").write_text("bad", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Modified revision"):
            bim.export(self.folder)
        self.assertEqual(list((self.folder / "out").iterdir()), [self.revision])


class BuildingExport(TestCase):
    def test_separate_frame_geometry_and_shell_quantities(self):
        with TemporaryDirectory() as tmp:
            folder = core.new_project("building", "shed", base=Path(tmp), units="mm")
            _, build = buildings.build(folder)
            with self.assertRaisesRegex(ValueError, "wall_height"):
                bim.export(folder, height_mm=2700)
            path, report = bim.export(folder)
            shell = (path / "model.ifc").read_text(encoding="ascii")
            frame = (path / "framing.ifc").read_text(encoding="ascii")
            self.assertEqual(shell.count("=IFCROOF("), 1)
            self.assertEqual(shell.count("=IFCSLAB("), 3)
            self.assertIn(".GABLE_ROOF.", shell)
            self.assertIn(".RAFTER.", frame)
            self.assertNotIn("=IFCMEMBER(", shell)
            self.assertNotIn("=IFCSLAB(", frame)
            self.assertEqual(
                frame.count("=IFCMEMBER("), build["checks"]["framing_solids"]
            )
            self.assertEqual(report["height_source"], "building design")
            rows = index(path)
            self.assertEqual(
                sum(bool(r["volume_m3"]) for r in rows if r["file"] == "model.ifc"),
                build["checks"]["envelope_solids"],
            )
            floor = next(r for r in rows if r["role"] == "floor-zone")
            self.assertEqual(float(floor["z_min_mm"]), -8 * 25.4)
            self.assertEqual(float(floor["z_max_mm"]), 0)
            self.assertEqual(len(rows), len({r["global_id"] for r in rows}))
            for text in (shell, frame):
                ids = re.findall(r"=IFC[A-Z]+\('([0-3][A-Za-z0-9_$]{21})',", text)
                self.assertEqual(len(set(ids)), len(ids))
