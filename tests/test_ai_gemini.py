"""Offline transport tests. No installed client, credential or network is used."""

import base64
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from workshop.benchmark import drawings
from workshop.intelligence import gemini, protocol
from workshop.review.records import sha


class GeminiTests(unittest.TestCase):
    def setUp(self):
        self.case = drawings.case()
        self.folder = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="mock cli "))
        )
        self.program = self.folder / gemini.NAME
        self.binary = b"placeholder"
        self.program.write_bytes(self.binary)
        self.env = {
            "CAD_GEMINI_API": str(self.program),
            "GEMINI_API_KEY": "placeholder-key",
            "GEMINI_SERVER_URL": "override",
            "HTTPS_PROXY": "proxy",
            "HOME": "real-home",
            "SystemRoot": "mock-system",
            "PATH": "override",
        }
        self.enterContext(
            patch.object(gemini, "os", SimpleNamespace(name=os.name, environ=self.env))
        )
        self.enterContext(patch.object(gemini.platform, "system", return_value="Linux"))
        self.enterContext(
            patch.object(gemini.platform, "machine", return_value="aarch64")
        )
        self.enterContext(
            patch.dict(
                gemini.PINS,
                {
                    ("Linux", "arm64"): (len(self.binary), sha(self.binary)),
                },
                clear=True,
            )
        )
        self.run_cli = self.enterContext(patch.object(gemini.subprocess, "run"))
        self.response = protocol.template(self.case)
        for row in self.response["observations"]:
            row["evidence"] = "Unreadable in the top view"
        self.reply = {
            "status": "completed",
            "model": gemini.MODEL,
            "steps": [
                {"type": "thought"},
                {
                    "type": "model_output",
                    "content": [
                        {"type": "text", "text": json.dumps(self.response)},
                    ],
                },
            ],
            "usage": {
                "total_input_tokens": 900,
                "total_output_tokens": 750,
                "total_thought_tokens": 111,
                "total_tokens": 1761,
            },
        }

    def test_discovery_is_passive_and_pinned_bytes_are_rechecked(self):
        self.assertEqual(
            gemini.info(), {"detected": True, "pinned": True, "model": gemini.MODEL}
        )
        self.program.write_bytes(self.binary.upper())
        self.assertEqual(
            gemini.info(), {"detected": True, "pinned": False, "model": gemini.MODEL}
        )
        with self.assertRaisesRegex(ValueError, "Verified"):
            gemini.invoke(self.case, dry_run=False)
        self.program.unlink()
        self.assertFalse(gemini.info()["detected"])
        self.run_cli.assert_not_called()

    def test_only_exact_executable_with_known_architecture(self):
        with patch.object(
            gemini.shutil, "which", return_value=str(self.program)
        ) as find:
            self.env["CAD_GEMINI_API"] = "gemini"
            self.assertFalse(gemini.info()["pinned"])
            find.assert_not_called()
            del self.env["CAD_GEMINI_API"]
            self.assertTrue(gemini.info()["pinned"])
            find.assert_called_once_with(gemini.NAME)
            gemini.platform.machine.return_value = "unknown"
            self.assertFalse(gemini.info()["pinned"])
        self.run_cli.assert_not_called()

    def test_synthetic_only_missing_key_and_unambiguous_mode(self):
        for change in (
            {"image_png": b"private"},
            {"brief": "new"},
            {"targets": {}},
            {"file": "x"},
        ):
            with self.assertRaises(ValueError):
                gemini.invoke(self.case | change, dry_run=False)
        for mode in (None, 0, "true"):
            with self.assertRaises(ValueError):
                gemini.invoke(self.case, dry_run=mode)
        del self.env["GEMINI_API_KEY"]
        with self.assertRaises(ValueError):
            gemini.invoke(self.case, dry_run=False)
        self.run_cli.assert_not_called()

    def fake(self, argv, **kwargs):
        dry = "--dry-run" in argv
        staged = Path(argv[0])
        self.assertEqual(staged.parent, Path(kwargs["cwd"]))
        self.assertNotEqual(staged, self.program)
        self.assertEqual(staged.read_bytes(), self.binary)
        self.assertEqual(
            argv[1:],
            [
                "generate",
                "--body",
                "@-",
                "--output-format",
                "json",
                "--no-interactive",
                "--no-retries",
                "--no-keyring",
                "--auto-continue=false",
                "--server-url",
                "https://generativelanguage.googleapis.com",
                "--api-version",
                "v1beta",
                "--timeout",
                "30s",
            ]
            + (["--dry-run"] if dry else []),
        )
        self.assertEqual(kwargs["timeout"], 40)
        self.assertFalse(kwargs.get("shell"))
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        env = kwargs["env"].copy()
        if os.name == "nt":
            self.assertEqual(env.pop("SystemRoot"), "mock-system")
        if not dry:
            self.assertEqual(env.pop("GEMINI_API_KEY"), "placeholder-key")
        self.assertEqual(set(env.values()), {str(staged.parent)})
        body = json.loads(kwargs["input"])
        self.assertEqual(body["model"], gemini.MODEL)
        self.assertEqual(body["service_tier"], "standard")
        self.assertIs(body["store"], False)
        self.assertIs(body["stream"], False)
        self.assertEqual(body["cache_control"], {"mode": "off"})
        self.assertEqual(
            body["generation_config"],
            {
                "max_output_tokens": 2048,
                "thinking_level": "minimal",
                "thinking_summaries": "none",
            },
        )
        self.assertNotIn("tools", body)
        prompt, image = body["input"]
        self.assertEqual(prompt["text"], protocol.request(self.case))
        self.assertEqual(base64.b64decode(image["data"]), self.case["image_png"])
        if dry:
            image["data"] = f"<bytes:{len(self.case['image_png'])}>"
            self.reply = {
                "dry_run": True,
                "request": {
                    "method": "POST",
                    "url": gemini.SERVER + "/v1beta/interactions",
                    "headers": {"unused": "internal"},
                    "body": body,
                },
            }
        kwargs["stdout"].write(json.dumps(self.reply).encode())
        return subprocess.CompletedProcess(argv, 0)

    def test_dry_preview_omits_key_and_returns_only_metadata(self):
        self.run_cli.side_effect = self.fake
        result = gemini.invoke(self.case, dry_run=True)
        self.assertEqual(
            result,
            {
                "dry_run": True,
                "model": gemini.MODEL,
                "request_sha256": protocol.digest(self.case),
                "max_output_tokens": 2048,
                "store": False,
                "cache": "off",
                "tools": False,
            },
        )
        self.assertFalse(Path(self.run_cli.call_args.kwargs["cwd"]).exists())
        self.run_cli.assert_called_once()
        with patch.object(gemini, "_run", return_value=self.reply):
            self.reply["request"]["body"]["tools"] = ["unexpected"]
            with self.assertRaises(ValueError):
                gemini.invoke(self.case, dry_run=True)
            self.reply["request"]["body"].pop("tools")
            self.reply["request"]["url"] = "unexpected"
            with self.assertRaises(ValueError):
                gemini.invoke(self.case, dry_run=True)

    def test_live_contract_and_usage_include_thinking(self):
        self.run_cli.side_effect = self.fake
        result = gemini.invoke(self.case, dry_run=False)
        self.assertEqual(
            result,
            {"response": self.response, "input_tokens": 900, "output_tokens": 861},
        )
        self.run_cli.assert_called_once()
        self.assertNotIn("--dry-run", self.run_cli.call_args.args[0])
        self.assertFalse(Path(self.run_cli.call_args.kwargs["cwd"]).exists())

    def test_saved_key_passed_only_to_live_child(self):
        self.run_cli.side_effect = self.fake
        del self.env["GEMINI_API_KEY"]
        gemini.invoke(self.case, dry_run=False, api_key="placeholder-key")
        self.assertNotIn("GEMINI_API_KEY", self.env)
        self.assertNotIn("placeholder-key", str(self.run_cli.call_args.args))
        self.assertNotIn(b"placeholder-key", self.run_cli.call_args.kwargs["input"])

    def test_estimated_list_price_is_rounded_up_once(self):
        estimate = gemini.expected_cost_micro_usd
        self.assertEqual(estimate(900, 861), 2423)
        self.assertIsNone(estimate(0, None))
        self.assertIsNone(estimate(True, 1))
        self.assertEqual(estimate(gemini.MAX_INPUT, gemini.MAX_OUTPUT), 10036)
        self.assertLess(10036, gemini.MAX_COST_MICRO_USD)

    def test_unverified_answers_fail_closed(self):
        usage, steps = self.reply["usage"], self.reply["steps"]
        for change in (
            {"model": "other"},
            {"status": "incomplete"},
            {"status": "requires_continuation"},
            {"continuation_token": "hidden"},
            {"steps": []},
            {"errors": ["hidden"]},
            {"steps": [{"type": "tool_call"}] + steps},
            {"steps": steps * 2},
            {
                "steps": [
                    {
                        "type": "model_output",
                        "content": [{"type": "text", "text": "{}"}],
                    }
                ]
            },
            {"usage": {}},
            {"usage": usage | {"total_input_tokens": True}},
            {"usage": usage | {"total_tokens": 50}},
            {"usage": usage | {"total_tool_use_tokens": 10}},
            {"usage": usage | {"total_input_tokens": 16385, "total_tokens": 17246}},
            {"usage": usage | {"total_output_tokens": 2048, "total_tokens": 3059}},
        ):
            with patch.object(gemini, "_run", return_value=self.reply | change):
                with self.assertRaisesRegex(ValueError, "^Gemini request failed"):
                    gemini.invoke(self.case, dry_run=False)

    def test_timeout_and_malformed_output_never_echo_details_or_retry(self):
        def oversized(argv, **kwargs):
            kwargs["stdout"].write(b"hidden" * 23000)
            return subprocess.CompletedProcess(argv, 0)

        for failure in (
            oversized,
            subprocess.TimeoutExpired("hidden", 40),
            OSError("hidden"),
        ):
            self.run_cli.reset_mock()
            self.run_cli.side_effect = failure
            with self.assertRaises(ValueError) as exc:
                gemini.invoke(self.case, dry_run=False)
            self.assertNotIn("hidden", str(exc.exception))
            self.run_cli.assert_called_once()
            self.assertFalse(Path(self.run_cli.call_args.kwargs["cwd"]).exists())
