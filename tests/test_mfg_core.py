"""End-to-end revision, serialization, safety and equipment-library boundaries."""

import json
import shutil
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from tests import fixtures
from workshop import core, evidence
from workshop import manufacturing as mfg
from workshop.__main__ import main
from workshop.manufacturing import packet, profiles
from workshop.parts import catalog, workflow
from workshop.review import records


def command(*args):
    with (
        patch.object(sys, "argv", ["cad", *args, "--json"]),
        redirect_stdout(StringIO()) as output,
    ):
        assert main() == 0
        return json.loads(output.getvalue())


class Project(TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = TemporaryDirectory(prefix="Making test ")
        cls.addClassCleanup(scratch.cleanup)
        cls.base = Path(scratch.name)
        cls.master = fixtures.copy_built(
            cls.base / "source", "part", "fixture", part="plate"
        )
        cls.source = records.read(cls.master).directory.name
        mfg.project_run(cls.master, "fdm", init=True)
        cls.job = Path(
            mfg.project_run(cls.master, "fdm", pack=True)["file"]
        ).parent.name

    def setUp(self):
        tmp = TemporaryDirectory(dir=self.base)
        self.addCleanup(tmp.cleanup)
        self.folder = shutil.copytree(self.master, Path(tmp.name) / "fixture")
        self.jobdir = self.folder / "out" / self.job
        self.config = self.folder / "src/manufacturing/fdm.toml"
        self.archive = self.jobdir / "package.zip"
        self.enterContext(patch.object(core, "project", return_value=self.folder))

    def test_verified_cli_zip_and_digest(self):
        data = command("manufacture", "fixture", "--check", "--pack")
        check = command(
            "verify-manufacturing",
            str(self.archive),
            "--sha256",
            data["archive_sha256"],
        )
        self.assertEqual(check["metrics"], data["metrics"])
        self.assertTrue(check["verified"])
        with ZipFile(self.archive) as z:
            self.assertTrue(
                {"cad/nominal.dxf", "cad/print.3mf", "cad/model.step", "oriented.3mf"}
                <= set(z.namelist())
            )
            for item in z.namelist():
                self.assertEqual(z.read(item), (self.jobdir / item).read_bytes())
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            packet.verify(self.archive, "0" * 64)

    def test_invalid_member_and_modified_contents(self):
        other = self.folder / "bad.zip"
        with ZipFile(self.archive) as src, ZipFile(other, "w") as dst:
            for f in src.namelist():
                dst.writestr(f, src.read(f) + (b"!" if f == "oriented.3mf" else b""))
        with self.assertRaisesRegex(ValueError, "files changed"):
            packet.verify(other)
        with ZipFile(self.archive, "a") as z:
            z.writestr("../escape.gcode", "")
        with self.assertRaisesRegex(ValueError, "Unsupported ZIP"):
            packet.verify(self.archive)
        self.assertFalse((self.folder / "escape.gcode").exists())

    def test_zip_from_other_job(self):
        settings = self.config.read_bytes()
        self.config.write_bytes(settings + b"\n# different input\n")
        replacement = Path(mfg.project_run(self.folder, "fdm", pack=True)["archive"])
        self.config.write_bytes(settings)
        shutil.copyfile(replacement, self.archive)
        with self.assertRaisesRegex(ValueError, "differs from the local job"):
            packet.check(
                self.jobdir,
                "fdm",
                evidence.source_record(self.folder, "part")[1],
                settings,
                True,
            )

    def test_no_overwrite_or_incompatible_route(self):
        with self.assertRaises(FileExistsError):
            command("manufacture", "fixture", "--init")
        with self.assertRaisesRegex(ValueError, "--init"):
            command("manufacture", "fixture", "--process", "laser")
        with self.assertRaisesRegex(ValueError, "Unknown manufacturing"):
            mfg.module("../other")
        with self.assertRaisesRegex(ValueError, "requires a plate"):
            mfg.project_run(
                core.new_project("part", "sleeve", base=self.folder.parent),
                "sheetmetal",
                init=True,
            )

    def test_changed_settings_and_exports(self):
        self.config.write_bytes(self.config.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "settings or CAD"):
            command("manufacture", "fixture", "--check")
        self.config.write_bytes(mfg.template("fdm").read_bytes())
        (self.jobdir / "preview.svg").write_text("changed", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "files changed"):
            command("manufacture", "fixture", "--check")
        self.assertTrue(packet.verify(self.archive)["verified"])

    def test_rebuild_and_design_change(self):
        old = self.folder / "out" / self.source
        shutil.copytree(old, old.with_name("build-99991231-000000-000000Z"))
        with self.assertRaisesRegex(ValueError, "revision changed"):
            command("manufacture", "fixture", "--check")
        design = self.folder / "design.toml"
        design.write_bytes(design.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "Design changed"):
            command("manufacture", "fixture")

    def test_verify_unpacked_and_escape_settings(self):
        self.config.write_bytes(
            self.config.read_bytes() + b"\n# </pre><script>bad()</script>\n"
        )
        job = command("manufacture", "fixture")
        self.assertEqual(command("manufacture", "fixture", "--check"), job)
        page = Path(job["file"]).read_text(encoding="utf8")
        self.assertNotIn("<script>bad()", page)
        self.assertIn("&lt;script&gt;", page)
        with self.assertRaisesRegex(ValueError, "no package"):
            command("manufacture", "fixture", "--pack", "--check")

    def test_failed_job_cannot_replace_existing_result(self):
        before = set((self.folder / "out").iterdir())
        with (
            patch.object(
                mfg.module("fdm"), "run", side_effect=ValueError("Bad setting")
            ),
            self.assertRaisesRegex(ValueError, "Bad setting"),
        ):
            command("manufacture", "fixture", "--pack")
        self.assertEqual(before, set((self.folder / "out").iterdir()))
        self.assertTrue(command("manufacture", "fixture", "--check")["ok"])

    def test_input_race_rejected(self):
        before = set((self.folder / "out").iterdir())
        original = mfg.module("fdm").run

        def change(config, source, output):
            self.config.write_bytes(b"")
            return original(config, source, output)

        with (
            patch.object(mfg.module("fdm"), "run", side_effect=change),
            self.assertRaisesRegex(ValueError, "Settings changed"),
        ):
            command("manufacture", "fixture")
        self.assertEqual(before, set((self.folder / "out").iterdir()))


class Calibration(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        local = self.base / "profiles"
        shutil.copytree(catalog.PROFILES / "print", local / "print")
        self.enterContext(patch.object(catalog, "PROFILES", local))

    def test_library_tracks_coupon_and_review_after_changes(self):
        data = command(
            "print-profiles",
            "bench",
            "--init",
            "--printer",
            "Test printer",
            "--material",
            "PLA",
        )
        self.assertEqual(data["profiles"][0]["status"], "no coupon record")
        folder = core.new_project(
            "part", "coupon", base=self.base / "projects", part="coupon"
        )
        workflow.build(folder, "bench")
        workflow.calibrate(folder, [4.15, 4.25, 4.35, 4.45, 4.55], "bench-v2")
        entry = profiles.describe("bench-v2")
        self.assertEqual(entry["settings"]["hole_correction_mm"], 0.15)
        self.assertEqual(entry["coupon"]["mesh_bores_mm"], [4.3, 4.4, 4.5, 4.6, 4.7])
        self.assertIn("coupon recorded", entry["status"])
        other = profiles.initialize("different", "Test two", "PETG", "bench-v2")
        self.assertTrue(other.exists())
        self.assertEqual(catalog.profile("different").hole_correction_mm, 0)
        path = catalog.profile_path("bench-v2")
        path.write_text(
            path.read_text(encoding="utf8").replace('"PLA"', '"ABS"'), encoding="utf8"
        )
        self.assertIn("profile changed", profiles.describe("bench-v2")["status"])

    def test_no_shared_edits_or_duplicates(self):
        with self.assertRaises(ValueError):
            profiles.initialize("generic-pla", "Demo", "ABS")
        with self.assertRaises(ValueError):
            profiles.initialize("../bad", "Demo", "ABS")
        profiles.initialize("shop", "Desk", "PLA")
        with self.assertRaises(FileExistsError):
            profiles.initialize("shop", "Other", "ABS")
        self.assertEqual(catalog.profile("shop").printer, "Desk")
