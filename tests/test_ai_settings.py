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

from workshop import core, intelligence, machine, settings
from workshop.app import Session
from workshop.intelligence import ai_settings, edit_providers


class AISettings(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(core, "data_root", return_value=self.home))
        self.path = self.home / ".cad" / "settings.json"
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
        return self.session.dispatch(dict(op="settings", action=action, **kw))

    def save(self, engine, model=None, **extra):
        role = dict(engine=engine, model=model, **extra)
        return self.action("set", patch={settings.ENCLOSURE_ROLE: role})

    def cli(self, *argv):
        parser = argparse.ArgumentParser()
        intelligence.register(parser.add_subparsers())
        args = parser.parse_args(["ai", "settings", *argv])
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(intelligence.run(args), 0)
        return json.loads(output.getvalue())

    def test_workspace_cli_and_studio_share_one_role(self):
        key = settings.ENCLOSURE_ROLE
        self.assertEqual(self.cli("--json")["provider"], "offline")
        schema = self.action("get", category="ai_roles")["schema"]
        entry = next(e for e in schema if e["key"] == key)
        self.assertEqual(entry["providers"], edit_providers.catalog())
        self.assertFalse(self.path.exists())
        other = {"engine": "openai", "model": "gpt-5-mini"}
        self.action("set", patch={"ai_roles.studio_cad": other})
        with patch.object(self.session, "_publish_event") as notify:
            self.save("gemini", "gemini-3.6-flash")
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[0], "settings_changed")
            self.assertEqual(set(notify.call_args.args[1]["changed"]), {key})
        self.cli("--provider", "openai", "--model", "gpt-5-nano")
        self.session = Session(self.home, machine.defaults())
        saved = self.action("get")["settings"][key]
        self.assertEqual(saved["engine"], "openai")
        self.assertEqual(saved["model"], "gpt-5-nano")
        self.assertEqual(saved["models"], {"gemini": "gemini-3.6-flash", "openai": "gpt-5-nano"})
        self.assertFalse(self.path.with_name("ai.json").exists())
        self.assertEqual(json.loads(self.path.read_text())[key], saved)
        offline = self.cli("--provider", "offline")
        self.assertEqual(offline["provider"], "offline")
        choices = {p["id"]: p["model"] for p in offline["providers"]}
        self.assertEqual(choices["gemini"], "gemini-3.6-flash")
        self.assertEqual(choices["openai"], "gpt-5-nano")
        self.assertEqual(self.cli("--reset")["providers"], edit_providers.options())
        after = self.action("get")["settings"]
        self.assertEqual(after[key], entry["default"])
        self.assertEqual(after["ai_roles.studio_cad"], other)

    def test_invalid_settings_never_overwrite_valid_data(self):
        self.save("ollama", "example:small")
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
            with self.subTest(provider=provider), self.assertRaises(ValueError):
                self.save(provider, model)
        for fields in [
            {"secret": "wrong"},
            {"models": {"openai": "auto"}},
            {"models": {"ollama": "sk-test-synthetic:tag"}},
            {"models": []},
        ]:
            with self.assertRaises(ValueError):
                self.save("offline", **fields)
        for args in [("--model", "unbound"), ("--provider", "codex")]:
            with self.assertRaises(ValueError):
                self.cli(*args)
        self.assertEqual(self.path.read_bytes(), original)

    def test_corrupt_and_linked_settings_are_preserved(self):
        self.path.parent.mkdir()
        raw = '{"ai_roles.enclosure_edit":{"engine":"fake-private-value"}}'
        self.path.write_text(raw)
        result = self.cli("--json")
        self.assertTrue(result["warning"])
        self.assertEqual(result["provider"], "offline")
        self.assertNotIn("fake-private-value", str(result))
        with self.assertRaises(ValueError):
            self.save("codex", "gpt-6.2-sol")
        with self.assertRaises(ValueError):
            self.cli("--reset")
        self.assertEqual(self.path.read_text(), raw)
        self.path.write_text("{}")
        os.link(self.path, self.home / "duplicate")
        self.assertTrue(self.cli()["warning"])
        with self.assertRaises(ValueError):
            self.save("ollama", "example:small")

    def test_demo_and_other_workspaces_are_isolated(self):
        self.save("openai", "gpt-5-mini")
        with TemporaryDirectory() as other:
            self.assertEqual(ai_settings.inspect(Path(other))["provider"], "offline")
        with patch.object(settings, "load", side_effect=AssertionError), \
                patch.object(edit_providers, "options", side_effect=AssertionError):
            self.assertEqual(ai_settings.inspect(demo=True), dict(
                provider="offline", providers=[], warning="",
            ))

    def test_demo_patches_use_only_transient_settings(self):
        self.session = Session(self.home, machine.defaults(), demo=True)
        self.save("gemini", "gemini-3.6-flash")
        self.save("offline")
        role = self.action("get")["settings"][settings.ENCLOSURE_ROLE]
        self.assertEqual(role["models"], {"gemini": "gemini-3.6-flash"})
        self.assertFalse(self.path.exists())
        self.assertEqual(ai_settings.inspect(self.home, demo=True)["providers"], [])
