"""Synthetic controls and fake transports. Never contact an account in a test."""

import argparse
import json
import subprocess
import sys
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from integrations import vision_local
from workshop import core, machine
from workshop.benchmark import drawings, qualification as q, suite
from workshop.intelligence import codex_trial, gemini, ledger, live, protocol
from workshop.review.records import sha


def control(v, client="codex-cli", **overrides):
    data = {"raw": json.dumps(drawings.control(v)), "seconds": 1} | overrides
    return q.attempt(v, client, "test-model", protocol.digest(drawings.case(v)), **data)


def complete():
    return [
        control(v, client)
        for client in ("codex-cli", "gemini-web", "llama.cpp")
        for v in drawings.VARIANTS
    ]


class Scores(TestCase):
    def test_preview_and_live_variant_are_bound(self):
        from workshop import intelligence

        parser = argparse.ArgumentParser()
        intelligence.register(parser.add_subparsers(dest="command"))
        args = parser.parse_args(["ai", "dry-run", "--variant", "plate-c"])
        with (
            patch.object(gemini, "invoke", return_value={}) as call,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(intelligence.run(args), 0)
            call.assert_called_once_with(
                drawings.case("plate-c"), dry_run=True, variant="plate-c"
            )
        with self.assertRaises(ValueError):
            gemini.invoke(drawings.case("plate-a"), dry_run=True, variant="plate-c")

    def test_perfect_scores_still_need_review(self):
        rows = complete()
        rows[0]["seconds"] = 11
        rows[2]["seconds"] = 3
        rows[4]["peak_rss_mib"] = 150
        report = q.evaluate(rows)
        self.assertEqual(q.replay(report), report)
        self.assertEqual(report, q.evaluate(rows[::-1]))
        summary = report["summary"]
        self.assertEqual(summary["status"], "needs_review")
        c, g, local = summary["providers"]
        self.assertEqual(c["median_seconds"], 3)
        self.assertEqual(g["rss_samples"], 1)
        self.assertIsNone(local["cost_usd"])
        self.assertEqual(local["correct"], 21)
        self.assertEqual(g["paired_fields"], 21)

    def test_unanswered_is_not_agreement(self):
        rows = complete()
        rows.pop()
        rows[1].update(status="timeout", raw="")
        rows[2]["raw"] = "{}"
        rows[3]["seconds"] = 301
        summary = q.evaluate(rows)["summary"]
        self.assertEqual(summary["status"], "incomplete")
        c, g, local = summary["providers"]
        self.assertEqual((c["failed"], c["invalid"], local["missing"]), (1, 1, 1))
        self.assertFalse(g["comparable"])
        self.assertEqual(g["paired_fields"], 0)
        self.assertIsNone(g["median_seconds"])
        self.assertEqual(c["correct"], 7)

    def test_lost_dimensions_and_false_alarms(self):
        rows = complete()
        response = json.loads(rows[3]["raw"])
        for row in response["observations"]:
            if row["field"] == "pitch_x":
                row.update(observed_mm=76, finding="match")
            if row["field"] == "plate_width":
                row.update(observed_mm=121, finding="conflict")
        rows[3]["raw"] = json.dumps(response)
        report = q.evaluate(rows)
        self.assertEqual(report["summary"]["status"], "blocked")
        g = report["summary"]["providers"][1]
        self.assertEqual((g["missed"], g["false_positives"]), (1, 1))
        self.assertEqual(g["regressions"], ["plate-a/pitch_x", "plate-a/plate_width"])

    def test_review_cannot_change_numbers_or_follow_changed_input(self):
        rows = complete()
        flag = dict(
            provider="local",
            variant="plate-b",
            field="pitch_x",
            sha256=suite.digest(rows[7]),
            reason="Wrong witness line.",
        )
        report = q.evaluate(rows, [flag])
        self.assertEqual(q.replay(report), report)
        self.assertEqual(report["summary"]["providers"][2]["correct"], 21)
        self.assertEqual(report["summary"]["status"], "blocked")
        for flags in (
            [flag, flag],
            [flag | {"field": "other"}],
            [flag | {"reason": ""}],
        ):
            with self.assertRaises(ValueError):
                q.evaluate(rows, flags)
        rows[7]["seconds"] = 0.0123
        with self.assertRaises(ValueError):
            q.evaluate(rows, [flag])

    def test_duplicate_or_mixed_participants(self):
        rows = complete()
        with self.assertRaises(ValueError):
            q.evaluate(rows[:3] + [rows[0]])
        for change in (
            dict(model="other"),
            dict(transport="gemini-api"),
            dict(seconds=True),
            dict(case_sha256="a" * 64),
            dict(cost_usd=-0.1),
            dict(raw="a" * 16385),
            dict(output_tokens=2.3),
            dict(provider="foreign"),
            dict(status="timeout"),
        ):
            bad = deepcopy(rows)
            bad[3].update(change)
            with self.subTest(change=list(change)), self.assertRaises(ValueError):
                q.evaluate(bad)

    def test_narrow_fence_handling_and_resealed_report(self):
        row = control("plate-a")
        row["raw"] = "\x60\x60\x60json\n" + row["raw"] + "\n\x60\x60\x60"
        self.assertEqual(q.evaluate([row])["trials"][0]["score"]["correct"], 7)
        for raw in (row["raw"] + " approved!", '{"observations":[],"observations":[]}'):
            self.assertEqual(
                q.evaluate([row | {"raw": raw}])["trials"][0]["score"]["state"],
                "invalid",
            )
        report = q.evaluate([row])
        report["summary"]["status"] = "needs_review"
        del report["sha256"]
        with self.assertRaises(ValueError):
            q.replay(report | {"sha256": suite.digest(report)})


class Isolated(TestCase):
    def setUp(self):
        self.tmp = Path(
            self.enterContext(TemporaryDirectory(prefix="qualified fixture "))
        )
        self.folder = self.tmp / "campaign"
        self.key = protocol.digest(drawings.case("plate-b"))
        self.enterContext(
            patch.object(machine, "SETTINGS", self.tmp / ".cad" / "machine.json")
        )

    def cli(self, *args):
        parser = argparse.ArgumentParser()
        q.register(parser.add_subparsers(dest="action"))
        stream = StringIO()
        with redirect_stdout(stream):
            code = q.run(parser.parse_args(["qualify", *map(str, args)]))
        return code, json.loads(stream.getvalue())

    def test_input_pins_and_exclusive_destinations(self):
        path = self.tmp / "pack"
        code, data = self.cli("pack", "--output", path)
        self.assertEqual(code, 0)
        for variant, pins in data["cases"].items():
            folder = path / variant
            self.assertEqual(
                {p.name for p in folder.iterdir()}, {"drawing.png", "prompt.txt"}
            )
            actual = (
                sha((folder / "drawing.png").read_bytes()),
                sha((folder / "prompt.txt").read_bytes()),
            )
            self.assertEqual(actual, (pins["png_sha256"], pins["prompt_sha256"]))
            self.assertEqual(actual, vision_local.PACK[variant])
        with self.assertRaises(ValueError):
            q.pack(path)
        with self.assertRaises(ValueError):
            q.record(core.ROOT / "out" / "case", control("plate-a"))

    def test_record_run_verify_and_misfiled_trial(self):
        reply = self.tmp / "answer"
        reply.write_text(json.dumps(drawings.control("plate-b")))
        args = (
            "record",
            self.folder,
            "plate-b",
            "--model",
            "test",
            "--case-sha256",
            self.key,
            "--transport",
            "gemini-web",
            "--response",
            reply,
        )
        self.assertEqual(self.cli(*args)[0], 0)
        with self.assertRaises(FileExistsError):
            self.cli(*args)
        output = self.tmp / "report"
        self.assertEqual(self.cli("run", self.folder, "--output", output)[0], 1)
        self.assertEqual(self.cli("verify", output / "report.json")[0], 0)
        row = next(self.folder.iterdir())
        row.rename(self.folder / "local-plate-b.json")
        with self.assertRaises(ValueError):
            q.load(self.folder)

    def test_live_gemini_budget_case_pin_and_duplicate(self):
        with (
            patch.object(gemini, "invoke") as call,
            patch.object(gemini, "info", return_value={"pinned": True}),
            patch.object(
                live, "os", SimpleNamespace(environ={"GEMINI_API_KEY": "fixture"})
            ),
        ):
            call.return_value = {
                "response": drawings.control("plate-b"),
                "input_tokens": 3,
                "output_tokens": 5,
            }
            with self.assertRaises(ValueError):
                live.trial(self.folder, "plate-b", "gemini", self.key)
            ledger.budget("gemini", 2 * gemini.MAX_COST_MICRO_USD)
            with self.assertRaises(ValueError):
                live.trial(self.folder, "plate-c", "gemini", self.key)
            call.assert_not_called()
            row = live.trial(self.folder, "plate-b", "gemini", self.key)
            self.assertEqual(row["status"], "returned")
            with self.assertRaises(FileExistsError):
                live.trial(self.folder, "plate-b", "gemini", self.key)
            call.assert_called_once_with(
                drawings.case("plate-b"),
                dry_run=False,
                variant="plate-b",
                api_key="fixture",
            )
            self.assertEqual(
                ledger.usage()["gemini"]["reserved_micro_usd"],
                gemini.MAX_COST_MICRO_USD,
            )

    def test_gemini_failure_retains_allowance_charge(self):
        ledger.budget("gemini", gemini.MAX_COST_MICRO_USD)
        with (
            patch.object(
                gemini, "invoke", side_effect=ValueError("private diagnostic")
            ),
            patch.object(gemini, "info", return_value={"pinned": True}),
            patch.object(
                live, "os", SimpleNamespace(environ={"GEMINI_API_KEY": "fixture"})
            ),
        ):
            with self.assertRaisesRegex(ValueError, "Preserve"):
                live.trial(self.folder, "plate-b", "gemini", self.key)
        data = q.load(self.folder)
        self.assertEqual(data["trials"][0]["score"]["state"], "failed")
        self.assertNotIn("private diagnostic", str(data))
        self.assertEqual(ledger.usage()["gemini"]["remaining_micro_usd"], 0)

    def test_codex_single_turn_and_rejection(self):
        events = [
            {
                "type": "item.completed",
                "item": {
                    "type": "error",
                    "message": "Under-development features enabled: skip_host_skill_discovery. Warning.",
                },
            },
            {"type": "turn.started"},
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": "sample"},
            },
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 6, "output_tokens": 1},
            },
        ]

        def encode(rows):
            return b"\n".join(map(suite.canonical, rows))

        self.assertEqual(codex_trial._events(encode(events))["raw"], "sample")
        for insert in (
            events[0],
            events[1],
            events[2],
            {"type": "item.started", "item": {"type": "command_execution"}},
        ):
            with self.assertRaises(ValueError):
                codex_trial._events(encode(events[:2] + [insert] + events[2:]))
        with patch.object(
            codex_trial, "invoke", side_effect=subprocess.TimeoutExpired("private", 300)
        ):
            with self.assertRaises(ValueError):
                live.trial(self.folder, "plate-b", "codex", self.key)
        self.assertEqual(q.load(self.folder)["trials"][0]["score"]["state"], "timeout")

    def test_codex_client_is_ephemeral_and_sees_only_synthetic_input(self):
        case = drawings.case("plate-b")

        def fake(args, **opts):
            if args[1] == "--version":
                data = ("codex-cli " + codex_trial.CLIENT).encode()
            elif args[1] == "login":
                data = b"Logged in using ChatGPT"
            else:
                self.assertEqual(
                    set(p.name for p in opts["cwd"].iterdir()), {"drawing.png"}
                )
                self.assertEqual(
                    (opts["cwd"] / "drawing.png").read_bytes(), case["image_png"]
                )
                self.assertEqual(opts["input"], protocol.request(case).encode())
                self.assertIn("read-only", args)
                self.assertIn("--ephemeral", args)
                self.assertIn("--ignore-user-config", args)
                data = b"\n".join(
                    map(
                        suite.canonical,
                        [
                            {"type": "turn.started"},
                            {
                                "type": "item.completed",
                                "item": {
                                    "type": "agent_message",
                                    "text": json.dumps(drawings.control("plate-b")),
                                },
                            },
                            {"type": "turn.completed"},
                        ],
                    )
                )
            return subprocess.CompletedProcess(args, 0, data, b"")

        with (
            patch.object(codex_trial.shutil, "which", return_value=sys.executable),
            patch.object(codex_trial.subprocess, "run", side_effect=fake) as client,
        ):
            with self.assertRaises(ValueError):
                codex_trial.invoke("plate-a", self.key)
            client.assert_not_called()
            row = live.trial(self.folder, "plate-b", "codex", self.key)
        self.assertEqual(row["status"], "returned")
        self.assertEqual(q.load(self.folder)["trials"][0]["score"]["correct"], 7)
