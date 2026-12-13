"""Only disposable keys, fake provider replies and a temporary workspace."""

import argparse
import json
import threading
from contextlib import redirect_stdout
from http.client import HTTPConnection
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop import core, intelligence, machine
from workshop.app import Server, Session
from workshop.intelligence import keys, vault

SECRET = "synthetic-private-value"


class KeyTests(TestCase):
    def setUp(self):
        self.saved = {}
        self.get = self.enterContext(
            patch.object(vault, "get", side_effect=self.saved.get)
        )
        self.enterContext(
            patch.object(vault, "put", side_effect=self.saved.__setitem__)
        )
        self.enterContext(patch.object(vault, "remove", side_effect=self.saved.pop))
        self.https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value.__enter__.return_value
        self.reply.status = 200
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(core, "data_root", return_value=self.home))
        self.session = Session(self.home, machine.defaults())

    def ask(self, action, **options):
        result = self.session.dispatch({"op": "api-keys", "action": action, **options})
        self.assertNotIn(SECRET, json.dumps(result))
        return result

    def test_manage_offline_without_readback_or_project(self):
        self.assertEqual(
            [p["provider"] for p in self.ask("list")["providers"]],
            list(vault.PROVIDERS),
        )
        for provider in vault.PROVIDERS:
            self.assertTrue(self.ask("set", provider=provider, key=SECRET)["saved"])
            self.ask("set", provider=provider, key=SECRET + "2")
            self.assertEqual(self.saved[provider], SECRET + "2")
            saved = [p["provider"] for p in self.ask("list")["providers"] if p["saved"]]
            self.assertEqual(saved, [provider])
            self.assertFalse(self.ask("remove", provider=provider)["saved"])
            with self.assertRaises(ValueError):
                self.ask("test", provider=provider)
        self.assertEqual(self.saved, {})
        self.assertEqual(list(self.home.iterdir()), [])
        self.https.assert_not_called()

    def test_demo_workspace_switch_and_unexpected_arguments_fail_closed(self):
        self.session.demo = True
        for action in ("list", "test", "set", "remove"):
            with self.assertRaisesRegex(ValueError, "personal"):
                self.ask(action)
        self.session.demo = False
        with (
            patch.object(core, "data_root", return_value=Path("other")),
            self.assertRaises(ValueError),
        ):
            self.ask("list")
        for action, options in (
            ("list", {"key": SECRET}),
            ("set", {"provider": "openai"}),
            ("get", {"provider": "gemini"}),
            ("test", {"provider": "gemini", "url": "other"}),
            ("remove", {"provider": "unsupported"}),
            ("test", {"provider": ["gemini"]}),
            ("test", {"provider": "anthropic", "key": SECRET}),
        ):
            with self.assertRaises(ValueError) as error:
                self.ask(action, **options)
            self.assertNotIn(SECRET, str(error.exception))
        self.get.assert_not_called()
        self.https.assert_not_called()

    def test_reject_bad_keys_and_likely_paste_errors(self):
        for value in (
            True,
            None,
            [],
            "",
            " ",
            SECRET + "\n",
            "x" * 1025,
            "a b",
            "sk-ant-example",
            "sk-or-example",
            "AIza-example",
        ):
            with self.assertRaises(ValueError) as error:
                self.ask("set", provider="openai", key=value)
            self.assertNotIn(SECRET, str(error.exception))
        self.saved["gemini"] = "sk-proj-example"
        with self.assertRaises(ValueError):
            self.ask("test", provider="gemini")
        self.https.assert_not_called()

    def test_fixed_destinations_no_generation_or_account_readback(self):
        bearer = {"Authorization": "Bearer " + SECRET}
        for p, host, path, headers, data in (
            (
                "openai",
                "api.openai.com",
                "/v1/models",
                bearer,
                {"object": "list", "data": [{"id": SECRET}]},
            ),
            (
                "gemini",
                "generativelanguage.googleapis.com",
                "/v1beta/models?pageSize=1",
                {"x-goog-api-key": SECRET},
                {"models": [{"name": SECRET}]},
            ),
            (
                "openrouter",
                "openrouter.ai",
                "/api/v1/key",
                bearer,
                {"data": {"label": SECRET}},
            ),
            (
                "anthropic",
                "api.anthropic.com",
                "/v1/models?limit=1",
                {**bearer, "anthropic-version": "2026-10-21"},
                {"data": [{"id": SECRET}]},
            ),
        ):
            self.https.reset_mock()
            self.saved[p] = SECRET
            self.reply.read.return_value = json.dumps(data).encode()
            result = self.ask("test", provider=p)
            self.assertTrue(result["passed"])
            self.https.assert_called_once_with(host, timeout=8)
            self.conn.request.assert_called_once_with(
                "GET", path, headers={"Accept": "application/json", **headers}
            )
            self.conn.close.assert_called_once()
            self.reply.read.assert_called_once_with(keys.LIMIT + 1)

    def test_no_redirects_retries_or_provider_error_messages(self):
        self.saved["gemini"] = SECRET
        for code, state in (
            (302, "unverified"),
            (400, "rejected"),
            (401, "rejected"),
            (402, "balance"),
            (403, "denied"),
            (429, "limited"),
            (503, "service"),
        ):
            self.https.reset_mock()
            self.reply.status = code
            self.assertEqual(self.ask("test", provider="gemini")["state"], state)
            self.https.assert_called_once()
            self.conn.request.assert_called_once()
            self.reply.read.assert_not_called()
        self.conn.request.side_effect = TimeoutError(SECRET)
        self.assertEqual(self.ask("test", provider="gemini")["state"], "network")
        self.assertEqual(self.saved["gemini"], SECRET)

    def test_malformed_responses_never_verify_access(self):
        self.saved["openai"] = SECRET
        for bad in (
            b"{}",
            b"[]",
            b"<html>",
            b'{"object":"list","data":[null]}',
            b'{"error":{},"data":[],"object":"list"}',
            b" " * keys.LIMIT + b"{}",
        ):
            self.reply.read.return_value = bad
            self.assertEqual(self.ask("test", provider="openai")["state"], "unverified")

    def test_gemini_override_is_separate_from_saved_test(self):
        self.saved["gemini"] = SECRET
        self.assertEqual(keys.gemini_key({"GEMINI_API_KEY": "override"}), "override")
        self.get.assert_not_called()
        self.assertEqual(keys.gemini_key({}), SECRET)
        self.assertEqual(self.ask("list")["providers"][1]["saved"], True)

    def test_authenticated_post_only_and_no_cached_value(self):
        with Server(self.session) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                for auth, expected in (("wrong", 403), (self.session.secret, 200)):
                    client = HTTPConnection(server.host, timeout=5)
                    client.request(
                        "POST",
                        "/api",
                        json.dumps(
                            {
                                "op": "api-keys",
                                "action": "set",
                                "provider": "openai",
                                "key": SECRET,
                            }
                        ),
                        {
                            "Content-Type": "application/json",
                            "Origin": "http://" + server.host,
                            "Authorization": "Bearer " + auth,
                        },
                    )
                    response = client.getresponse()
                    self.assertEqual(response.status, expected)
                    self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    self.assertNotIn(SECRET.encode(), response.read())
                    client.close()
                    self.assertEqual(bool(self.saved), expected == 200)
            finally:
                server.shutdown()
                thread.join()

    def cli(self, *args):
        parser = argparse.ArgumentParser()
        intelligence.register(parser.add_subparsers(dest="command"))
        with redirect_stdout(StringIO()) as output:
            rc = intelligence.run(parser.parse_args(["ai", "keys", *args]))
        self.assertNotIn(SECRET, output.getvalue())
        return rc, json.loads(output.getvalue())

    def test_cli_prompt_and_failure_status(self):
        with (
            patch("sys.stdin.isatty", return_value=False),
            self.assertRaises(ValueError),
        ):
            self.cli("set", "anthropic")
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("getpass.getpass", return_value=SECRET),
        ):
            self.assertEqual(self.cli("set", "anthropic")[0], 0)
        self.assertIn("providers", self.cli("list")[1])
        self.reply.status = 401
        self.assertEqual(self.cli("test", "anthropic")[0], 1)
        self.assertFalse(self.cli("remove", "anthropic")[1]["saved"])
        self.assertEqual(self.saved, {})
