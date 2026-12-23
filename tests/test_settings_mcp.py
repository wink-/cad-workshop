"""Tests for workspace settings schema, storage, CLI, and Studio MCP tools."""

import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from setup import privacy
from tests import fixtures
from workshop import __main__ as cli_main
from workshop import core, settings
from workshop.review import server


def _unpack(reply: dict) -> dict:
    if reply["isError"]:
        raise AssertionError(reply)
    return json.loads(reply["content"][0]["text"])


class SettingsCoreTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="settings core ")
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()

    def test_defaults_and_schema_info(self):
        all_schema = settings.schema_info()
        self.assertEqual(len(all_schema), 19)
        keys = [item["key"] for item in all_schema]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), set(settings.SETTINGS_SCHEMA))

        for item in all_schema:
            self.assertIn("key", item)
            self.assertIn("category", item)
            self.assertIn("type", item)
            self.assertIn("default", item)
            self.assertIn("description", item)

        units_schema = settings.schema_info("units")
        self.assertEqual(
            [item["key"] for item in units_schema],
            ["units.display_units", "units.imperial_precision"],
        )
        with self.assertRaises(ValueError):
            settings.schema_info("nonexistent")

        self.assertEqual(settings.settings_mtime_ns(self.ws), 0)
        desc = settings.describe(self.ws)
        self.assertEqual(desc["version"], 0)
        self.assertEqual(desc["settings"]["units.display_units"], "in")
        self.assertEqual(desc["settings"]["units.imperial_precision"], 16)
        self.assertEqual(desc["settings"]["designer.default_finish"], "natural-birch")
        self.assertFalse(desc["settings"]["designer.auto_connect"])
        self.assertEqual(desc["settings"]["printing.default_printer_profile"], "generic-pla")
        self.assertFalse((self.ws / ".cad" / "settings.json").exists())

    def test_validation_rejects_bad_types_booleans_secrets_and_unknown_keys(self):
        bad_patches = [
            # Booleans rejected as numbers/integers
            {"units.imperial_precision": True},
            {"units.imperial_precision": False},
            {"units.imperial_precision": 16.0},
            {"units.imperial_precision": 10},
            {"wood.default_kerf_mm": True},
            {"wood.default_trim_mm": False},
            # Numbers rejected as booleans
            {"designer.show_props": 1},
            {"designer.auto_connect": "true"},
            {"viewer.show_edges": 0},
            {"viewer.show_keepouts": "true"},
            {"viewer.show_hardware": None},
            # Numeric bounds and non-finite
            {"wood.default_kerf_mm": 0.4},
            {"wood.default_kerf_mm": 6.1},
            {"wood.default_kerf_mm": float("nan")},
            {"wood.default_trim_mm": -0.1},
            {"wood.default_trim_mm": 50.1},
            {"wood.default_trim_mm": float("inf")},
            # Enums
            {"units.display_units": "cm"},
            {"designer.default_start_mode": "2d"},
            {"designer.default_finish": "not-a-finish"},
            {"wood.default_stock_preset": "mdf-99"},
            {"viewer.default_camera": "bottom"},
            # Printer slug safety and unknown profile
            {"printing.default_printer_profile": "../evil"},
            {"printing.default_printer_profile": "CON"},
            {"printing.default_printer_profile": "UpperCase"},
            {"printing.default_printer_profile": "nonexistent-printer"},
            # AI role constraints
            {"ai_roles.design_chat": "offline"},
            {"ai_roles.design_chat": {"engine": "offline", "extra": 1}},
            {"ai_roles.design_vision": {"engine": "openrouter", "model": None}},
            {"ai_roles.design_vision": {"engine": "grounded3d", "model": None}},
            {"ai_roles.design_image": {"engine": "ollama", "model": "qwen3:4b"}},
            {"ai_roles.design_chat": {"engine": "openai", "model": "bad model!"}},
            # Unknown and secret keys / values
            {"unknown.setting": 1},
            {"units": {"bogus": "in"}},
            {"units": "in"},
            {"api_key": "sk-test-1234567890abcdef"},
            {"ai_roles.design_chat": {"engine": "openai", "model": "sk-test-1234567890abcdef"}},
            {"ai_roles.design_vision": {"engine": "gemini", "model": "AIzaSyTestKey1234567890123"}},
        ]
        for patch_data in bad_patches:
            with self.subTest(patch=patch_data):
                with self.assertRaises(ValueError):
                    settings.update(patch_data, root=self.ws)
        self.assertFalse((self.ws / ".cad" / "settings.json").exists())

    def test_local_printer_profile_validation(self):
        local_dir = self.ws / "profiles" / "local"
        local_dir.mkdir(parents=True)
        (local_dir / "prusa-mk4.toml").write_text('printer = "MK4"\n', encoding="utf-8")

        res = settings.update(
            {"printing.default_printer_profile": "prusa-mk4"}, root=self.ws
        )
        self.assertEqual(res["settings"]["printing.default_printer_profile"], "prusa-mk4")
        schema = {item["key"]: item for item in settings.describe(self.ws)["schema"]}
        self.assertIn("prusa-mk4", schema["printing.default_printer_profile"]["choices"])
        self.assertIn("generic-pla", schema["printing.default_printer_profile"]["choices"])

    def test_legacy_image_model_migration(self):
        cad_dir = self.ws / ".cad"
        cad_dir.mkdir()
        target = cad_dir / "settings.json"
        target.write_text(
            json.dumps(
                {
                    "ai_roles": {
                        "design_image": {
                            "engine": "gemini",
                            "model": "gemini-nano-banana-2.1",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        loaded = settings.load(self.ws)
        self.assertEqual(
            loaded["ai_roles.design_image"],
            {"engine": "gemini", "model": "gemini-nano-banana-3"},
        )

        res = settings.update(
            {"ai_roles.design_image": {"engine": "openai", "model": "gpt-image-1"}},
            root=self.ws,
        )
        self.assertEqual(
            res["settings"]["ai_roles.design_image"],
            {"engine": "openai", "model": "gpt-image-2.6-flare"},
        )

    def test_dry_run_atomic_write_and_reset(self):
        dry = settings.update(
            {"units.display_units": "mm", "wood.default_kerf_mm": 2.5},
            root=self.ws,
            dry_run=True,
        )
        self.assertTrue(dry["dry_run"])
        self.assertEqual(
            dry["changed"],
            {
                "units.display_units": {"before": "in", "after": "mm"},
                "wood.default_kerf_mm": {"before": 3.175, "after": 2.5},
            },
        )
        self.assertFalse((self.ws / ".cad" / "settings.json").exists())
        self.assertEqual(settings.settings_mtime_ns(self.ws), 0)

        # Apply nested + flat patch atomically
        applied = settings.update(
            {
                "units": {"display_units": "mm", "imperial_precision": 32},
                "designer.default_finish": "walnut",
                "viewer.show_edges": False,
                "ai_roles.design_vision": {"engine": "anthropic", "model": "claude-sonnet-4-5-20250929"},
            },
            root=self.ws,
        )
        self.assertFalse(applied["dry_run"])
        self.assertEqual(applied["settings"]["units.display_units"], "mm")
        self.assertEqual(applied["settings"]["units.imperial_precision"], 32)
        self.assertEqual(applied["settings"]["designer.default_finish"], "walnut")
        self.assertFalse(applied["settings"]["viewer.show_edges"])
        self.assertGreater(settings.settings_mtime_ns(self.ws), 0)

        # Reset single category
        cat_reset = settings.reset(category="units", root=self.ws)
        self.assertEqual(
            set(cat_reset["changed"]),
            {"units.display_units", "units.imperial_precision"},
        )
        self.assertEqual(cat_reset["settings"]["units.display_units"], "in")
        self.assertEqual(cat_reset["settings"]["designer.default_finish"], "walnut")

        # Reset specific key
        key_reset = settings.reset(["viewer.show_edges"], root=self.ws)
        self.assertEqual(
            key_reset["changed"],
            {"viewer.show_edges": {"before": False, "after": True}},
        )

        # Reset remaining
        all_reset = settings.reset(root=self.ws)
        self.assertEqual(
            set(all_reset["changed"]),
            {"designer.default_finish", "ai_roles.design_vision"},
        )
        self.assertEqual(all_reset["settings"], settings.defaults())

    def test_rejects_linked_settings_file(self):
        outside = self.ws / "outside.json"
        outside.write_text('{"units.display_units": "mm"}', encoding="utf-8")
        cad_dir = self.ws / ".cad"
        cad_dir.mkdir()
        fixtures.link_path(cad_dir / "settings.json", outside)
        with self.assertRaises(ValueError):
            settings.load(self.ws)
        with self.assertRaises(ValueError):
            settings.update({"units.display_units": "mm"}, root=self.ws)

    def test_in_memory_helpers_never_touch_disk(self):
        mem = settings.defaults()
        updated, changed = settings.apply_patch(
            mem, {"units.display_units": "mm", "designer.show_props": False}, root=self.ws
        )
        self.assertEqual(updated["units.display_units"], "mm")
        self.assertFalse(updated["designer.show_props"])
        self.assertEqual(set(changed), {"units.display_units", "designer.show_props"})
        reset_mem, reset_changed = settings.apply_reset(updated, category="units")
        self.assertEqual(reset_mem["units.display_units"], "in")
        self.assertFalse(reset_mem["designer.show_props"])
        self.assertEqual(set(reset_changed), {"units.display_units"})
        self.assertFalse((self.ws / ".cad" / "settings.json").exists())

    def test_subscription_vision_and_provider_scoped_helium_alias(self):
        for provider, model in (
            ("codex", None),
            ("opencode", "google/gemini-4-helium"),
            ("gemini", "gemini-4-helium"),
        ):
            with self.subTest(provider=provider):
                role = {"engine": provider, "model": model}
                settings.update(
                    {"ai_roles.design_vision": role, "ai_roles.design_chat": role,
                     "designer.auto_connect": True},
                    root=self.ws,
                )
                saved = settings.load(self.ws)
                self.assertTrue(saved["designer.auto_connect"])
                expected = "gemini-helium" if provider == "gemini" else model
                for key in ("ai_roles.design_vision", "ai_roles.design_chat"):
                    self.assertEqual(
                        saved[key], {"engine": provider, "model": expected}
                    )


class SettingsCLITests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="settings cli ")
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.enterContext(patch.object(core, "data_root", return_value=self.ws))

    def _run_cli(self, *argv: str) -> str:
        buf = io.StringIO()
        with patch.object(sys, "argv", ["cad", *argv]), redirect_stdout(buf):
            rc = cli_main.main()
        self.assertEqual(rc, 0)
        return buf.getvalue()

    def test_cli_list_get_set_reset(self):
        listed = json.loads(self._run_cli("settings", "list", "--category", "units", "--json"))
        self.assertEqual(
            listed["settings"],
            {"units.display_units": "in", "units.imperial_precision": 16},
        )

        got = json.loads(self._run_cli("settings", "get", "units.display_units", "--json"))
        self.assertEqual(got, {"key": "units.display_units", "value": "in"})

        # String, int, float, boolean, and JSON object parsing
        set_str = json.loads(
            self._run_cli("settings", "set", "units.display_units", "mm", "--json")
        )
        self.assertEqual(set_str["settings"]["units.display_units"], "mm")

        set_int = json.loads(
            self._run_cli("settings", "set", "units.imperial_precision", "32", "--json")
        )
        self.assertEqual(set_int["settings"]["units.imperial_precision"], 32)

        set_bool = json.loads(
            self._run_cli("settings", "set", "designer.show_props", "false", "--json")
        )
        self.assertFalse(set_bool["settings"]["designer.show_props"])

        set_obj = json.loads(
            self._run_cli(
                "settings",
                "set",
                "ai_roles.design_vision",
                '{"engine": "ollama", "model": "qwen3-vl:8b"}',
                "--json",
            )
        )
        self.assertEqual(
            set_obj["settings"]["ai_roles.design_vision"],
            {"engine": "ollama", "model": "qwen3-vl:8b"},
        )

        # Reset specific key and category
        reset_one = json.loads(
            self._run_cli("settings", "reset", "designer.show_props", "--json")
        )
        self.assertTrue(reset_one["settings"]["designer.show_props"])
        self.assertEqual(reset_one["settings"]["units.display_units"], "mm")

        reset_cat = json.loads(
            self._run_cli("settings", "reset", "--category", "units", "--json")
        )
        self.assertEqual(reset_cat["settings"]["units.display_units"], "in")
        self.assertEqual(reset_cat["settings"]["units.imperial_precision"], 16)


class SettingsMCPTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="settings mcp ")
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.root_patch = self.enterContext(
            patch.object(core, "data_root", return_value=self.ws)
        )

    def test_studio_read_only_vs_allow_settings_config(self):
        ro_cfg = server.config(studio=True)["mcpServers"]["cad-workshop"]
        self.assertNotIn("--allow-settings", ro_cfg["args"])

        rw_cfg = server.config(studio=True, settings=True)["mcpServers"]["cad-workshop"]
        self.assertIn("--allow-settings", rw_cfg["args"])

        ro_srv = server.Server(studio=True)
        self.assertIn("list_settings", ro_srv.tools)
        self.assertNotIn("set_settings", ro_srv.tools)
        self.assertNotIn("reset_settings", ro_srv.tools)
        self.assertTrue(ro_srv.tools["list_settings"]["annotations"]["readOnlyHint"])

        # Calling write tools when disabled fails closed with clear message
        denied_set = ro_srv.call("set_settings", {"patch": {"units.display_units": "mm"}})
        self.assertTrue(denied_set["isError"])
        self.assertIn("--allow-settings", denied_set["content"][0]["text"])

        denied_reset = ro_srv.call("reset_settings", {})
        self.assertTrue(denied_reset["isError"])
        self.assertIn("--allow-settings", denied_reset["content"][0]["text"])

        # Both --allow-settings and --allow-actions in studio mode expose write tools
        for srv in (
            server.Server(studio=True, settings=True),
            server.Server(studio=True, actions=True),
        ):
            self.assertIn("list_settings", srv.tools)
            self.assertIn("set_settings", srv.tools)
            self.assertIn("reset_settings", srv.tools)
            self.assertFalse(srv.tools["set_settings"]["annotations"]["readOnlyHint"])
            self.assertFalse(srv.tools["reset_settings"]["annotations"]["readOnlyHint"])

    def test_mcp_argument_validation_scrubbing_and_workspace_guard(self):
        srv = server.Server(studio=True, settings=True)
        # Bad args rejected before touching disk
        for bad in (None, [], {"extra": 1}, {"category": "invalid"}):
            self.assertTrue(srv.call("list_settings", bad)["isError"], bad)
        for bad in (
            {},
            {"patch": "not-an-object"},
            {"patch": {"units.display_units": "mm"}, "dry_run": "yes"},
            {"patch": {"units.display_units": "mm"}, "extra": 1},
        ):
            self.assertTrue(srv.call("set_settings", bad)["isError"], bad)
        for bad in (
            {"keys": "units.display_units"},
            {"keys": [123]},
            {"keys": [""]},
            {"category": "bogus"},
        ):
            self.assertTrue(srv.call("reset_settings", bad)["isError"], bad)

        # Secret rejection never leaks secret or paths
        secret_reply = srv.call(
            "set_settings",
            {"patch": {"ai_roles.design_chat": {"engine": "openai", "model": "sk-test-1234567890"}}},
        )
        self.assertTrue(secret_reply["isError"])
        self.assertNotIn("sk-test-", secret_reply["content"][0]["text"])
        self.assertNotIn(str(self.ws), secret_reply["content"][0]["text"])

        # Workspace switch guard blocks all settings tools
        other = self.ws / "other-ws"
        other.mkdir()
        self.root_patch.return_value = other
        for tool, args in (
            ("list_settings", {}),
            ("set_settings", {"patch": {"units.display_units": "mm"}}),
            ("reset_settings", {}),
        ):
            blocked = srv.call(tool, args)
            self.assertTrue(blocked["isError"], tool)
            self.assertIn("Workspace changed", blocked["content"][0]["text"])
            self.assertNotIn(str(self.ws), blocked["content"][0]["text"])

    def test_real_stdio_jsonrpc_settings_lifecycle(self):
        cfg = server.config(studio=True, settings=True)["mcpServers"]["cad-workshop"]
        requests = [
            ("initialize", {"protocolVersion": "2025-11-25"}),
            ("notifications/initialized", {}),
            ("tools/list", {}),
            ("tools/call", {"name": "list_settings", "arguments": {"category": "units"}}),
            (
                "tools/call",
                {
                    "name": "set_settings",
                    "arguments": {
                        "patch": {"units.display_units": "mm", "wood.default_kerf_mm": 2.4},
                        "dry_run": True,
                    },
                },
            ),
            (
                "tools/call",
                {
                    "name": "set_settings",
                    "arguments": {
                        "patch": {"units.display_units": "mm", "wood.default_kerf_mm": 2.4},
                    },
                },
            ),
            ("tools/call", {"name": "list_settings", "arguments": {"category": "units"}}),
            (
                "tools/call",
                {"name": "reset_settings", "arguments": {"category": "units"}},
            ),
            ("tools/call", {"name": "list_settings", "arguments": {}}),
        ]
        lines = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": method,
                    "params": params,
                    **({} if method == "notifications/initialized" else {"id": i}),
                }
            )
            for i, (method, params) in enumerate(requests)
        ]
        env = dict(os.environ)
        env["CAD_WORKSPACE"] = str(self.ws)
        with TemporaryDirectory(prefix="settings stdio ") as cwd:
            proc = subprocess.run(
                [cfg["command"], *cfg["args"]],
                cwd=cwd,
                env=env,
                input="\n".join(lines) + "\n",
                text=True,
                capture_output=True,
                timeout=60,
                check=True,
            )
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        init, listed, list_units, dry_res, set_res, after_set, reset_res, final_all = replies
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        tool_names = {t["name"] for t in listed["result"]["tools"]}
        self.assertTrue({"list_settings", "set_settings", "reset_settings"} <= tool_names)

        self.assertEqual(
            _unpack(list_units["result"])["settings"],
            {"units.display_units": "in", "units.imperial_precision": 16},
        )
        dry_data = _unpack(dry_res["result"])
        self.assertTrue(dry_data["dry_run"])
        self.assertEqual(dry_data["settings"]["units.display_units"], "mm")

        set_data = _unpack(set_res["result"])
        self.assertFalse(set_data["dry_run"])
        self.assertEqual(set_data["settings"]["wood.default_kerf_mm"], 2.4)

        self.assertEqual(
            _unpack(after_set["result"])["settings"],
            {"units.display_units": "mm", "units.imperial_precision": 16},
        )
        reset_data = _unpack(reset_res["result"])
        self.assertEqual(reset_data["settings"]["units.display_units"], "in")
        self.assertEqual(reset_data["settings"]["wood.default_kerf_mm"], 2.4)

        final_data = _unpack(final_all["result"])
        self.assertEqual(set(final_data["settings"]), set(settings.SETTINGS_SCHEMA))
        self.assertEqual(
            final_data["settings"]["ai_roles.enclosure_edit"],
            {"engine": "offline", "model": None, "models": {}},
        )
        self.assertGreater(final_data["version"], 0)

        # Ensure no private paths leaked over stdio
        self.assertNotIn(str(self.ws), proc.stdout)
        self.assertNotIn(str(core.ROOT), proc.stdout)
        privacy.verify_text(proc.stdout.encode("utf-8"))
