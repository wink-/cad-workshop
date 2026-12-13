"""Keep local device checks separate from portable reports and project actions."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import machine
from workshop.app import Session


class HardwarePanelTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="workshop station ")
        self.addCleanup(tmp.cleanup)
        self.session = Session(Path(tmp.name), machine.defaults(), demo=True)
        self.session.projects.mkdir()

    @patch("workshop.lab.hardware.status")
    def test_read_only_and_on_demand(self, status):
        status.return_value = {"selected": "CPU", "current": False}
        self.session.dispatch({"op": "dashboard"})
        with (
            patch("workshop.machine.load", return_value=self.session.config),
            patch("workshop.fleet.check", return_value={"ok": True}),
        ):
            self.assertEqual(self.session.dispatch({"op": "fleet"}), {"ok": True})
        with self.assertRaisesRegex(ValueError, "no options"):
            self.session.dispatch({"op": "hardware-info", "save": True})
        status.assert_not_called()
        self.assertEqual(
            self.session.dispatch({"op": "hardware-info"}), status.return_value
        )
        status.assert_called_once_with()
        self.assertEqual(list(self.session.projects.iterdir()), [])

    @patch("workshop.lab.hardware.status")
    def test_workspace_guard(self, status):
        self.session.demo = False
        with (
            patch("workshop.core.data_root", return_value=self.session.home / "other"),
            self.assertRaisesRegex(ValueError, "Workspace changed"),
        ):
            self.session.dispatch({"op": "hardware-info"})
        status.assert_not_called()
