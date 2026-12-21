"""Validate FreeCAD selection, managed installs, and the NativeIFC acceptance gate."""

import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from integrations import bim
from workshop import apps, core, fleet, freecad, native_bim


class FreeCADTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cad tests ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(os, "environ", os.environ.copy()))
        os.environ.pop("CAD_FREECAD", None)
        self.enterContext(patch.object(freecad, "HOME", self.root / "managed"))

    def test_pinned_packages(self):
        pkg = apps.APPS["freecad"]["packages"]
        self.assertTrue(set(apps.selected(["bim"])) == {"freecad"})
        for system, cpu, release, expected in (
            ("Linux", "x86_64", "", "Linux-x86_64.AppImage"),
            ("Darwin", "arm64", "15.1", "macOS15-arm64.dmg"),
            ("Darwin", "arm64", "14.6", "macOS11-arm64.dmg"),
            ("Darwin", "x86_64", "15.1", "macOS10-x86_64.dmg"),
            ("Windows", "AMD64", "", "Windows-x86_64.7z"),
        ):
            with (
                patch("platform.system", return_value=system),
                patch("platform.machine", return_value=cpu),
                patch("platform.mac_ver", return_value=(release, "", "")),
            ):
                name, digest = freecad.package(pkg)
                self.assertEqual(name, "FreeCAD_26.3-" + expected)
                self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_override_then_managed_then_system(self):
        with (
            patch.object(freecad, "desktop", return_value="managed"),
            patch("shutil.which", return_value="system"),
        ):
            self.assertEqual(apps.locate("freecad"), "managed")
            os.environ["CAD_FREECAD"] = sys.executable
            self.assertEqual(apps.locate("freecad"), sys.executable)
            os.environ["CAD_FREECAD"] = str(self.root / "missing")
            self.assertIsNone(apps.locate("freecad"))
            with self.assertRaisesRegex(ValueError, "override"):
                apps.provision(["bim"], True)

    def test_console_is_paired_and_never_runs_gui(self):
        launcher = self.root / "AppRun"
        with self.assertRaisesRegex(ValueError, "FreeCADCmd"):
            freecad.console(launcher)
        cmd = self.root / "usr/bin/freecadcmd"
        cmd.parent.mkdir(parents=True)
        cmd.touch()
        with patch("subprocess.run") as call:
            call.return_value = subprocess.CompletedProcess(
                [], 0, "FreeCAD 26.3.0 Revision: 20261203", ""
            )
            self.assertEqual(freecad.require(launcher), "26.3.0")
            self.assertEqual(
                call.call_args.args[0], [str(launcher), "freecadcmd", "--version"]
            )
            for banner in (
                "FreeCAD 1.0.0 Revision: 1",
                "FreeCAD 26.30.0",
                "FreeCAD 26.3rc3",
                "FreeCAD 27.1",
                "unrecognized",
            ):
                call.return_value = subprocess.CompletedProcess([], 0, banner, "")
                with self.assertRaises(ValueError):
                    freecad.require(launcher)
            call.side_effect = subprocess.TimeoutExpired([], 20)
            with self.assertRaisesRegex(ValueError, "failed"):
                freecad.require(launcher)

    def test_hash_mismatch_never_executes_or_publishes(self):
        wrong = self.root / "wrong"
        wrong.write_bytes(b"incomplete")
        os.environ["CAD_FREECAD_ARCHIVE"] = str(wrong)
        with (
            patch.object(freecad, "unpack") as extract,
            self.assertRaisesRegex(ValueError, "SHA-256"),
        ):
            freecad.install("release.7z", "0" * 64)
        extract.assert_not_called()
        self.assertFalse(freecad.HOME.exists())

    def test_old_release_is_optional_until_required(self):
        reference = json.loads((apps.ROOT / "setup/reference.json").read_bytes())
        with (
            patch.object(core, "smoke", return_value=reference),
            patch.object(core, "lock_check", return_value="ok"),
            patch.object(core, "locate", return_value="/private/path"),
            patch.object(freecad, "version", return_value="1.0.0"),
        ):
            self.assertTrue(core.doctor([])["ok"])
            for profile in ("workstation", "bim"):
                self.assertFalse(core.doctor([profile])["ok"])
            with (
                patch.object(freecad, "install") as install,
                redirect_stdout(StringIO()),
            ):
                apps.provision(["bim"], False)
                install.assert_not_called()
                apps.provision(["bim"], True)
                install.assert_called_once()

    def test_required_version_is_checked_in_fleet_compare(self):
        report = {
            "ok": True,
            "required": ["bim"],
            "system": "Linux",
            "measurements": {"n": 1},
            "checks": {
                k: "ok"
                for k in (
                    "freecad",
                    "CAD round trip",
                    "dependency lock",
                    "environment",
                    "system",
                    "python",
                    "printer profile",
                )
            },
        }
        with patch.object(fleet, "read", side_effect=lambda p: p):
            old = {**report, "freecad": "1.0.0"}
            new = {**report, "freecad": "26.3.0"}
            for key in fleet.IDENTITY:
                old.setdefault(key, 1)
                new.setdefault(key, 1)
            self.assertEqual(fleet.compare([new, old])["failed_reports"], [2])
            self.assertTrue(fleet.compare([new, {**old, "required": []}])["ok"])

    def test_missing_freecad_receipt_fails_closed(self):
        for f in ("checks.json", "model.ifc", "elements.csv", "levels.csv"):
            (self.root / f).touch()
        with (
            patch.object(
                native_bim.architecture, "validate", return_value=(self.root, {})
            ),
            patch.object(freecad, "console", return_value=["cmd"]),
            patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess([], 0, "", ""),
            ),
            self.assertRaisesRegex(ValueError, "did not complete"),
        ):
            native_bim.roundtrip("executable", self.root, self.root / "stage")

    def test_native_body_and_storey_are_independently_required(self):
        storey = SimpleNamespace(
            Name="Floor",
            IfcClass="IfcBuildingStorey",
            StepId=1,
            Placement=SimpleNamespace(Base=SimpleNamespace(z=0)),
        )
        product = SimpleNamespace(
            Name="Wall", IfcClass="IfcWall", StepId=2, InList=[storey]
        )
        doc = SimpleNamespace(Objects=[storey, product])
        entity = SimpleNamespace(
            Tag="W", is_a=lambda cls=None: "IfcWall" if not cls else cls == "IfcElement"
        )
        level = SimpleNamespace(Name="base", is_a=lambda _: False)
        model = SimpleNamespace(by_id={1: level, 2: entity}.__getitem__)
        with (
            patch.object(bim, "audit", return_value={"ok": True}),
            patch.object(
                bim,
                "_rows",
                side_effect=lambda _, k: (
                    {"base": {"z_mm": 0}}
                    if k == "levels.csv"
                    else {"W": {"level": "base"}}
                ),
            ),
        ):
            storey.Placement.Base.z = 5
            with self.assertRaisesRegex(ValueError, "datum"):
                bim.audit_freecad(self.root, doc, model)
            storey.Placement.Base.z = 0
            product.InList = []
            with self.assertRaisesRegex(ValueError, "storey"):
                bim.audit_freecad(self.root, doc, model)
            product.InList = [storey]
            product.Shape = SimpleNamespace(isNull=lambda: True)
            with self.assertRaisesRegex(ValueError, "solid"):
                bim.audit_freecad(self.root, doc, model)

    def test_bim_check_rejects_non_architecture_project(self):
        proj = self.root / "sample-bldg"
        proj.mkdir()
        (proj / "design.toml").write_text('name = "sample-bldg"\nkind = "building"\n', encoding="utf8")
        with self.assertRaisesRegex(ValueError, r"requires an architecture project.*building"):
            native_bim.roundtrip(self.root / "unused", proj, self.root)
