"""Tests for the built-in Workshop AI agent engine (synthetic data and mocks only)."""

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import core, machine
from workshop.app import Session, projects
from workshop.intelligence import agent, keys, ollama, vault

SECRET = "synthetic-agent-credential"


def fake_capability_profile():
    return {
        "station": {
            "os": "Linux",
            "arch": "x86_64",
            "cpu_cores": 8,
            "logical_cores": 16,
            "ram_total_mib": 16384,
            "ram_available_mib": 12000,
            "gpus": [{"model": "Example GPU", "vram_mib": 8192}],
            "store_state": "current",
            "reference_ok": True,
            "runtime_ok": True,
        },
        "summary_text": "Linux x86_64 · 8 cores · 16.0 GiB RAM · Core CAD ready",
        "workflows": [
            {
                "id": "core_cad",
                "title": "Core CAD",
                "status": "ready",
                "mode": "Built-in Python CAD",
                "summary": "Parametric parts, plans, buildings, woodworking, STEP/3MF/DXF/PDF.",
                "command": "./cad doctor",
                "optional_install": None,
            },
            {
                "id": "simulation",
                "title": "Simulation & FEA",
                "status": "adapted",
                "mode": "Core analytical screening",
                "summary": "Analytical beam, wall, and flow screening ready; native CalculiX optional.",
                "command": "./cad simulate --help",
                "optional_install": "./cad apps bim --install",
            },
            {
                "id": "rendering",
                "title": "3D Rendering",
                "status": "optional",
                "mode": "Interactive 3D web preview",
                "summary": "Stock Blender not installed; interactive WebGL preview is active.",
                "command": "./cad hardware-info",
                "optional_install": "./cad apps render --install",
            },
        ],
        "limits": ["Solver discovery does not validate engineering results or physical fit."],
    }


def provider_responses(answer='{"reply":"Adjusted width to 90 mm.","changes":{"dimensions.width_mm":90}}'):
    text = {"type": "text", "text": answer}
    return {
        "openai": {
            "model": "gpt-5-mini-2025-08-07",
            "status": "completed",
            "error": None,
            "output": [
                {"type": "reasoning"},
                {
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": answer}],
                },
            ],
        },
        "gemini": {
            "model": agent.CHAT_MODELS["gemini"][0],
            "status": "completed",
            "steps": [
                {"type": "user_input"},
                {"type": "thought"},
                {"type": "model_output", "content": [text]},
            ],
        },
        "anthropic": {
            "model": agent.CHAT_MODELS["anthropic"][0],
            "stop_reason": "end_turn",
            "role": "assistant",
            "content": [text],
        },
        "openrouter": {
            "model": agent.CHAT_MODELS["openrouter"][0],
            "provider": "OpenAI",
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": answer},
                }
            ],
        },
    }


class WorkshopAgentOptionsAndCatalogTests(TestCase):
    def test_chat_models_match_validation_regex(self):
        self.assertEqual(
            set(agent.CHAT_MODELS),
            {"openai", "gemini", "anthropic", "openrouter", "ollama"},
        )
        for provider, models in agent.CHAT_MODELS.items():
            self.assertTrue(models, provider)
            for model in models:
                self.assertRegex(model, r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}$")

    def test_options_demo_never_touches_vault_or_keys(self):
        with (
            patch.object(keys, "manage") as manage_mock,
            patch.object(vault, "get") as vault_get_mock,
            patch.object(agent.shutil, "which", return_value=None),
        ):
            res = agent.options(demo=True)
        manage_mock.assert_not_called()
        vault_get_mock.assert_not_called()
        self.assertTrue(res["demo"])
        self.assertFalse(res["store_available"])
        self.assertEqual(res["default_provider"], "offline")
        ids = [p["id"] for p in res["providers"]]
        self.assertEqual(
            ids, ["offline", "openai", "gemini", "anthropic", "openrouter", "ollama"]
        )
        by_id = {p["id"]: p for p in res["providers"]}
        self.assertTrue(by_id["offline"]["ready"])
        self.assertFalse(by_id["offline"]["remote"])
        self.assertFalse(by_id["ollama"]["ready"])
        for p in ("openai", "gemini", "anthropic", "openrouter"):
            self.assertTrue(by_id[p]["remote"])
            self.assertFalse(by_id[p]["saved"])
            self.assertFalse(by_id[p]["ready"])
            self.assertIn("--demo", by_id[p]["detail"])
            self.assertEqual(by_id[p]["models"], agent.CHAT_MODELS[p])
            self.assertEqual(by_id[p]["default_model"], agent.CHAT_MODELS[p][0])

    def test_options_personal_checks_saved_keys_and_handles_store_errors(self):
        saved = {"anthropic": SECRET}
        with (
            patch.object(vault, "get", side_effect=saved.get),
            patch.object(agent.shutil, "which", return_value="/usr/bin/ollama"),
        ):
            res = agent.options(demo=False, default_ollama="llama3.2:3b")
        self.assertNotIn(SECRET, json.dumps(res))
        self.assertFalse(res["demo"])
        self.assertTrue(res["store_available"])
        self.assertEqual(res["default_provider"], "ollama")
        by_id = {p["id"]: p for p in res["providers"]}
        self.assertTrue(by_id["anthropic"]["saved"])
        self.assertTrue(by_id["anthropic"]["ready"])
        self.assertFalse(by_id["openai"]["saved"])
        self.assertFalse(by_id["openai"]["ready"])
        self.assertTrue(by_id["ollama"]["ready"])
        self.assertEqual(by_id["ollama"]["models"], ["llama3.2:3b"])
        self.assertEqual(by_id["ollama"]["default_model"], "llama3.2:3b")
        self.assertNotIn("/usr/bin/ollama", json.dumps(res))

        for exc in (vault.Unavailable("locked"), OSError("bus down"), ValueError("bad")):
            with (
                patch.object(keys, "manage", side_effect=exc),
                patch.object(agent.shutil, "which", return_value=None),
            ):
                err_res = agent.options(demo=False)
            self.assertFalse(err_res["store_available"])
            for p in err_res["providers"]:
                if p["remote"]:
                    self.assertFalse(p["saved"])
                    self.assertFalse(p["ready"])

    def test_templates_catalog_covers_all_core_metadata(self):
        meta = agent.templates_catalog()
        self.assertEqual(meta["kinds"], list(core.TEMPLATES))
        self.assertEqual(set(meta["templates"]), set(core.TEMPLATES))
        self.assertEqual(set(meta["parts"]), {"spacer", "standoff", "plate", "flange", "coupon"})
        self.assertIn("workbench", meta["wood_families"])
        self.assertIn("mortise-tenon", meta["wood_families"])
        self.assertIn("M4", meta["hardware"])
        self.assertIn("M6", meta["hardware"])
        self.assertEqual(meta["templates"]["part"]["default_units"], "mm")
        self.assertEqual(meta["templates"]["plan"]["default_units"], "in")
        self.assertEqual(meta["templates"]["building"]["default_units"], "in")
        self.assertEqual(meta["templates"]["architecture"]["default_units"], "mm")
        self.assertEqual(meta["templates"]["wood"]["default_units"], "in")
        self.assertEqual(meta["templates"]["wood"]["units"], ["in", "mm"])


class WorkshopAgentContextAndPrepareTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = Path(cls.enterClassContext(TemporaryDirectory(prefix="agent test ")))
        cls.projects_dir = cls.home / "projects"
        cls.projects_dir.mkdir()
        cls.plate_folder = fixtures.copy_built(
            cls.projects_dir, "part", "plate-one", part="plate"
        )
        cls.plate_info = projects.describe(cls.plate_folder)

    def test_build_context_design_and_home_modes_and_scrubbing(self):
        fake_user_path = "/" + "/".join(("home", "example-operator", "private", "file.toml"))
        fake_email = "person" + "@" + "example.org"
        fake_token = "sk-" + "proj-" + "1234567890abcdef1234"
        dirty_project = {
            **self.plate_info,
            "findings": [{"action": f"Inspect {fake_user_path} and notify {fake_email}"}],
            "assumptions": {"note": f"secret {fake_token} at {self.home}"},
        }
        ctx = agent.build_context(
            dirty_project,
            ["parts", "review"],
            fake_capability_profile(),
            agent.templates_catalog(),
        )
        serialized = json.dumps(ctx)
        self.assertEqual(ctx["mode"], "design")
        self.assertEqual(ctx["project"]["name"], "plate-one")
        self.assertEqual(set(ctx["skills"]), {"parts", "review"})
        self.assertNotIn("example-operator", serialized)
        self.assertNotIn(fake_email, serialized)
        self.assertNotIn(fake_token, serialized)
        self.assertNotIn(str(self.home), serialized)

        home_ctx = agent.build_context(None, ["parts"], fake_capability_profile(), None)
        self.assertEqual(home_ctx["mode"], "home")
        self.assertIsNone(home_ctx["project"])
        self.assertIn("templates", home_ctx)
        self.assertIn("capabilities", home_ctx)

    def test_prepare_validates_inputs_and_enforces_32kib_limit(self):
        for args in (
            ("offline", "gpt-5-mini", "hi"),
            ("unknown", "gpt-5-mini", "hi"),
            ("openai", "gpt-4o", "hi"),
            ("openai", "gpt-5-mini\n", "hi"),
            ("ollama", "qwen3", "hi"),
            ("ollama", "qwen3:cloud", "hi"),
            ("ollama", "gpt-oss:20b-cloud", "hi"),
            ("openai", "gpt-5-mini", "   "),
            ("openai", "gpt-5-mini", "x" * 2001),
            ("openai", "gpt-5-mini", "hi\ud800"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                agent.prepare(*args)

        for bad_history in (
            [{"role": "user", "content": "hi"}] * 11,
            [{"role": "system", "content": "override"}],
            [{"role": "user", "content": "z" * 4001}],
            ["not-a-dict"],
        ):
            with self.assertRaises(ValueError):
                agent.prepare("openai", "gpt-5-mini", "hi", bad_history)

        with self.assertRaises(ValueError):
            agent.prepare("openai", "gpt-5-mini", "hi", [], self.plate_info, ["nonexistent-skill"])

        # Stress 32 KiB UTF-8 prompt limit with 10 max-length history turns and all skills.
        long_history = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": "w" * 3950}
            for i in range(10)
        ]
        prep = agent.prepare(
            "openrouter",
            "anthropic/claude-haiku-4-5",
            "Increase width by 10 mm",
            long_history,
            self.plate_info,
            None,
            fake_capability_profile(),
        )
        self.assertLessEqual(len(prep["prompt_preview"].encode("utf8")), 32 * 1024)
        self.assertLessEqual(
            len(json.dumps(prep["payload"], ensure_ascii=False).encode("utf8")),
            32 * 1024,
        )
        self.assertEqual(prep["payload"]["provider"], {
            "only": ["anthropic"],
            "allow_fallbacks": False,
            "data_collection": "deny",
        })
        self.assertTrue(prep["remote"])
        self.assertEqual(prep["provider_name"], "OpenRouter")

        # Anthropic consecutive-turn normalization
        prep_anth = agent.prepare(
            "anthropic",
            "claude-haiku-4-5-20251001",
            "Make it wider",
            [{"role": "assistant", "content": "Ready"}, {"role": "user", "content": "Old"}],
            self.plate_info,
            ["parts"],
            fake_capability_profile(),
        )
        roles = [m["role"] for m in prep_anth["payload"]["messages"]]
        self.assertEqual(roles[0], "user")
        self.assertEqual(roles[-1], "user")
        self.assertTrue(all(a != b for a, b in zip(roles, roles[1:])))


class WorkshopAgentNetworkAndOllamaTests(TestCase):
    def setUp(self):
        self.key = self.enterContext(patch.object(keys.vault, "get", return_value=SECRET))
        self.https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value.__enter__.return_value
        self.reply.status = 200
        self.local = self.enterContext(patch.object(ollama, "_call"))

    def test_gemini_helium_alias_is_canonical_before_confirmation(self):
        prep = agent.prepare(
            "gemini", "gemini-4-helium", "Set width to 90", [], None, ["parts"], None
        )
        self.assertEqual(prep["model"], "gemini-helium")
        self.assertEqual(prep["payload"]["model"], "gemini-helium")
        self.https.assert_not_called()

    def test_remote_providers_single_bounded_request_and_headers(self):
        resps = provider_responses()
        for provider, expected_path in (
            ("openai", "/v1/responses"),
            ("gemini", "/v1beta/interactions"),
            ("anthropic", "/v1/messages"),
            ("openrouter", "/api/v1/chat/completions"),
        ):
            model = agent.CHAT_MODELS[provider][0]
            prep = agent.prepare(provider, model, "Set width to 90", [], None, ["parts"], None)
            self.https.reset_mock()
            self.key.reset_mock()
            self.reply.read.return_value = json.dumps(resps[provider]).encode()
            answer = agent.run_remote(provider, model, prep["payload"])
            self.assertIn("90", answer)
            self.key.assert_called_once_with(provider)
            self.https.assert_called_once_with(keys.ENDPOINTS[provider][1], timeout=60)
            self.conn.request.assert_called_once()
            method, path = self.conn.request.call_args.args[:2]
            headers = self.conn.request.call_args.kwargs["headers"]
            body = json.loads(self.conn.request.call_args.kwargs["body"])
            self.assertEqual((method, path), ("POST", expected_path))
            self.assertIs(body["stream"], False)
            if provider == "gemini":
                self.assertEqual(headers["x-goog-api-key"], SECRET)
            else:
                self.assertEqual(headers["Authorization"], "Bearer " + SECRET)
            if provider == "anthropic":
                self.assertEqual(headers["anthropic-version"], "2026-10-21")
            if provider == "openrouter":
                self.assertEqual(body["provider"]["only"], ["openai"])
                self.assertIs(body["provider"]["allow_fallbacks"], False)
                self.assertEqual(body["provider"]["data_collection"], "deny")
            self.reply.read.assert_called_once_with(agent.READ_LIMIT + 1)
            self.conn.close.assert_called_once()
        self.local.assert_not_called()

    def test_remote_openrouter_vendor_prefix_matches_selected_model(self):
        for model, vendor, route in (
            ("anthropic/claude-haiku-4-5", "anthropic", "Anthropic"),
            ("google/gemini-2.5-flash", "google", "Google"),
        ):
            prep = agent.prepare("openrouter", model, "Help", [], None, ["parts"], None)
            self.assertEqual(prep["payload"]["provider"]["only"], [vendor])
            self.reply.read.return_value = json.dumps(
                {
                    "model": model,
                    "provider": route,
                    "choices": [
                        {"finish_reason": "stop", "message": {"role": "assistant", "content": '{"reply":"ok"}'}}
                    ],
                }
            ).encode()
            self.assertEqual(agent.run_remote("openrouter", model, prep["payload"]), '{"reply":"ok"}')

    def test_remote_rejects_bad_inputs_errors_leaks_and_redirects(self):
        prep = agent.prepare("openai", "gpt-5-mini", "Hi", [], None, ["parts"], None)
        # Reject wrong openrouter routing before touching vault/network
        bad_or = agent.prepare("openrouter", "openai/gpt-5-mini", "Hi", [], None, ["parts"], None)["payload"]
        bad_or["provider"]["allow_fallbacks"] = True
        with self.assertRaises(ValueError):
            agent.run_remote("openrouter", "openai/gpt-5-mini", bad_or)
        self.key.assert_not_called()
        self.https.assert_not_called()

        # Secret leak in answer rejected
        self.reply.read.return_value = json.dumps(provider_responses(SECRET)["openai"]).encode()
        with self.assertRaises(ValueError) as err:
            agent.run_remote("openai", "gpt-5-mini", prep["payload"])
        self.assertNotIn(SECRET, str(err.exception))
        self.assertIsNone(err.exception.__context__)

        # Model confusion rejected (gpt-5 requested, gpt-5-mini returned)
        prep_gpt5 = agent.prepare("openai", "gpt-5", "Hi", [], None, ["parts"], None)
        self.reply.read.return_value = json.dumps(provider_responses()["openai"]).encode()
        with self.assertRaises(ValueError):
            agent.run_remote("openai", "gpt-5", prep_gpt5["payload"])

        # Redirect / HTTP error never retries and never leaks exception text
        self.https.reset_mock()
        self.reply.status = 302
        with self.assertRaises(ValueError) as err:
            agent.run_remote("openai", "gpt-5-mini", prep["payload"])
        self.assertIsNone(err.exception.__context__)
        self.reply.read.assert_not_called()
        self.conn.request.assert_called_once()

        self.conn.request.side_effect = OSError(SECRET)
        with self.assertRaises(ValueError) as err:
            agent.run_remote("openai", "gpt-5-mini", prep["payload"])
        self.assertNotIn(SECRET, str(err.exception))
        self.assertIsNone(err.exception.__context__)

        # Vault failure sanitized
        self.key.side_effect = subprocess.SubprocessError(SECRET)
        with self.assertRaisesRegex(ValueError, "credential store") as err:
            agent.run_remote("openai", "gpt-5-mini", prep["payload"])
        self.assertNotIn(SECRET, str(err.exception))

    def test_run_ollama_verifies_local_weights_and_rejects_cloud(self):
        model = "qwen3:4b"
        prep = agent.prepare("ollama", model, "Help", [], None, ["parts"], None)
        tags = {"models": [{"name": model, "digest": "deadbeef"}]}
        info = {"capabilities": ["completion"]}
        chat_ok = {
            "model": model,
            "done": True,
            "done_reason": "stop",
            "message": {"role": "assistant", "content": '{"reply":"ok"}'},
        }
        with patch.object(ollama, "manifest", return_value="deadbeef") as manifest:
            self.local.side_effect = [tags, info | {"remote_host": "cloud.invalid"}]
            with self.assertRaises(ValueError):
                agent.run_ollama(model, prep["payload"])
            self.local.side_effect = [tags, info | {"cloud": True}]
            with self.assertRaises(ValueError):
                agent.run_ollama(model, prep["payload"])
            self.local.side_effect = [tags, info, chat_ok]
            self.assertEqual(agent.run_ollama(model, prep["payload"]), '{"reply":"ok"}')
            # Manifest tampering during call rejected
            manifest.side_effect = ["deadbeef", "deadbeef", "changed"]
            self.local.side_effect = [tags, info, chat_ok]
            with self.assertRaises(ValueError):
                agent.run_ollama(model, prep["payload"])
        self.key.assert_not_called()
        self.https.assert_not_called()


class WorkshopAgentParseAndOfflineTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="agent offline tpl ")
        cls.addClassCleanup(tmp.cleanup)
        template_projects = Path(tmp.name).resolve() / "projects"
        cls._plate_tpl = fixtures.copy_built(
            template_projects, "part", "fixture", part="plate"
        )

    def setUp(self):
        tmp = TemporaryDirectory(prefix="agent offline ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.session = Session(self.home, machine.defaults(), demo=True)
        self.session.projects.mkdir()
        self.folder = shutil.copytree(
            self._plate_tpl, self.session.projects / "fixture"
        )
        self.plate = projects.describe(self.folder)

    def test_parse_reply_fences_plain_text_and_validation(self):
        # Fenced JSON with valid + invalid changes, valid tab, valid commands
        raw = """```json
{
  "reply": "Updating width to 90 mm.",
  "changes": {
    "dimensions.width_mm": 90,
    "dimensions.height_mm": "8.5",
    "unknown.param": 12,
    "dimensions.depth_mm": "nan",
    "dimensions.corner_mm": true
  },
  "next_tab": "design",
  "commands": ["./cad build fixture", "bad\\nline", "c1", "c2", "c3", "c4", "c5"]
}
```"""
        parsed = agent.parse_reply(raw, self.plate)
        self.assertEqual(parsed["reply"], "Updating width to 90 mm.")
        self.assertEqual(
            parsed["changes"],
            {"dimensions.width_mm": "90", "dimensions.height_mm": "8.5"},
        )
        self.assertEqual(parsed["next_tab"], "design")
        self.assertEqual(len(parsed["commands"]), 5)

        # Changes stripped when project_info is None; invalid create_project sanitized/dropped
        home_parsed = agent.parse_reply(
            json.dumps(
                {
                    "reply": "Created plate",
                    "changes": {"dimensions.width_mm": 90},
                    "create_project": {
                        "kind": "part",
                        "name": "My M6 Plate",
                        "part": "plate",
                        "fastener": "m6",
                        "units": "mm",
                        "family": "workbench",
                    },
                    "next_tab": "not-a-tab",
                }
            ),
            None,
        )
        self.assertNotIn("changes", home_parsed)
        self.assertNotIn("next_tab", home_parsed)
        self.assertEqual(
            home_parsed["create_project"],
            {"kind": "part", "name": "my-m6-plate", "part": "plate", "fastener": "M6"},
        )
        # Verify create_project works directly with core.new_project
        new_path = core.new_project(base=self.session.projects, **home_parsed["create_project"])
        self.assertTrue((new_path / "design.toml").is_file())

        # Traversal / reserved names rejected
        for bad_name in ("../escape", "con", "nul", "---"):
            out = agent.parse_reply(
                json.dumps({"reply": "x", "create_project": {"kind": "custom", "name": bad_name}}),
                None,
            )
            self.assertNotIn("create_project", out)

        # Plain text fallback
        plain = agent.parse_reply("Plain advice " + ("a" * 5000), self.plate)
        self.assertEqual(len(plain["reply"]), 4000)
        self.assertNotIn("changes", plain)

    def test_offline_reply_machine_and_capabilities(self):
        with patch("workshop.capabilities.read") as read_mock:
            read_mock.return_value = {
                "status": "check",
                "max_jobs": 1,
                "reasons": ["Use CPU mode."],
                "next_steps": [],
            }
            res = agent.offline_reply("machine recommend render", self.plate, ["machine"])
            self.assertTrue(res["local"])
            self.assertIn("Use CPU mode", res["reply"])
            read_mock.assert_called_once_with("recommend", task="render")

        cap = fake_capability_profile()
        for q in (
            "what can this computer do",
            "capabilities",
            "installed tools",
            "can i render",
            "can i run fea",
            "hardware",
        ):
            r = agent.offline_reply(q, None, None, cap)
            self.assertEqual(r["next_tab"], "fleet")
            self.assertTrue(r["reply"])

    def test_offline_reply_design_single_multi_relative_and_lookups(self):
        # Single-param edit + real preview check
        single = agent.offline_reply("set width to 90", self.plate)
        self.assertEqual(single["changes"], {"dimensions.width_mm": "90"})
        prev = self.session.dispatch(
            {
                "op": "preview",
                "name": self.plate["name"],
                "sha": self.plate["sha"],
                "revision": self.plate["revision"],
                "digest": self.plate["digest"],
                "changes": single["changes"],
            }
        )
        self.assertEqual(prev["metrics"]["envelope_mm"], [90, 50, 5])

        # Multi-param edit ("set width to 90 and thickness to 8") + real preview
        multi = agent.offline_reply("set width to 90 and thickness to 8", self.plate)
        self.assertEqual(
            multi["changes"],
            {"dimensions.width_mm": "90", "dimensions.height_mm": "8"},
        )
        prev_multi = self.session.dispatch(
            {
                "op": "preview",
                "name": self.plate["name"],
                "sha": self.plate["sha"],
                "revision": self.plate["revision"],
                "digest": self.plate["digest"],
                "changes": multi["changes"],
            }
        )
        self.assertEqual(prev_multi["metrics"]["envelope_mm"], [90, 50, 8])

        # Relative edits (single and combined)
        rel1 = agent.offline_reply("make width 10 mm wider", self.plate)
        self.assertEqual(rel1["changes"], {"dimensions.width_mm": "90"})
        rel2 = agent.offline_reply("increase height by 15", self.plate)
        self.assertEqual(rel2["changes"], {"dimensions.height_mm": "20"})
        rel3 = agent.offline_reply("reduce pitch_x by 4", self.plate)
        self.assertEqual(rel3["changes"], {"dimensions.pitch_x_mm": "56"})
        rel4 = agent.offline_reply("increase width by 10 and depth by 5", self.plate)
        self.assertEqual(
            rel4["changes"],
            {"dimensions.width_mm": "90", "dimensions.depth_mm": "55"},
        )

        # Lookup queries and non-edit question with "and"
        dim_ans = agent.offline_reply("What are the dimensions and size?", self.plate)
        self.assertIn("dimensions.width_mm = 80", dim_ans["reply"])
        self.assertNotIn("changes", dim_ans)
        rev_ans = agent.offline_reply("What are the checks and warnings?", self.plate)
        self.assertIn("Current", rev_ans["reply"])
        self.assertNotIn("changes", rev_ans)

        # Unbuilt project lookup does not KeyError
        unbuilt_folder = core.new_project("part", "unbuilt-part", self.session.projects)
        unbuilt = projects.describe(unbuilt_folder)
        self.assertIn("dimensions.outside_mm", agent.offline_reply("dimensions", unbuilt)["reply"])

        # Ambiguous plan width still raises ValueError
        plan_folder = fixtures.copy_built(self.session.projects, "plan", "studio")
        plan_info = projects.describe(plan_folder)
        with self.assertRaises(ValueError):
            agent.offline_reply("set width to 34", plan_info)

    def test_offline_reply_home_starters_and_help(self):
        cases = (
            ("build a garage workbench", {"kind": "wood", "family": "workbench"}),
            ("design an M6 mounting plate", {"kind": "part", "part": "plate", "fastener": "M6"}),
            ("draft a metric floor plan", {"kind": "plan", "units": "mm"}),
            ("build a shed", {"kind": "building", "units": "in"}),
            ("design an enclosure", {"kind": "custom"}),
            ("build a bookcase", {"kind": "cabinet"}),
        )
        for prompt, expected_subset in cases:
            with self.subTest(prompt=prompt):
                res = agent.offline_reply(prompt, None)
                cp = res.get("create_project")
                self.assertIsInstance(cp, dict)
                for k, v in expected_subset.items():
                    self.assertEqual(cp[k], v)
                created = core.new_project(base=self.session.projects, **cp)
                self.assertTrue((created / "design.toml").is_file())

        metric_desk = agent.offline_reply("create a metric desk", None)["create_project"]
        self.assertEqual(metric_desk["kind"], "wood")
        self.assertEqual(metric_desk["family"], "desk")
        self.assertEqual(metric_desk["units"], "mm")

        inch_desk = agent.offline_reply("create a desk", None)["create_project"]
        self.assertEqual(inch_desk["kind"], "wood")
        self.assertEqual(inch_desk["family"], "desk")
        self.assertEqual(inch_desk["units"], "in")

        help_res = agent.offline_reply("help", None)
        self.assertIn("build a garage workbench", help_res["reply"])
        self.assertNotIn("create_project", help_res)
