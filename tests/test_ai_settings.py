"""Preference updates are local, even with a cloud provider selected."""

import argparse
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from workshop import core, intelligence, machine
from workshop.app import Session
from workshop.intelligence import ai_settings, edit_providers


class AISettings(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(core, "data_root", return_value=self.home))
        self.enterContext(
            patch.object(machine, "SETTINGS", self.home / ".cad" / "machine.json")
        )
        self.path = machine.SETTINGS.with_name("ai.json")
        for obj, method in (
            (edit_providers.vault, "get"),
            (edit_providers.vault, "remove"),
            (edit_providers, "generate"),
            (edit_providers.http.client, "HTTPSConnection"),
            (edit_providers.ollama, "_call"),
            (edit_providers.subprocess, "run"),
        ):
            self.enterContext(
                patch.object(obj, method, side_effect=AssertionError(method))
            )
        self.session = Session(self.home, machine.defaults())

    def action(self, action, **kw):
        return self.session.dispatch(dict(op="ai-settings", action=action, **kw))

    def cli(self, *argv):
        parser = argparse.ArgumentParser()
        intelligence.register(parser.add_subparsers())
        args = parser.parse_args(["ai", "settings", *argv])
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(intelligence.run(args), 0)
        return json.loads(output.getvalue())

    def test_local_preferences_survive_restart_and_retain_each_choice(self):
        self.assertEqual(self.action("get")["provider"], "offline")
        self.assertFalse(self.path.exists())
        self.action("save", provider="gemini", model="gemini-3.6-flash")
        self.cli("--provider", "openai", "--model", "gpt-5-nano")
        self.session = Session(self.home, machine.defaults())
        saved = self.action("get")
        self.assertEqual(saved["provider"], "openai")
        preferences = {p["id"]: p["model"] for p in saved["providers"]}
        self.assertEqual(preferences["gemini"], "gemini-3.6-flash")
        self.assertEqual(preferences["openai"], "gpt-5-nano")
        self.assertEqual(saved, self.cli("--json"))
        self.assertEqual(set(json.loads(self.path.read_text())), {"provider", "models"})
        self.assertFalse(machine.SETTINGS.exists())
        offline = self.cli("--provider", "offline")
        self.assertEqual(offline["provider"], "offline")
        self.assertEqual(offline["providers"], saved["providers"])
        self.assertEqual(self.action("reset")["providers"], edit_providers.options())

    def test_invalid_settings_never_overwrite_valid_data(self):
        self.action("save", provider="ollama", model="example:small")
        original = self.path.read_bytes()
        for provider, model in [
            ("openai", "gemini-3.6-flash"),
            ("offline", "gpt-5-mini"),
            ("codex", "--help"),
            ("ollama", "untrusted:cloud"),
            ("ollama", "../../bad:tag"),
            ("openrouter", "auto"),
            ("gemini", None),
            ("other", "gpt-5-mini"),
            ([], []),
        ]:
            with self.assertRaises(ValueError):
                self.action("save", provider=provider, model=model)
        for fields in [
            {"key": "wrong"},
            {"provider": "offline"},
            {"model": "gpt-5-mini"},
        ]:
            with self.assertRaises(ValueError):
                self.action("save", **fields)
        with self.assertRaises(ValueError):
            self.cli("--model", "unbound")
        self.assertEqual(self.path.read_bytes(), original)

    def test_corrupt_and_linked_settings(self):
        self.path.parent.mkdir()
        self.path.write_text('{"provider":"fake-private-value","models":{}}')
        result = self.action("get")
        self.assertTrue(result["warning"])
        self.assertEqual(result["provider"], "offline")
        self.assertNotIn("fake-private-value", str(result))
        with self.assertRaises(ValueError):
            self.action("save", provider="codex", model="gpt-6.2-sol")
        self.assertFalse(self.cli("--reset")["warning"])
        link = self.home / "duplicate"
        os.link(self.path, link)
        self.assertTrue(self.action("get")["warning"])
        with self.assertRaises(ValueError):
            self.action("reset")

    def test_demo_never_accesses_preferences(self):
        self.session.demo = True
        for action in ("get", "save", "reset"):
            with self.assertRaisesRegex(ValueError, "personal"):
                self.action(action)
        with patch.object(ai_settings, "_read", side_effect=AssertionError):
            self.assertEqual(ai_settings.inspect(demo=True)["providers"], [])
