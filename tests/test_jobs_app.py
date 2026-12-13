"""The Fleet queue monitor exposes only an explicit, workspace-local snapshot."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import machine
from workshop.app import Session


class QueuePanelTests(TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory(prefix="queue app ")))
        self.session = Session(home, machine.defaults())
        self.session.projects.mkdir()
        self.root = self.enterContext(
            patch("workshop.core.data_root", return_value=home)
        )
        self.listing = self.enterContext(patch("workshop.jobs.listing"))

    def test_demo_never_reads_personal_jobs(self):
        self.session.demo = True
        self.assertEqual(
            self.session.dispatch({"op": "jobs"}), {"counts": {}, "items": []}
        )
        self.listing.assert_not_called()

    def test_reject_options_and_writes_before_reading(self):
        for extra in (
            {"action": "run"},
            {"id": "abc"},
            {"path": "other"},
            {"limit": 1},
        ):
            with (
                self.subTest(extra=extra),
                self.assertRaisesRegex(ValueError, "options"),
            ):
                self.session.dispatch({"op": "jobs", **extra})
        self.listing.assert_not_called()

    def test_bounded_projection_stays_separate_from_portable_reports(self):
        self.assertNotIn("jobs", self.session.dispatch({"op": "dashboard"}))
        with (
            patch("workshop.machine.load", return_value=self.session.config),
            patch("workshop.fleet.check", return_value={"ok": True}),
        ):
            self.assertEqual(self.session.dispatch({"op": "fleet"}), {"ok": True})
        self.listing.assert_not_called()
        job = {
            "project": "fixture",
            "task": "render",
            "status": "succeeded",
            "reason": None,
            "retry_of": "0123456789ab",
            "renderer": "CPU",
            "ram_mib": 512,
        }
        self.listing.return_value = {
            "counts": {"succeeded": 51},
            "items": [
                dict(
                    job,
                    id=f"{i:012x}",
                    receipt={"renderer": "CPU", "output": "private"},
                    extra="hidden",
                )
                for i in range(51)
            ],
        }
        data = self.session.dispatch({"op": "jobs"})
        self.listing.assert_called_once_with()
        self.assertEqual(data["counts"], {"succeeded": 51})
        self.assertEqual(len(data["items"]), 50)
        row = data["items"][0]
        self.assertEqual({k: row[k] for k in job}, job)
        self.assertEqual(row["recorded_renderer"], "CPU")
        self.assertNotIn("receipt", row)
        self.assertNotIn("extra", row)

    def test_workspace_switch_and_private_diagnostics(self):
        other = self.session.home / "other"
        self.root.return_value = other
        with self.assertRaisesRegex(ValueError, "Workspace changed"):
            self.session.dispatch({"op": "jobs"})
        self.listing.assert_not_called()
        self.root.side_effect = [self.session.home, other, self.session.home]
        with self.assertRaisesRegex(ValueError, "Workspace changed"):
            self.session.dispatch({"op": "jobs"})
        self.listing.side_effect = ValueError("private/path")
        with self.assertRaises(ValueError) as failure:
            self.session.dispatch({"op": "jobs"})
        self.assertNotIn("private", str(failure.exception))
