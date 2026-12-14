"""Cross-workflow tests for the private dashboard, experiments and packages."""

import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from tests import fixtures
from workshop import core, desk, handoff, variants
from workshop.review import records, delta, model, sheet


class StudioTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="studio tpl ")
        cls.addClassCleanup(tmp.cleanup)
        template_projects = Path(tmp.name) / "projects"
        cls._plate_tpl = fixtures.copy_built(
            template_projects, "part", "fixture", part="plate"
        )
        cls._rev_name = records.read(cls._plate_tpl).directory.name

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.projects = self.root / "projects"
        self.plate = shutil.copytree(self._plate_tpl, self.projects / "fixture")
        self.rev = self.plate / "out" / self._rev_name

    def test_verified_handoff_excludes_private_sources(self):
        (self.plate / "brief.md").write_text("private-survey")
        (self.plate / "src" / "client.csv").write_text("private-survey")
        (self.rev / "extra.step").write_text("private-survey")
        info = handoff.release(self.plate)
        path = Path(info["archive"])
        self.assertEqual(handoff.verify(path, info["archive_sha256"]), info)
        with ZipFile(path) as archive:
            self.assertEqual(
                set(archive.namelist()),
                set(core.workflow("part").FILES) | {"manifest.json", "checks.json"},
            )
            self.assertNotIn(
                b"private-survey", b"".join(archive.read(k) for k in archive.namelist())
            )
        with self.assertRaises(ValueError):
            handoff.release(self.plate)
        with self.assertRaises(ValueError):
            handoff.verify(path, "0" * 64)
        with ZipFile(path, "a") as archive:
            archive.writestr("../invalid", "extra")
        with self.assertRaises(ValueError):
            handoff.verify(path)

    def test_corrupt_member_and_false_measurement(self):
        path = Path(handoff.release(self.plate)["archive"])
        other = self.root / "corrupt.zip"
        with ZipFile(path) as original, ZipFile(other, "w") as corrupt:
            for name in original.namelist():
                corrupt.writestr(
                    name, original.read(name) if name != "print.3mf" else b"wrong"
                )
        with self.assertRaisesRegex(ValueError, "integrity"):
            handoff.verify(other)
        report = self.rev / "checks.json"
        data = json.loads(report.read_bytes())
        data["min_wall_mm"] = 500
        report.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Validation report differs"):
            handoff.release(self.plate)

    def test_recheck_master_before_packaging(self):
        source = self.plate / "design.toml"

        def change():
            source.write_bytes(source.read_bytes() + b"\n# concurrent edit")
            return {}

        with (
            patch.object(handoff, "version", side_effect=change),
            self.assertRaisesRegex(ValueError, "Design changed"),
        ):
            handoff.release(self.plate)
        self.assertFalse(list((self.plate / "releases").glob("*.zip")))

    def test_numeric_options_and_no_writeback(self):
        orig = (self.plate / "design.toml").read_bytes()
        dest, data = variants.build(
            self.plate, "dimensions.pitch_x_mm", ["54", "900", "58"]
        )
        self.assertEqual([row["ok"] for row in data["options"]], [True, False, True])
        self.assertEqual(data["options"][0]["metrics"]["pitch_x_mm"], 54)
        self.assertEqual((self.plate / "design.toml").read_bytes(), orig)
        self.assertEqual(records.history(self.plate), [self.rev.name])
        self.assertIn("Rejected", (dest / "index.html").read_text(encoding="utf8"))
        self.assertFalse((dest / "option-02").exists())
        with self.assertRaises(ValueError):
            variants.build(self.plate, "scale", ["54"] * 13)

    def test_numeric_inputs_preserve_comments_and_sections(self):
        source = b"# example\r\nheight = 2\r\n[building]\r\nheight = 3.5  # hi\r\n"
        self.assertEqual(
            variants.change(source, "building.height", "4"),
            source.replace(b"3.5", b"4"),
        )
        for value in ("nan", "inf", "4\nother = 2", "1e999", "12+3"):
            with self.assertRaises(ValueError):
                variants.change(source, "height", value)
        with self.assertRaises(ValueError):
            variants.change(source, "missing", "12")

    def test_project_index_private_and_stale(self):
        p = core.new_project("plan", "rooms", base=self.projects)
        (p / "brief.md").write_text("private-survey")
        bad = core.new_project("building", "bad", base=self.projects)
        (bad / "design.toml").write_bytes(b"broken = ")
        with patch.object(core, "ROOT", self.root):
            dest, rows = desk.build()
            self.assertEqual(
                [r["state"] for r in rows], ["Check files", "Current", "Unbuilt"]
            )
            page = (dest / "index.html").read_text(encoding="utf8")
            self.assertNotIn("private-survey", page)
            self.assertIn("data:image/svg+xml", page)
            with self.assertRaises(ValueError):
                desk.build(portable=True)
            portable, _ = desk.build(["fixture"], True)
            self.assertTrue((portable / "exports/fixture/design/model.step").is_file())
            self.assertFalse((portable / "exports/rooms").exists())
            (self.plate / "design.toml").write_bytes(
                (self.rev / "design.toml").read_bytes() + b"\n"
            )
            self.assertEqual(desk.build(["fixture"])[1][0]["state"], "Rebuild")
            with self.assertRaises(ValueError):
                desk.build(["fixture"], True)

    def test_stock_plan_links_only_matching_outputs(self):
        book = fixtures.copy_built(
            self.projects, "cabinet", "case", cutting_kwargs={}
        )
        cut = next((book / "out").glob("cutting-*Z"))
        with patch.object(core, "ROOT", self.root):
            _, rows = desk.build(["case"], True)
            self.assertEqual(len(rows[0]["groups"]), 2)
            (cut / "stock.csv").write_bytes(b"changed")
            _, rows = desk.build(["case"])
            self.assertEqual(rows[0]["state"], "Review")
            self.assertEqual(len(rows[0]["groups"]), 1)

    def test_step_comparison_on_new_projects(self):
        for kind, name, key, value in [
            ("cabinet", "case", "shelves", "2"),
            ("custom", "tray", "parameters.width", "104"),
        ]:
            folder = fixtures.copy_built(self.projects, kind, name)
            engine = core.workflow(kind)
            a = records.read(folder)
            (folder / "design.toml").write_bytes(
                variants.change(a.files["design.toml"], key, value)
            )
            engine.build(folder)
            b = records.read(folder)
            report = delta.compare(a, b, [key])
            self.assertIn(key, report["metrics"])
            self.assertIn("LOCK_CHANGED", [f["code"] for f in report["findings"]])
            self.assertIn("<polyline", sheet.render(a, b, report))
            self.assertEqual(len(model.bodies(b)[0]), b.report.get("panels", 1))
            self.assertEqual("material" in report, kind == "custom")
