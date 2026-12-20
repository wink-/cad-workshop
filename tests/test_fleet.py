"""Fleet defaults, acceptance reports, and release switching without touching the host checkout."""

from contextlib import redirect_stdout, redirect_stderr
from argparse import Namespace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import os
import shutil
import subprocess
import sys
import tomllib

from setup import release
from workshop import apps, core, fleet, machine
from workshop.__main__ import main


class MachineTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.settings = self.base / "checkout with spaces" / ".cad/machine.json"
        self.settings.parent.mkdir(parents=True)
        self.enterContext(patch.object(machine, "SETTINGS", self.settings))
        # Restoring os.environ with putenv drops empty Git settings on Windows.
        self.enterContext(patch.object(os, "environ", os.environ.copy()))

    def invoke(self, *args):
        out = StringIO()
        with patch.object(sys, "argv", ["cad", *args]), redirect_stdout(out):
            main()
        return out.getvalue()

    def test_configure_and_reset(self):
        self.assertFalse(self.settings.exists())
        self.invoke(
            "machine",
            "configure",
            "--units",
            "mm",
            "--require",
            "print",
            "--require",
            "draft",
        )
        self.invoke("machine", "configure", "--app", "freecad=" + sys.executable)
        settings = machine.load()
        self.assertEqual(settings["units"], "mm")
        self.assertEqual(settings["required"], ["print", "draft"])
        os.environ["CAD_FREECAD"] = "existing"
        machine.apply(settings)
        self.assertEqual(os.environ["CAD_FREECAD"], "existing")
        self.invoke("machine", "configure", "--clear-app", "freecad", "--core-only")
        self.assertEqual(machine.load(), machine.defaults() | {"units": "mm"})
        self.invoke("machine", "reset")
        self.assertEqual(machine.load(), machine.defaults())

    def test_rejects_bad_printer_without_save(self):
        with self.assertRaises(ValueError):
            self.invoke("machine", "configure", "--printer", "../bad")
        self.assertFalse(self.settings.exists())

    def test_settings_used_only_when_appropriate(self):
        machine.save(machine.defaults() | {"units": "mm", "required": ["print"]})
        with patch.object(core, "new_project") as new:
            for args, expected in [
                (("plan", "a"), "mm"),
                (("building", "b", "--units", "in"), "in"),
                (("building", "b", "--from-plan", "a"), None),
                (("part", "c"), None),
            ]:
                self.invoke("new", *args)
                self.assertEqual(new.call_args.kwargs["units"], expected)
        with patch.object(
            core, "doctor", return_value={"checks": [], "ok": True}
        ) as doctor:
            self.invoke("doctor", "--profile", "render")
            self.assertEqual(doctor.call_args.args[0], ["print", "render"])

    def test_printer_default_and_override(self):
        with (
            patch("workshop.parts.catalog.profile"),
            patch("workshop.parts.cli.run") as run,
            patch.object(core, "project", return_value=self.base),
        ):
            self.invoke("machine", "configure", "--printer", "calibrated")
            (self.base / "design.toml").write_text('kind = "part"')
            self.invoke("build", "demo")
            self.assertEqual(run.call_args.args[0].profile, "calibrated")
            self.invoke("build", "demo", "--profile", "generic-pla")
            self.assertEqual(run.call_args.args[0].profile, "generic-pla")

    def test_broken_file_has_reset_path(self):
        self.settings.write_text("not JSON")
        with self.assertRaises(ValueError):
            machine.load()
        self.invoke("machine", "reset")
        self.assertEqual(machine.load(), machine.defaults())

    def report(self):
        names = [
            "CAD round trip",
            "python",
            "system",
            "environment",
            "printer profile",
            "dependency lock",
            *apps.APPS,
        ]
        fake = dict(
            ok=True,
            checks=[
                dict(check=k, status="ok", detail="/private/device") for k in names
            ],
            measurements={"spacer": 4.5},
        )
        with patch.object(core, "doctor", return_value=fake):
            return fleet.check(
                machine.defaults() | {"paths": {"git": "/private/device"}}
            )

    def test_reports_strip_private_details_and_compare_across_os(self):
        data = self.report()
        self.assertNotIn("/private/device", json.dumps(data))
        first, other = self.base / "a.json", self.base / "b.json"
        first.write_text(json.dumps(data))
        other.write_text(
            json.dumps(
                data | {"system": "other", "missing_tools": {"draft": ["librecad"]}}
            )
        )
        self.assertTrue(fleet.compare([first, other])["ok"])
        for change in [
            {"measurements": {"spacer": 4.45}},
            {"ok": False},
            {"release": "0.3.0"},
            {"engine_sha256": "1" * 64},
            {"lock_sha256": "2" * 64},
        ]:
            other.write_text(json.dumps(data | change))
            self.assertFalse(fleet.compare([first, other])["ok"])
        other.write_text("{}")
        with self.assertRaises(ValueError):
            fleet.compare([first, other])

    def test_lock_and_reference_drift_detected(self):
        with (
            patch.object(core, "smoke", return_value={"pilot_opening_mm": 4.5}),
            patch.object(core, "lock_check", side_effect=ValueError("lock drift")),
        ):
            result = core.doctor([])
            self.assertFalse(result["ok"])
            self.assertEqual(
                {row["check"] for row in result["checks"] if row["status"] == "fail"},
                {"dependency lock", "CAD round trip"},
            )

    def test_reference_profile_does_not_mask_missing_native_tools(self):
        reference = json.loads((apps.ROOT / "setup/reference.json").read_text())
        with (
            patch.object(core, "smoke", return_value=reference),
            patch.object(core, "lock_check", return_value="ok"),
            patch.object(core, "locate", return_value=None),
        ):
            self.assertTrue(core.doctor([])["ok"])
            self.assertFalse(core.doctor(["print"])["ok"])


class _ReleaseBase(TestCase):
    @classmethod
    def _git_in(cls, repo, *args):
        return release.git(repo, *args)

    @classmethod
    def _publish_in(cls, repo, version):
        (repo / "pyproject.toml").write_text(
            f'[project]\nversion = "{version}"\n'
        )
        cls._git_in(repo, "add", "-A")
        cls._git_in(
            repo,
            "-c",
            "user.name=Workshop Tests",
            "-c",
            "user.email=tests@localhost",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "test",
        )
        cls._git_in(repo, "tag", "v" + version)
        return cls._git_in(repo, "rev-parse", "HEAD")

    @classmethod
    def setUpClass(cls):
        tpl = TemporaryDirectory()
        cls.addClassCleanup(tpl.cleanup)
        cls._tpl_dir = Path(tpl.name)
        cls._tpl_remote = cls._tpl_dir / "release source"
        tpl_root = cls._tpl_dir / "test station"
        cls._tpl_remote.mkdir()
        tpl_root.mkdir()
        cls._git_in(cls._tpl_remote, "init", "-q", "-b", "main")
        (cls._tpl_remote / "setup").mkdir()
        (cls._tpl_remote / ".gitignore").write_text(
            ".cad/\nprojects/\nprofiles/local/\nout/\n"
        )
        for name in (
            "cad",
            "cad.cmd",
            "uv.lock",
            "setup/install.ps1",
            "setup/install.sh",
        ):
            (cls._tpl_remote / name).write_text("test")
        cls._old = cls._publish_in(cls._tpl_remote, "0.9.0")
        release.git(tpl_root, "clone", "-q", "--no-tags", str(cls._tpl_remote), ".")
        cls._new = cls._publish_in(cls._tpl_remote, "0.10.0")
        cls._git_in(cls._tpl_remote, "tag", "v0.11.0-rc1")
        for name in (
            "projects/private/design.toml",
            "profiles/local/measured.toml",
            ".cad/machine.json",
        ):
            path = tpl_root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("local")

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(StringIO()))
        self.temp = Path(tmp.name)
        shutil.copytree(self._tpl_dir, self.temp, dirs_exist_ok=True)
        self.remote = self.temp / "release source"
        self.root = self.temp / "test station"
        cfg = self.root / ".git" / "config"
        text = cfg.read_text(encoding="utf8")
        old_escaped = str(self._tpl_remote).replace("\\", "\\\\")
        new_escaped = str(self.remote).replace("\\", "\\\\")
        for old_val, new_val in (
            (old_escaped, new_escaped),
            (str(self._tpl_remote), str(self.remote)),
            (self._tpl_remote.resolve().as_posix(), self.remote.resolve().as_posix()),
        ):
            text = text.replace(old_val, new_val)
        cfg.write_text(text, encoding="utf8")
        self.old = self._old
        self.new = self._new
        self.install = self.enterContext(patch.object(release, "install"))

    def git(self, *args):
        return self._git_in(self.remote, *args)

    def publish(self, version):
        return self._publish_in(self.remote, version)

    def run_release(self, command="update", **kwargs):
        options = dict(offline=False, to=None, check=False) | kwargs
        release.run(Namespace(command=command, **options), self.root)

class ReleaseUpdates(_ReleaseBase):
    def test_latest_tag_check_update_rollback_restore(self):
        self.run_release(check=True)
        self.assertEqual(release.clean(self.root), self.old)
        self.install.assert_not_called()
        self.run_release(offline=True)
        self.assertEqual(release.clean(self.root), self.new)
        self.run_release("rollback", offline=True)
        self.assertEqual(release.clean(self.root), self.old)
        self.run_release("recover", offline=True)
        self.assertEqual(release.clean(self.root), self.new)
        self.assertTrue((self.root / ".cad/recover.py").is_file())
        for name in (
            "projects/private/design.toml",
            "profiles/local/measured.toml",
            ".cad/machine.json",
        ):
            self.assertEqual((self.root / name).read_text(), "local")
        self.run_release("rollback", to="v0.9.0")
        self.assertEqual(release.clean(self.root), self.old)

    def test_failed_update_runs_old_installer_offline(self):
        self.install.side_effect = [subprocess.CalledProcessError(1, "install"), None]
        with self.assertRaisesRegex(ValueError, "preceding version was restored"):
            self.run_release()
        self.assertEqual(release.clean(self.root), self.old)
        self.assertEqual(self.install.call_args.args, (self.root, True))
        self.assertFalse((self.root / ".cad" / release.JOURNAL).exists())

    def test_interruption_and_failed_recovery(self):
        self.install.side_effect = ValueError("bad install")
        with self.assertRaisesRegex(ValueError, "Recovery incomplete"):
            self.run_release()
        self.assertTrue((self.root / ".cad" / release.JOURNAL).exists())
        with self.assertRaisesRegex(ValueError, "unfinished"):
            self.run_release()
        self.install.side_effect = None
        self.run_release("recover", offline=True)
        self.assertEqual(release.clean(self.root), self.old)

class ReleaseGuards(_ReleaseBase):
    def test_dirty_checkout_and_unknown_tag(self):
        with self.assertRaises(ValueError):
            self.run_release(to="v0.1.1", offline=True)
        with self.assertRaises(ValueError):
            self.run_release(to="main")
        (self.root / "cad").write_text("uncommitted")
        with self.assertRaisesRegex(ValueError, "local changes"):
            self.run_release()
        self.assertEqual((self.root / "cad").read_text(), "uncommitted")
        self.install.assert_not_called()

    def test_reject_private_files_in_target(self):
        (self.remote / "projects").mkdir()
        path = self.remote / "projects/private.toml"
        path.write_text("test")
        self.git("add", "--force", "projects/private.toml")
        self.publish("0.11.0")
        with self.assertRaisesRegex(ValueError, "private projects"):
            self.run_release()
        self.assertEqual(release.clean(self.root), self.old)

    def test_no_upgrade_from_divergent_branch(self):
        release.git(
            self.root,
            "-c",
            "user.name=Workshop Tests",
            "-c",
            "user.email=tests@localhost",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--allow-empty",
            "-qm",
            "private work",
        )
        with self.assertRaises(ValueError):
            self.run_release()
        self.install.assert_not_called()

    def test_packaged_installer_pins(self):
        here = tomllib.loads((apps.ROOT / "pyproject.toml").read_text())["project"][
            "version"
        ]
        for name in ("deploy.sh", "deploy.ps1"):
            self.assertIn(
                "--branch v" + here + " ", (apps.ROOT / "setup" / name).read_text()
            )
