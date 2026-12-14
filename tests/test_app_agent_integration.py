"""End-to-end integration tests for studio station-profile, agent API, cad status, and cad start."""

import json
import os
import shutil
import sys
import threading
from contextlib import closing, redirect_stdout
from http.client import HTTPConnection
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from setup import privacy
from tests import fixtures
from workshop import __main__, capabilities, core, intelligence, machine, workspace
from workshop.app import Server, Session, assistant, projects
from workshop.capabilities import adapt
from workshop.intelligence import agent, keys, vault


def _sample_profile(*, demo=False):
    return {
        "station": {
            "os": "Linux",
            "arch": "x86_64",
            "cpu_cores": 8,
            "logical_cores": 16,
            "ram_total_mib": 16384,
            "ram_available_mib": 12288,
            "gpus": [{"model": "Example GPU", "vram_mib": 8192}],
            "store_state": "current",
            "reference_ok": True,
            "runtime_ok": True,
        },
        "summary_text": "Linux x86_64 · 8 cores · 16.0 GiB RAM · Core CAD ready",
        "workflows": [
            {
                "id": wf,
                "title": wf.replace("_", " ").title(),
                "status": "ready",
                "mode": "Built-in Python CAD",
                "summary": "Ready.",
                "command": "./cad doctor",
                "optional_install": None,
            }
            for wf in adapt.WORKFLOW_ORDER
        ],
        "ai": {
            "demo": bool(demo),
            "store_name": "Test credential store",
            "store_available": not demo,
            "saved_providers": [] if demo else ["openai"],
            "ollama_installed": True,
            "ollama_models": 1,
            "codex_installed": False,
        },
        "limits": [],
    }


def _scope(info):
    return {
        key: info[key]
        for key in ("name", "sha", "revision", "digest", "intent_sha")
        if key in info
    }


class AppAgentSessionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="agent app tpl ")
        cls.addClassCleanup(tmp.cleanup)
        template_home = Path(tmp.name).resolve()
        template_projects = template_home / "projects"
        cls._plate_tpl = fixtures.copy_built(
            template_projects, "part", "plate-one", part="plate"
        )
        cls._other_tpl = fixtures.copy_built(
            template_projects, "part", "spacer-two", part="spacer"
        )

    def setUp(self):
        tmp = TemporaryDirectory(prefix="agent app ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.object(core, "data_root", return_value=self.home))
        self.session = Session(self.home, machine.defaults(), demo=False)
        self.session.projects.mkdir()
        self.plate_dir = shutil.copytree(
            self._plate_tpl, self.session.projects / "plate-one"
        )
        self.plate = projects.describe(self.plate_dir)
        self.other_dir = shutil.copytree(
            self._other_tpl, self.session.projects / "spacer-two"
        )
        self.other = projects.describe(self.other_dir)

    def dispatch(self, **payload):
        return self.session.dispatch(payload)

    def test_dashboard_preserved_and_station_profile_strict_and_sanitized(self):
        with (
            patch.object(capabilities, "overview") as overview_mock,
            patch.object(intelligence, "dashboard") as intel_mock,
            patch.object(adapt, "profile") as profile_mock,
            patch.object(agent, "options") as options_mock,
            patch.object(vault, "get") as vault_mock,
        ):
            dash = self.dispatch(op="dashboard")
        self.assertNotIn("resources", dash)
        self.assertIn("skills", dash)
        overview_mock.assert_not_called()
        intel_mock.assert_not_called()
        profile_mock.assert_not_called()
        options_mock.assert_not_called()
        vault_mock.assert_not_called()

        with patch.object(adapt, "profile", return_value=_sample_profile()) as prof:
            res = self.dispatch(op="station-profile")
        prof.assert_called_once_with(demo=False)
        self.assertEqual(res["summary_text"], _sample_profile()["summary_text"])

        for bad in (
            {"op": "station-profile", "demo": True},
            {"op": "station-profile", "name": "plate-one"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.session.dispatch(bad)

        secret_path = "/" + "home" + "/synthetic-operator/secret/store.sqlite3"
        with (
            patch.object(adapt, "profile", side_effect=RuntimeError(secret_path)),
            self.assertRaises(ValueError) as err,
        ):
            self.dispatch(op="station-profile")
        self.assertNotIn("synthetic-operator", str(err.exception))
        self.assertNotIn(secret_path, str(err.exception))

        with (
            patch.object(core, "data_root", return_value=self.home / "other"),
            self.assertRaisesRegex(ValueError, "Workspace changed"),
        ):
            self.dispatch(op="station-profile")

    def test_agent_options_and_demo_mode_isolation(self):
        self.assertEqual(self.session.agent_consents, set())
        self.assertEqual(self.session.agent_challenges, {})

        with (
            patch.object(
                keys,
                "manage",
                return_value={
                    "store": "Test store",
                    "providers": [
                        {"provider": p, "name": p.title(), "saved": p == "openai"}
                        for p in vault.PROVIDERS
                    ],
                },
            ),
            patch.object(agent.shutil, "which", return_value="/usr/bin/ollama"),
        ):
            opts = self.dispatch(op="agent", action="options")
        self.assertFalse(opts["demo"])
        self.assertTrue(opts["store_available"])
        self.assertEqual(opts["consented_providers"], [])
        by_id = {row["id"]: row for row in opts["providers"]}
        self.assertTrue(by_id["openai"]["saved"])
        self.assertFalse(by_id["gemini"]["saved"])

        with self.assertRaises(ValueError):
            self.dispatch(op="agent", action="options", extra=1)
        with self.assertRaises(ValueError):
            self.dispatch(op="agent", action="unknown")
        with self.assertRaises(ValueError):
            self.dispatch(op="agent", action=["options"])

        demo_session = Session(
            self.home, machine.defaults(), demo=True, model="llama3.2:3b"
        )
        with (
            patch.object(keys, "manage") as manage_mock,
            patch.object(vault, "get") as vault_mock,
            patch.object(agent.shutil, "which", return_value=None),
        ):
            demo_opts = demo_session.dispatch({"op": "agent", "action": "options"})
            demo_profile = demo_session.dispatch({"op": "station-profile"})
            with self.assertRaisesRegex(ValueError, "without --demo"):
                demo_session.dispatch(
                    {
                        "op": "agent",
                        "action": "prepare",
                        "provider": "openai",
                        "message": "Adjust width",
                    }
                )
        manage_mock.assert_not_called()
        vault_mock.assert_not_called()
        self.assertTrue(demo_opts["demo"])
        self.assertFalse(demo_opts["store_available"])
        self.assertEqual(demo_opts["default_provider"], "ollama")
        demo_by_id = {row["id"]: row for row in demo_opts["providers"]}
        self.assertEqual(demo_by_id["ollama"]["default_model"], "llama3.2:3b")
        self.assertFalse(demo_by_id["openai"]["saved"])
        self.assertFalse(demo_by_id["openai"]["ready"])
        self.assertTrue(demo_profile["ai"]["demo"])
        self.assertEqual(demo_profile["ai"]["saved_providers"], [])

        # Confirming a pre-existing remote challenge after switching to demo also fails closed.
        demo_session.agent_challenges["ch-demo"] = {
            "provider": "openai",
            "model": "gpt-5-mini",
            "remote": True,
            "provider_name": "OpenAI",
            "payload": {"model": "gpt-5-mini", "input": "hi", "store": False, "stream": False},
            "project_key": None,
            "digest": None,
        }
        with (
            patch.object(agent, "run_remote") as remote_mock,
            self.assertRaisesRegex(ValueError, "without --demo"),
        ):
            demo_session.dispatch(
                {"op": "agent", "action": "confirm", "challenge": "ch-demo"}
            )
        remote_mock.assert_not_called()

    def test_agent_prepare_offline_home_and_design_and_chat_preserved(self):
        # Home mode starter request
        with patch.object(adapt, "profile", return_value=_sample_profile()):
            home_res = self.dispatch(
                op="agent",
                action="prepare",
                provider="offline",
                message="design an M6 mounting plate",
            )
        self.assertEqual(home_res["provider"], "offline")
        self.assertEqual(home_res["provider_name"], "Offline commands")
        self.assertIsNone(home_res["model"])
        self.assertFalse(home_res["remote"])
        self.assertFalse(home_res["local"])
        self.assertEqual(
            home_res["create_project"],
            {
                "kind": "part",
                "name": "m6-mounting-plate",
                "part": "plate",
                "fastener": "M6",
            },
        )
        self.assertFalse((self.session.projects / "m6-mounting-plate").exists())

        # Home mode capability query passes station profile cleanly and falls back if profile fails
        with patch.object(adapt, "profile", return_value=_sample_profile()):
            cap_res = self.dispatch(
                op="agent",
                action="prepare",
                provider="offline",
                message="what can this computer do?",
            )
        self.assertEqual(cap_res["next_tab"], "fleet")
        self.assertIn("Linux x86_64", cap_res["reply"])

        with patch.object(adapt, "profile", side_effect=RuntimeError("ignored")):
            fallback_res = self.dispatch(
                op="agent",
                action="prepare",
                provider="offline",
                message="help",
            )
        self.assertIn("Studio Home", fallback_res["reply"])

        # Design mode multi-parameter edit & machine recommend
        before_toml = (self.plate_dir / "design.toml").read_bytes()
        with patch.object(adapt, "profile", return_value=_sample_profile()):
            edit_res = self.dispatch(
                op="agent",
                action="prepare",
                provider="offline",
                message="set width to 90 and thickness to 8",
                **_scope(self.plate),
            )
        self.assertEqual(
            edit_res["changes"],
            {"dimensions.width_mm": "90", "dimensions.height_mm": "8"},
        )
        self.assertEqual((self.plate_dir / "design.toml").read_bytes(), before_toml)

        with patch("workshop.capabilities.read") as cap_read:
            cap_read.return_value = {
                "status": "ready",
                "max_jobs": 2,
                "reasons": ["Use CPU mode."],
                "next_steps": [],
            }
            mach_res = self.dispatch(
                op="agent",
                action="prepare",
                provider="offline",
                message="machine recommend render",
                skills=["machine"],
                **_scope(self.plate),
            )
        self.assertTrue(mach_res["local"])
        self.assertIn("Use CPU mode", mach_res["reply"])

        # Legacy op == "chat" stays untouched and functional
        legacy_chat = self.dispatch(
            op="chat", message="set width to 84", **_scope(self.plate)
        )
        self.assertEqual(legacy_chat["changes"], {"dimensions.width_mm": "84"})

        # Validation failures on offline prepare
        for bad in (
            {"provider": "offline", "message": "help", "digest": self.plate["digest"]},
            {"provider": "offline", "message": "help", "model": "gpt-5-mini"},
            {"provider": "offline", "message": "help", "review": "yes"},
            {"provider": "offline", "message": "help", "skills": ["nonexistent"]},
            {"provider": "offline", "message": "help", "skills": {"parts": "x"}},
            {"provider": "offline", "message": "   "},
            {"provider": "unknown", "message": "help"},
            {"provider": "offline", "message": "help", "extra": True},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.dispatch(op="agent", action="prepare", **bad)

    def test_remote_and_ollama_prepare_confirm_cancel_consent_and_review_bypass(self):
        self.session.model = "llama3.2:3b"
        with (
            patch.object(adapt, "profile", return_value=_sample_profile()),
            patch.object(agent, "run_remote") as remote_mock,
            patch.object(agent, "run_ollama") as ollama_mock,
        ):
            # 1. Remote prepare creates challenge with default model & does not execute yet
            prep = self.dispatch(
                op="agent",
                action="prepare",
                provider="openai",
                model="",
                message="Adjust width to 92",
                history=[{"role": "user", "content": "Looking at plate-one"}],
                skills=["parts", "review"],
                **_scope(self.plate),
            )
            remote_mock.assert_not_called()
            ollama_mock.assert_not_called()
            self.assertEqual(prep["provider"], "openai")
            self.assertEqual(prep["provider_name"], "OpenAI")
            self.assertEqual(prep["model"], agent.CHAT_MODELS["openai"][0])
            self.assertTrue(prep["remote"])
            self.assertIn("prompt_preview", prep)
            self.assertEqual(prep["context_summary"]["project"], "plate-one")

            # 2. Confirm with remember=True executes once and records project-scoped consent
            remote_mock.return_value = json.dumps(
                {
                    "reply": "Set width to 92 mm.",
                    "changes": {"dimensions.width_mm": 92},
                }
            )
            conf = self.dispatch(
                op="agent",
                action="confirm",
                challenge=prep["challenge"],
                remember=True,
                **_scope(self.plate),
            )
            remote_mock.assert_called_once()
            self.assertEqual(conf["provider"], "openai")
            self.assertEqual(conf["changes"], {"dimensions.width_mm": "92"})
            self.assertIn(("openai", "plate-one"), self.session.agent_consents)

            # Second confirm with same challenge fails as expired
            with self.assertRaisesRegex(ValueError, "expired"):
                self.dispatch(
                    op="agent", action="confirm", challenge=prep["challenge"]
                )

            # Options reports consented_providers
            with patch.object(keys, "manage", return_value={"store": "S", "providers": []}):
                opts = self.dispatch(op="agent", action="options")
            self.assertEqual(opts["consented_providers"], ["openai"])

            # 3. Next prepare on same project executes directly without a challenge
            remote_mock.reset_mock()
            remote_mock.return_value = json.dumps(
                {"reply": "Set depth to 55 mm.", "changes": {"dimensions.depth_mm": 55}}
            )
            direct = self.dispatch(
                op="agent",
                action="prepare",
                provider="openai",
                message="Set depth to 55",
                **_scope(self.plate),
            )
            remote_mock.assert_called_once()
            self.assertNotIn("challenge", direct)
            self.assertEqual(direct["changes"], {"dimensions.depth_mm": "55"})

            # 4. review=True bypasses remembered consent and returns a challenge
            remote_mock.reset_mock()
            reviewed = self.dispatch(
                op="agent",
                action="prepare",
                provider="openai",
                message="Review width change",
                review=True,
                **_scope(self.plate),
            )
            remote_mock.assert_not_called()
            self.assertIn("challenge", reviewed)

            # Cancel invalidates challenge
            cancelled = self.dispatch(
                op="agent", action="cancel", challenge=reviewed["challenge"]
            )
            self.assertEqual(cancelled, {"cancelled": True})
            with self.assertRaisesRegex(ValueError, "expired"):
                self.dispatch(
                    op="agent", action="confirm", challenge=reviewed["challenge"]
                )

            # 5. Different project (or Home mode) does NOT reuse plate-one consent
            other_prep = self.dispatch(
                op="agent",
                action="prepare",
                provider="openai",
                message="Adjust spacer",
                **_scope(self.other),
            )
            self.assertIn("challenge", other_prep)
            home_prep = self.dispatch(
                op="agent",
                action="prepare",
                provider="openai",
                message="Design an enclosure",
            )
            self.assertIn("challenge", home_prep)
            remote_mock.assert_not_called()

            # 6. Local Ollama uses Session.model default and executes via run_ollama
            ollama_prep = self.dispatch(
                op="agent",
                action="prepare",
                provider="ollama",
                message="Create a 3D bracket",
            )
            self.assertFalse(ollama_prep["remote"])
            self.assertEqual(ollama_prep["model"], "llama3.2:3b")
            ollama_mock.return_value = json.dumps(
                {
                    "reply": "Prepared custom bracket.",
                    "create_project": {"kind": "custom", "name": "servo-bracket"},
                    "next_tab": "home",
                }
            )
            ollama_conf = self.dispatch(
                op="agent", action="confirm", challenge=ollama_prep["challenge"]
            )
            ollama_mock.assert_called_once_with(
                "llama3.2:3b",
                ollama_mock.call_args.args[1],
            )
            remote_mock.assert_not_called()
            self.assertEqual(
                ollama_conf["create_project"],
                {"kind": "custom", "name": "servo-bracket"},
            )
            self.assertEqual(ollama_conf["next_tab"], "home")

    def test_challenge_eviction_stale_digest_and_workspace_guards(self):
        with (
            patch.object(adapt, "profile", return_value=_sample_profile()),
            patch.object(agent, "run_remote") as remote_mock,
        ):
            # Cap challenges to 8 entries, evicting oldest
            issued = []
            for i in range(9):
                res = self.dispatch(
                    op="agent",
                    action="prepare",
                    provider="openai",
                    message=f"Home question {i}",
                )
                issued.append(res["challenge"])
            self.assertEqual(len(self.session.agent_challenges), 8)
            self.assertNotIn(issued[0], self.session.agent_challenges)
            with self.assertRaisesRegex(ValueError, "expired"):
                self.dispatch(op="agent", action="confirm", challenge=issued[0])
            # Cross-context identity mismatch on Home-mode challenge rejected
            with self.assertRaisesRegex(ValueError, "changed"):
                self.dispatch(
                    op="agent",
                    action="confirm",
                    challenge=issued[1],
                    name="plate-one",
                )
            remote_mock.assert_not_called()

            # Stale digest at prepare time rejected
            with self.assertRaisesRegex(ValueError, "Refresh"):
                self.dispatch(
                    op="agent",
                    action="prepare",
                    provider="openai",
                    message="Width?",
                    **(_scope(self.plate) | {"digest": "0" * 64}),
                )

            # Prepare with valid digest, then mutate project before confirm -> rejected
            prep = self.dispatch(
                op="agent",
                action="prepare",
                provider="openai",
                message="Width?",
                **_scope(self.plate),
            )
            # Rebuild plate with a changed design.toml so digest changes cleanly
            source = self.plate_dir / "design.toml"
            source.write_bytes(
                source.read_bytes().replace(b"width_mm = 80", b"width_mm = 82")
            )
            projects.build(self.plate_dir, self.session.config)
            with self.assertRaisesRegex(ValueError, "changed"):
                self.dispatch(
                    op="agent",
                    action="confirm",
                    challenge=prep["challenge"],
                    remember=True,
                )
            remote_mock.assert_not_called()
            self.assertNotIn(("openai", "plate-one"), self.session.agent_consents)

            # Mismatched name or digest in confirm body rejected
            fresh_plate = projects.describe(self.plate_dir)
            prep2 = self.dispatch(
                op="agent",
                action="prepare",
                provider="openai",
                message="Width?",
                **_scope(fresh_plate),
            )
            with self.assertRaisesRegex(ValueError, "changed"):
                self.dispatch(
                    op="agent",
                    action="confirm",
                    challenge=prep2["challenge"],
                    name="spacer-two",
                )
            prep3 = self.dispatch(
                op="agent",
                action="prepare",
                provider="openai",
                message="Width?",
                **_scope(fresh_plate),
            )
            with self.assertRaisesRegex(ValueError, "changed"):
                self.dispatch(
                    op="agent",
                    action="confirm",
                    challenge=prep3["challenge"],
                    digest="0" * 64,
                )
            remote_mock.assert_not_called()

            # Workspace switch before confirm rejected
            prep4 = self.dispatch(
                op="agent",
                action="prepare",
                provider="openai",
                message="Width?",
                **_scope(fresh_plate),
            )
            with (
                patch.object(core, "data_root", return_value=self.home / "other"),
                self.assertRaisesRegex(ValueError, "Workspace changed"),
            ):
                self.dispatch(
                    op="agent", action="confirm", challenge=prep4["challenge"]
                )
            remote_mock.assert_not_called()

    def test_authenticated_http_round_trip(self):
        with (
            patch.object(adapt, "profile", return_value=_sample_profile()),
            patch.object(
                keys,
                "manage",
                return_value={"store": "Test store", "providers": []},
            ),
            Server(self.session) as server,
        ):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def post(payload, token=self.session.secret):
                    with closing(HTTPConnection(server.host, timeout=10)) as conn:
                        conn.request(
                            "POST",
                            "/api",
                            json.dumps(payload),
                            headers={
                                "Authorization": "Bearer " + token,
                                "Origin": "http://" + server.host,
                                "Content-Type": "application/json",
                            },
                        )
                        res = conn.getresponse()
                        return res.status, res.getheader("Cache-Control"), json.loads(res.read())

                status, _, _ = post({"op": "station-profile"}, token="wrong")
                self.assertEqual(status, 403)

                status, cache, profile = post({"op": "station-profile"})
                self.assertEqual(status, 200)
                self.assertEqual(cache, "no-store")
                self.assertEqual(profile["summary_text"], _sample_profile()["summary_text"])

                status, _, opts = post({"op": "agent", "action": "options"})
                self.assertEqual(status, 200)
                self.assertIn("providers", opts)

                status, _, off = post(
                    {
                        "op": "agent",
                        "action": "prepare",
                        "provider": "offline",
                        "message": "set width to 86",
                        **_scope(self.plate),
                    }
                )
                self.assertEqual(status, 200)
                self.assertEqual(off["changes"], {"dimensions.width_mm": "86"})
            finally:
                server.shutdown()
                thread.join(5)


class CliStatusAndStartTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cli studio ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "checkout"
        self.root.mkdir()
        (self.root / "pyproject.toml").write_text(
            '[project]\nname = "cad-workshop"\nversion = "0.0.0"\n', encoding="utf8"
        )
        self.enterContext(patch.object(core, "ROOT", self.root))
        self.enterContext(
            patch.object(machine, "SETTINGS", self.root / ".cad/machine.json")
        )
        self.enterContext(patch.object(os, "environ", os.environ.copy()))

    def _run_main(self, *argv):
        out = StringIO()
        with patch.object(sys, "argv", ["cad", *argv]), redirect_stdout(out):
            rc = __main__.main()
        return rc, out.getvalue()

    def test_status_never_creates_files_and_formats_json_and_text_without_paths(self):
        # Empty checkout: no .cad/, no projects/
        with patch.object(adapt, "profile", return_value=_sample_profile()):
            rc, raw_json = self._run_main("status", "--json")
        self.assertEqual(rc, 0)
        self.assertFalse((self.root / ".cad").exists())
        self.assertFalse((self.root / "projects").exists())
        doc = json.loads(raw_json)
        self.assertEqual(set(doc), {"workspace", "projects_count", "skills_count", "profile"})
        self.assertEqual(doc["workspace"], {"ok": True, "mode": "local"})
        self.assertEqual(doc["projects_count"], 0)
        self.assertEqual(doc["skills_count"], 0)
        self.assertNotIn(str(self.root), raw_json)
        self.assertNotIn("path", doc["workspace"])
        privacy.verify_text(raw_json.encode("utf8"))

        # Personal selected workspace with real projects and skills
        (self.root / "templates").mkdir()
        (self.root / "templates/part.md").write_text("brief\n", encoding="utf8")
        personal = workspace.init(self.root, self.base / "cad-workshop-personal")
        core.new_project("part", "alpha-plate", personal / "projects", part="plate")
        core.new_project("part", "beta-spacer", personal / "projects", part="spacer")
        skill_dir = self.root / ".agents/skills/workshop-sample"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: workshop-sample\ndescription: Sample skill.\n---\n\nBody.\n",
            encoding="utf8",
        )
        with patch.object(adapt, "profile", return_value=_sample_profile()):
            rc_json, out_json = self._run_main("status", "--json")
            rc_txt, out_txt = self._run_main("status")
        self.assertEqual(rc_json, 0)
        self.assertEqual(rc_txt, 0)
        parsed = json.loads(out_json)
        self.assertEqual(parsed["workspace"], {"ok": True, "mode": "selected"})
        self.assertEqual(parsed["projects_count"], 2)
        self.assertEqual(parsed["skills_count"], 1)
        for text in (out_json, out_txt):
            self.assertNotIn(str(self.root), text)
            self.assertNotIn(str(personal), text)
            self.assertNotIn(str(Path.home()), text)
            privacy.verify_text(text.encode("utf8"))
        self.assertIn("CAD Workshop Status", out_txt)
        self.assertIn("selected · 2 projects · 1 skill", out_txt)

    def test_start_parses_options_prints_summary_and_forwards_to_app_run(self):
        fake_prof = _sample_profile(demo=False)
        with (
            patch.object(adapt, "profile", return_value=fake_prof) as prof_mock,
            patch.object(__main__.app, "run", return_value=0) as run_mock,
        ):
            rc, out = self._run_main("start")
        self.assertEqual(rc, 0)
        prof_mock.assert_called_once_with(demo=False)
        self.assertIn(fake_prof["summary_text"], out)
        self.assertNotIn(str(self.root), out)
        forwarded = run_mock.call_args.args[0]
        self.assertFalse(forwarded.demo)
        self.assertIsNone(forwarded.project)
        self.assertEqual(forwarded.port, 0)
        self.assertIsNone(forwarded.model)
        self.assertTrue(forwarded.open)

        demo_prof = _sample_profile(demo=True)
        with (
            patch.object(adapt, "profile", return_value=demo_prof) as prof_mock,
            patch.object(__main__.app, "run", return_value=0) as run_mock,
        ):
            rc, out = self._run_main(
                "start",
                "--demo",
                "--project",
                "mounting-plate",
                "--port",
                "8765",
                "--model",
                "qwen3:4b",
                "--no-open",
            )
        self.assertEqual(rc, 0)
        prof_mock.assert_called_once_with(demo=True)
        self.assertIn(demo_prof["summary_text"], out)
        forwarded = run_mock.call_args.args[0]
        self.assertTrue(forwarded.demo)
        self.assertEqual(forwarded.project, "mounting-plate")
        self.assertEqual(forwarded.port, 8765)
        self.assertEqual(forwarded.model, "qwen3:4b")
        self.assertFalse(forwarded.open)

    def test_root_help_includes_grouped_quick_start_epilog(self):
        out = StringIO()
        with (
            patch.object(sys, "argv", ["cad", "--help"]),
            redirect_stdout(out),
            self.assertRaises(SystemExit) as exit_info,
        ):
            __main__.main()
        self.assertEqual(exit_info.exception.code, 0)
        help_text = out.getvalue()
        for snippet in (
            "./cad start",
            "./cad start --demo",
            "./cad status",
            "./cad new",
            "./cad mcp --studio --config",
        ):
            self.assertIn(snippet, help_text)
