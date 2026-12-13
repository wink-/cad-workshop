"""Machine advice is local, read-only and independent of the active design."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import capabilities, machine
from workshop.app import Session


class CapabilityPanelTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="workshop advice ")
        self.addCleanup(tmp.cleanup)
        self.session = Session(Path(tmp.name), machine.defaults(), demo=True)
        self.session.projects.mkdir()
        self.overview = self.enterContext(patch.object(capabilities, "overview"))

    def check(self, **args):
        return self.session.dispatch({"op": "capabilities", **args})

    def test_on_demand_and_project_independent(self):
        dashboard = self.session.dispatch({"op": "dashboard"})
        self.assertEqual(set(dashboard["tasks"]), set(capabilities.TASKS))
        self.assertNotIn("resources", dashboard)
        self.overview.assert_not_called()
        self.overview.return_value = {"recommend": {"status": "check"}}
        self.assertEqual(self.check(), self.overview.return_value)
        self.overview.assert_called_once_with(task="render")
        for task in capabilities.TASKS:
            args = dict(task=task, ram_mib=1, vram_mib=512, disk_mib=2**31 - 1)
            self.check(**args)
            self.overview.assert_called_with(**args)
        self.assertEqual(list(self.session.projects.iterdir()), [])

    def test_reject_invalid_estimates_and_extra_options_before_read(self):
        for key in ("ram_mib", "vram_mib", "disk_mib"):
            for value in (0, -1, True, 1.5, 2**31, "512", None):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.check(**{key: value})
        for args in (
            {"task": "refresh"},
            {"task": ["render"]},
            {"task": None},
            {"name": "project"},
            {"save": True},
            {"path": "file"},
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.check(**args)
        self.overview.assert_not_called()

    def test_workspace_guard_and_private_error_handling(self):
        self.session.demo = False
        with (
            patch("workshop.core.data_root", return_value=self.session.home / "other"),
            self.assertRaisesRegex(ValueError, "Workspace changed"),
        ):
            self.check()
        self.overview.assert_not_called()
        self.session.demo = True
        self.overview.side_effect = ValueError("private/path")
        with self.assertRaises(ValueError) as failure:
            self.check()
        self.assertNotIn("private", str(failure.exception))
