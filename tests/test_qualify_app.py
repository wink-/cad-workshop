"""Offline vision reports are replayed once, separately from CAD benchmark runs."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import machine
from workshop.app import Session
from workshop.benchmark import drawings, qualification
from workshop.intelligence import protocol


class VisionReplayIntegration(TestCase):
    def test_replay_synthetic_timeout_and_reject_changed_summary(self):
        variant = drawings.VARIANTS[0]
        report = qualification.evaluate(
            [
                dict(
                    provider="local",
                    transport="ollama",
                    model="synthetic-test",
                    variant=variant,
                    case_sha256=protocol.digest(drawings.case(variant)),
                    status="timeout",
                    raw="",
                    seconds=300,
                    input_tokens=None,
                    output_tokens=None,
                    peak_rss_mib=None,
                    cost_usd=None,
                )
            ]
        )
        home = Path(self.enterContext(TemporaryDirectory(prefix="vision test ")))
        app = Session(home, machine.defaults(), demo=True)

        def inspect():
            return app.dispatch({"op": "vision-comparison", "text": json.dumps(report)})

        summary = inspect()
        self.assertEqual(summary, report["summary"])
        self.assertEqual(summary["status"], "incomplete")
        local = next(p for p in summary["providers"] if p["provider"] == "local")
        self.assertEqual(local["failed"], 1)
        self.assertEqual(local["missing"], 2)
        self.assertIsNone(local["cost_usd"])
        report["summary"]["status"] = "needs_review"
        with self.assertRaisesRegex(ValueError, "could not be verified"):
            inspect()
        self.assertIsNone(app.benchmarks)
        self.assertEqual(list(home.iterdir()), [])


class VisionComparisonTests(TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory(prefix="vision replay ")))
        self.session = Session(home, machine.defaults(), demo=True)
        self.replay = self.enterContext(patch.object(qualification, "replay"))

    def inspect(self, **params):
        return self.session.dispatch({"op": "vision-comparison", **params})

    def test_return_only_replayed_summary_without_session_or_project_data(self):
        summary = {
            "status": "incomplete",
            "providers": [
                {
                    "provider": "local",
                    "model": "<b>synthetic</b>",
                    "completed": 1,
                    "total": 3,
                    "correct": 2,
                    "fields": 7,
                    "missed": 1,
                    "false_positives": 0,
                    "median_seconds": None,
                    "peak_rss_mib": None,
                    "cost_usd": 0,
                    "passed": False,
                }
            ],
            "notes": ["<img src=x>"],
        }
        self.replay.return_value = {"summary": summary, "attempts": ["private"]}
        text = '{"summary":{"status":"blocked"},"elapsed":1.0}'
        result = self.inspect(text=text)
        self.assertEqual(result, summary)
        self.assertNotIn("private", json.dumps(result))
        self.replay.assert_called_once_with(json.loads(text))
        self.assertIs(type(self.replay.call_args.args[0]["elapsed"]), float)
        self.assertIsNone(self.session.benchmarks)
        self.assertEqual(list(self.session.home.iterdir()), [])

    def test_reject_options_paths_and_invalid_json_before_replay(self):
        for params in (
            {},
            {"path": "report.json"},
            {"text": "report.json"},
            {"text": {}, "action": "run"},
            {"text": "{}", "send": True},
            {"text": "{}", "project": "other"},
            {"text": "[]"},
            {"text": '{"a":1,"a":2}'},
            {"text": '{"seconds":NaN}'},
            {"text": " " * 1048576 + "{}"},
        ):
            with self.assertRaises(ValueError):
                self.inspect(**params)
        self.replay.assert_not_called()

    def test_workspace_and_failed_replay(self):
        self.session.demo = False
        with (
            patch("workshop.core.data_root", return_value=self.session.home / "other"),
            self.assertRaisesRegex(ValueError, "Workspace changed"),
        ):
            self.inspect(text="{}")
        self.replay.assert_not_called()
        self.session.demo = True
        self.replay.side_effect = ValueError("private/path")
        with self.assertRaisesRegex(ValueError, "could not be verified") as error:
            self.inspect(text="{}")
        self.assertNotIn("private", str(error.exception))
        self.assertIsNone(self.session.benchmarks)
