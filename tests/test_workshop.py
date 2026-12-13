import csv
import json
import os
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from examples.shed.pilot import build
from workshop import apps, core


class BootstrapTests(unittest.TestCase):
    def test_targets(self):
        with (apps.ROOT / "setup/uv.csv").open() as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(
            {row["platform"] for row in rows},
            {"Linux-x86_64", "Darwin-x86_64", "Darwin-arm64", "Windows-AMD64"},
        )
        self.assertEqual(len(rows), 4)
        for row in rows:
            self.assertRegex(row["sha256"], r"^[a-f0-9]{64}$")
            self.assertTrue(row["url"].startswith("https://files.pythonhosted.org/"))
            self.assertIn("uv-" + row["version"] + "-", row["url"])

    def test_all_native_commands(self):
        self.assertEqual(set(apps.selected(apps.PROFILES)), set(apps.APPS))
        for name, app in apps.APPS.items():
            if name == "freecad":
                self.assertIn("packages", app)
                continue
            for host, manager in (
                ("Darwin", "brew"),
                ("Windows", "winget"),
                ("Linux", ("sudo", "npm")),
            ):
                self.assertIn(
                    apps.command_for(app, host)[0],
                    (manager,) if isinstance(manager, str) else manager,
                )

    @patch("workshop.apps.subprocess.run")
    @patch("workshop.apps.locate", return_value=None)
    def test_apps_preview_never_installs(self, locate, run):
        with patch.dict(os.environ, {}, clear=True):
            apps.provision(["workstation", "print"], False)
        run.assert_not_called()

    @patch("workshop.apps.subprocess.run")
    @patch("workshop.apps.locate", return_value="installed")
    def test_skip_existing_apps(self, locate, run):
        with patch("workshop.freecad.version", return_value="26.3.0"):
            apps.provision(["workstation", "workstation"], True)
        run.assert_not_called()
        self.assertEqual(locate.call_count, 3)

    @patch("workshop.core.locate", return_value=None)
    @patch("workshop.core.smoke")
    def test_missing_desktop_tools(self, smoke, locate):
        smoke.return_value = json.loads(
            (core.ROOT / "setup/reference.json").read_text()
        )
        self.assertTrue(core.doctor([])["ok"])
        self.assertFalse(core.doctor(["workstation"])["ok"])

    @patch("workshop.core.smoke", side_effect=ValueError("invalid STEP"))
    def test_failed_export_fails_doctor(self, smoke):
        checks = core.doctor([])
        self.assertFalse(checks["ok"])
        self.assertIn("invalid STEP", str(checks))


class ProjectTests(unittest.TestCase):
    def test_templates_and_exclusive_creation(self):
        with TemporaryDirectory() as tmp:
            for kind in core.TEMPLATES:
                path = core.new_project(kind, "my-" + kind, Path(tmp))
                self.assertEqual(core.read_toml(path / "design.toml")["kind"], kind)
                self.assertTrue((path / "references").is_dir())
                self.assertTrue((path / "src").is_dir())
                (path / "brief.md").write_text("original")
                with self.assertRaises(FileExistsError):
                    core.new_project(kind, path.name, Path(tmp))
                self.assertEqual((path / "brief.md").read_text(), "original")

    def test_reject_unportable_names(self):
        with TemporaryDirectory() as tmp:
            for name in (
                "",
                "..",
                "../escape",
                "dir/file",
                "nul",
                "lpt2",
                "a:b",
                "a.",
                "a" * 64,
            ):
                with self.assertRaises(ValueError):
                    core.new_project("plan", name, Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])


class ExchangeTests(unittest.TestCase):
    def test_reference(self):
        with TemporaryDirectory() as tmp, patch.object(core, "ROOT", Path(tmp)):
            out = core.example()
            for variant, width in (("baseline", 1524), ("revision", 1828.8)):
                folder = out / variant
                data = json.loads((folder / "checks.json").read_text())
                self.assertEqual(data["step_opening_mm"], width)
                self.assertEqual(data["dxf_opening_mm"], width)
                self.assertAlmostEqual(data["miniature_opening_mm"], width / 50)
                self.assertEqual(data["step_solids"], 1)
                self.assertEqual(data["footprint_sq_ft"], 120)
                self.assertTrue(
                    ET.parse(folder / "review.svg").getroot().tag.endswith("svg")
                )

    def test_invalid_opening(self):
        spec = core.read_toml(core.SAMPLE / "shed.toml")
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError, "Opening"):
            build(Path(tmp), **(spec | {"opening": 200}))

    def test_failed_revision_leaves_no_partial_release(self):
        with TemporaryDirectory() as tmp, patch.object(core, "ROOT", Path(tmp)):
            with patch(
                "examples.shed.pilot.build", side_effect=[{}, ValueError("revision")]
            ):
                with self.assertRaisesRegex(ValueError, "revision"):
                    core.example()
            self.assertEqual(list((Path(tmp) / "out").iterdir()), [])
