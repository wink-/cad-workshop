"""Private synthetic workspace, real ledgers, and no external inference."""

import argparse
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import core, intelligence, machine
from workshop.benchmark import drawings
from workshop.intelligence import (
    gemini,
    ledger,
    ollama,
    projects,
    protocol,
    routing,
    workflow,
)
from workshop.review import records, server


def parse(*argv):
    parser = argparse.ArgumentParser()
    intelligence.register(parser.add_subparsers(dest="command"))
    return parser.parse_args(["ai", *map(str, argv)])


def run(*args):
    return workflow.run(parse(*args))


def resources():
    return {
        "inventory": {"software": {"ollama": {"installed": True}}},
        "resources": {"ram_available_mib": 5000, "gpu_free_mib": None},
        "capabilities": {"store": "current"},
        "recommend": {"status": "check", "max_jobs": 1},
    }


class Protocol(TestCase):
    def test_decimal_threshold_and_disagreement(self):
        self.assertEqual(protocol.finding(7.01, 7), "match")
        self.assertEqual(protocol.finding(6.98999, 7), "conflict")
        ra, rb = drawings.control(), drawings.control()
        rb["observations"][2]["observed_mm"] += 1
        self.assertEqual(protocol.disagreements([ra, rb]), ["pitch_x"])
        rb["observations"][0].update(observed_mm=None, finding="unknown")
        self.assertEqual(len(protocol.disagreements([ra, rb])), 2)

    def test_reject_untrusted_fields(self):
        for change in (
            {"observed_mm": True},
            {"observed_mm": float("nan")},
            {"observed_mm": None},
            {"finding": "unknown"},
            {"evidence": " "},
            {"evidence": "\u202eabc"},
            {"evidence": "x" * 301},
            {"field": "pitch_x"},
            {"field": "other"},
            {"action": "build"},
            {"field": []},
            {"observed_mm": 10**330},
        ):
            response = drawings.control()
            response["observations"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                protocol.validate(drawings.case(), response)

    def test_cli_prevents_project_to_cloud(self):
        for argv in (
            ("review", "--provider", "gemini", "--project", "plate"),
            (
                "trial",
                "--provider",
                "gemini",
                "--output",
                "folder",
                "--project",
                "plate",
            ),
            ("trial", "--provider", "gemini", "--output", "folder", "--send", "x"),
            ("plan", "--project", "plate", "--drawing"),
        ):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                parse(*argv)


class Isolated(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory(prefix="review trial ")))
        self.enterContext(
            patch.object(machine, "SETTINGS", self.home / ".cad" / "machine.json")
        )
        self.enterContext(patch.object(core, "data_root", return_value=self.home))
        self.db = machine.SETTINGS.with_name("reviews.sqlite3")
        self.live = resources()
        self.enterContext(
            patch("workshop.capabilities.overview", return_value=self.live)
        )
        self.enterContext(
            patch.object(
                gemini,
                "info",
                return_value={"detected": True, "pinned": True, "model": gemini.MODEL},
            )
        )
        self.cloud = self.enterContext(patch.object(gemini, "invoke"))
        self.local = self.enterContext(patch.object(ollama, "invoke"))


class PrivateReview(Isolated):
    @classmethod
    def setUpClass(cls):
        base = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.folder = fixtures.copy_built(base, "part", "fixture", part="plate")
        cls.dest = records.read(cls.folder).directory

    def setUp(self):
        super().setUp()
        self.target = shutil.copytree(self.folder, self.home / "projects" / "fixture")
        self.args = ("--project", "fixture")
        self.file = self.home / "offline" / "submission.json"

    def test_independent_review_and_stale_file(self):
        master = self.target / "design.toml"
        before = master.read_bytes()
        prepared = run("prepare", *self.args, "--output", self.file.parent)
        self.assertFalse(prepared["submitted"])
        private = (self.file.parent / "REVIEW.txt").read_text(encoding="utf8")
        for word in ("fixture", "generic-pla", "design.toml", str(self.home)):
            self.assertNotIn(word, private)
        entry = json.loads(self.file.read_text(encoding="utf8"))
        self.assertFalse(self.db.exists())
        self.assertEqual(run("show", *self.args)["state"], "missing")
        baseline = run("review", *self.args)
        self.assertEqual(baseline["state"], "current")
        entry.update(
            model="reader-1",
            response={"observations": baseline["reports"][0]["observations"]},
        )
        row = entry["response"]["observations"][0]
        row.update(observed_mm=900, finding="conflict", evidence="Untrusted <tag>.")
        self.file.write_text(json.dumps(entry), encoding="utf8")
        result = run("import", *self.args, self.file)
        self.assertEqual(result["disagreements"], ["envelope_mm_0"])
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(master.read_bytes(), before)
        original = self.db.read_bytes()
        with patch.object(routing, "providers", return_value=[]):
            ui = intelligence.dashboard("fixture")
        self.assertNotIn("reader-1", json.dumps(ui))
        rpc = server.Server("fixture", ai_review=True).call("ai_review_summary", {})
        self.assertEqual(
            json.loads(rpc["content"][0]["text"]),
            dict(state="current", attempts=2, disagreements=1, conflicts=1, unknowns=0),
        )
        self.assertEqual(self.db.read_bytes(), original)
        core.workflow("part").build(self.target, "generic-pla")
        self.assertEqual(run("show", *self.args), projects.empty("stale"))
        with self.assertRaises(ValueError):
            run("import", *self.args, self.file)
        self.assertEqual(self.db.read_bytes(), original)
        self.cloud.assert_not_called()
        self.local.assert_not_called()

    def test_changed_dimension_is_visible(self):
        source = self.target / "design.toml"
        import re

        updated, n = re.subn(
            rb"(?m)^width_mm\s*=\s*[0-9.]+", b"width_mm = 87", source.read_bytes()
        )
        self.assertEqual(n, 1)
        source.write_bytes(updated)
        core.workflow("part").build(self.target, "generic-pla")
        data = run("review", *self.args)
        row = data["reports"][0]["observations"][0]
        self.assertEqual((row["observed_mm"], row["finding"]), (87, "conflict"))
        self.assertNotEqual(*data["revisions"])

    def test_demo_and_switched_workspace_never_reuse(self):
        run("review", *self.args)
        with patch.object(projects, "capture", side_effect=AssertionError):
            self.assertEqual(
                intelligence.dashboard("fixture", demo=True),
                {"providers": [], "review": projects.empty()},
            )
        second = self.home / "another"
        shutil.copytree(self.target, second / "projects" / "fixture")
        with patch.object(core, "data_root", return_value=second):
            self.assertEqual(intelligence.summary("fixture")["state"], "missing")

    def test_edited_input_and_ambiguous_json_rejected(self):
        run("review", *self.args)
        bad = self.home / "response.json"
        bad.write_text('{"model":"m","model":"m2"}', encoding="utf8")
        with self.assertRaises(ValueError):
            run("import", *self.args, bad)
        (self.target / "design.toml").write_bytes(b"bad")
        self.assertEqual(run("show", *self.args), projects.empty("unavailable"))
        with self.assertRaises(ValueError):
            run("review", *self.args)

    def test_local_model_response_cannot_follow_changed_design(self):
        def edit(case, model, expected):
            reply = projects.capture("fixture").comparison()
            (self.target / "design.toml").write_bytes(b"changed")
            return {"response": reply}

        self.local.side_effect = edit
        args = (
            "review",
            *self.args,
            "--provider",
            "ollama",
            "--model",
            "tiny:1",
            "--ram-mib",
            "1024",
        )
        with patch.object(ollama, "manifest", return_value="valid"):
            with self.assertRaises(ValueError):
                run(*args)
            self.local.assert_not_called()
            with self.assertRaises(ValueError):
                run(*args, "--confirm-local")
        self.assertEqual(ledger.usage()["ollama"]["failed"], 1)
        self.cloud.assert_not_called()

    def test_deny_existing_and_checkout_destinations(self):
        for folder in (self.home, core.ROOT / "test-packet"):
            with self.assertRaises(ValueError):
                run("prepare", *self.args, "--output", folder)

    def test_router_preserves_privacy_and_pressure(self):
        ledger.budget("gemini", gemini.MAX_COST_MICRO_USD)
        self.assertTrue(run("plan", *self.args, "--provider", "gemini")["blocked"])
        self.assertEqual(run("plan", *self.args)["selected"], "measurements")
        self.assertEqual(run("plan", "--drawing")["selected"], "gemini")
        with patch.object(ollama, "manifest", return_value="s"):
            opts = ("--model", "tiny:1", "--ram-mib", "1024")
            self.assertEqual(run("plan", *self.args, *opts)["selected"], "ollama")
            self.live["recommend"].update(status="wait", max_jobs=0)
            self.assertTrue(
                run("plan", *self.args, *opts, "--provider", "ollama")["blocked"]
            )
            self.live["capabilities"]["store"] = "stale"
            self.assertEqual(run("plan", *self.args, *opts)["selected"], "measurements")
        self.cloud.assert_not_called()
        self.local.assert_not_called()


class Ledger(Isolated):
    def setUp(self):
        super().setUp()
        self.fingerprint = protocol.digest(drawings.case())
        self.args = ("trial", "--provider", "gemini", "--output", self.home / "results")
        self.send = ("--send-synthetic", self.fingerprint)
        self.price = gemini.MAX_COST_MICRO_USD

    def test_zero_default_and_explicit_digest(self):
        self.assertEqual(ledger.usage()["gemini"]["limit_micro_usd"], 0)
        for flags in ((), ("--send-synthetic", "old"), self.send):
            with self.assertRaises(ValueError):
                run(*self.args, *flags)
        self.assertFalse(self.db.exists())
        run("budget", "gemini", "--limit-micro-usd", self.price)
        with (
            patch.object(workflow, "os", SimpleNamespace(environ={})),
            patch.object(workflow.keys.vault, "get", return_value=None),
            self.assertRaises(ValueError),
        ):
            run(*self.args, *self.send)
        self.assertEqual(ledger.usage()["gemini"]["attempts"], 0)
        self.cloud.assert_not_called()

    def test_interrupted_reservation_and_concurrent_cap(self):
        ledger.budget("gemini", self.price)

        def spend(_):
            try:
                return ledger.reserve(
                    "gemini", "m", "drawing", self.fingerprint, self.price
                )
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=5) as pool:
            winners = list(filter(bool, pool.map(spend, range(5))))
        self.assertEqual(len(winners), 1)
        self.assertEqual(ledger.usage()["gemini"]["pending"], 1)
        ledger.finish(winners[0], 1.0)
        with self.assertRaises(ValueError):
            ledger.finish(winners[0], 2.0)
        self.assertIsNone(spend(None))
        self.assertEqual(ledger.usage()["gemini"]["remaining_micro_usd"], 0)
        with self.assertRaises(ValueError):
            ledger.reserve("gemini", "m", "project", self.fingerprint, 0)

    def test_failed_trial_no_retry_or_fallback(self):
        ledger.budget("gemini", self.price)
        self.cloud.return_value = {
            "response": {},
            "input_tokens": 1,
            "output_tokens": 2,
        }
        with patch.object(
            workflow, "os", SimpleNamespace(environ={"GEMINI_API_KEY": "placeholder"})
        ):
            for _ in range(2):
                with self.assertRaises(ValueError):
                    run(*self.args, *self.send)
        self.cloud.assert_called_once()
        self.local.assert_not_called()
        self.assertEqual(ledger.usage()["gemini"]["failed"], 1)

    def test_simulated_receipt_and_replay(self):
        ledger.budget("gemini", self.price)
        self.cloud.return_value = {
            "response": drawings.control(),
            "input_tokens": 100,
            "output_tokens": 50,
        }
        with patch.object(
            workflow, "os", SimpleNamespace(environ={"GEMINI_API_KEY": "placeholder"})
        ):
            receipt = run(*self.args, *self.send)
        self.cloud.assert_called_once_with(
            drawings.case(), dry_run=False, api_key="placeholder"
        )
        self.assertTrue(receipt["passed"])
        self.assertEqual(receipt["estimated_micro_usd"], 155)
        self.assertEqual(ledger.usage()["gemini"]["reserved_micro_usd"], self.price)
        report = json.loads(
            (self.home / "results" / "result.json").read_text(encoding="utf8")
        )
        self.assertEqual(drawings.replay(report), report)
        self.assertIsNone(report["entry"]["cost_usd"])

    def test_plan_does_not_implicitly_dispatch(self):
        self.assertEqual(run("plan", "--drawing")["selected"], "manual")
        self.assertFalse(self.db.exists())
        self.cloud.assert_not_called()

    def test_local_drawing_offline_protocol(self):
        self.local.return_value = {"response": deepcopy(drawings.control())}
        with patch.object(ollama, "manifest", return_value="s"):
            receipt = run(
                "trial",
                "--provider",
                "ollama",
                "--model",
                "tiny:test",
                "--confirm-local",
                "--ram-mib",
                1024,
                "--output",
                self.home / "results",
            )
        self.assertEqual(receipt["reserved_micro_usd"], 0)
        self.cloud.assert_not_called()
        self.local.assert_called_once()
