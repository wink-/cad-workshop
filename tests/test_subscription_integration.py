"""Integration tests for subscription AI engines across Studio (op=agent) and Zen Designer (op=designer)."""

import json
import shutil
import threading
import time
import types
from contextlib import ExitStack, closing
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import capabilities, core, machine, settings, wood
from workshop import app as app_mod
from workshop.app import Server, Session, projects
from workshop.intelligence import agent, designer

try:
    from workshop.intelligence import engines as _real_engines
except ImportError:  # pragma: no cover - pre-merge worktree fallback
    _real_engines = None


def _scope(info: dict) -> dict:
    return {
        k: info[k]
        for k in ("name", "sha", "revision", "digest", "intent_sha")
        if k in info
    }


def _sample_profile(*, demo: bool = False) -> dict:
    return {
        "station": {
            "os": "Linux",
            "arch": "x86_64",
            "cpu_cores": 8,
            "logical_cores": 16,
            "ram_total_mib": 16384,
            "ram_available_mib": 12288,
            "gpus": [],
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
                "summary": "Ready.",
                "command": "./cad doctor",
                "optional_install": None,
            }
        ],
        "ai": {"demo": bool(demo)},
        "limits": [],
    }


def _sample_engines(*, demo: bool = False) -> list[dict]:
    return [
        {
            "id": "offline",
            "name": "Offline commands",
            "category": "local",
            "auth_route": "Local",
            "installed": True,
            "ready": True,
            "remote": False,
            "version": None,
            "models": [],
            "default_model": "",
            "detail": "Deterministic local commands.",
            "setup_hint": "",
        },
        {
            "id": "opencode",
            "name": "OpenCode (ACP)",
            "category": "subscription",
            "auth_route": "Subscription",
            "installed": True,
            "ready": not demo,
            "remote": True,
            "version": "1.2.3",
            "models": ["openai/gpt-5-mini"],
            "default_model": "openai/gpt-5-mini",
            "detail": "OpenCode ACP ready." if not demo else "Disabled in --demo.",
            "setup_hint": "",
        },
        {
            "id": "codex",
            "name": "Codex (App Server)",
            "category": "subscription",
            "auth_route": "Subscription",
            "installed": True,
            "ready": not demo,
            "remote": True,
            "version": "0.19.0",
            "models": ["gpt-5.3-codex"],
            "default_model": "gpt-5.3-codex",
            "detail": "Codex ready." if not demo else "Disabled in --demo.",
            "setup_hint": "",
        },
    ]


class SubscriptionIntegrationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="sub int tpl ")
        cls.addClassCleanup(tmp.cleanup)
        cls._plate_tpl = fixtures.copy_built(
            Path(tmp.name).resolve() / "projects", "part", "plate-one", part="plate"
        )

    def setUp(self):
        tmp = TemporaryDirectory(prefix="sub int ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.object(core, "data_root", return_value=self.home))
        self.enterContext(
            patch.object(
                capabilities.adapt,
                "profile",
                side_effect=lambda demo=False: _sample_profile(demo=demo),
            )
        )

    def _start_server(self, *, demo: bool = False):
        session = Session(self.home, machine.defaults(), demo=demo)
        session.projects.mkdir(parents=True, exist_ok=True)
        plate_dir = shutil.copytree(self._plate_tpl, session.projects / "plate-one")
        plate = projects.describe(plate_dir)
        server = Server(session, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return session, server, plate

    def _post(self, server, session, payload: dict):
        with closing(HTTPConnection(server.host, timeout=15)) as conn:
            conn.request(
                "POST",
                "/api",
                json.dumps(payload).encode("utf-8"),
                {
                    "Content-Type": "application/json",
                    "Origin": "http://" + server.host,
                    "Authorization": "Bearer " + session.secret,
                },
            )
            res = conn.getresponse()
            return res.status, json.loads(res.read().decode("utf-8"))

    def _patch_engines(self, *, run_turn_fn, probe_fn=None):
        stack = ExitStack()
        discover = lambda *, demo=False, default_ollama=None, providers=None: _sample_engines(demo=demo)
        probe = probe_fn or (
            lambda engine_id, *, demo=False: {
                "engine": engine_id,
                "ok": True,
                "models": ["openai/gpt-5-mini"] if engine_id == "opencode" else ["gpt-5.3-codex"],
                "default_model": "openai/gpt-5-mini" if engine_id == "opencode" else "gpt-5.3-codex",
                "auth_route": "Subscription",
                "detail": "Connected.",
            }
        )
        if _real_engines is not None:
            stack.enter_context(patch.object(_real_engines, "run_engine_turn", side_effect=run_turn_fn))
            stack.enter_context(patch.object(_real_engines, "probe_engine_models", side_effect=probe))
            stack.enter_context(patch.object(_real_engines, "discover_engines", side_effect=discover))
        else:
            stub = types.SimpleNamespace(
                SUBSCRIPTION_ENGINES=("opencode", "codex"),
                TurnManager=app_mod._FallbackTurnManager,
                discover_engines=discover,
                probe_engine_models=probe,
                run_engine_turn=run_turn_fn,
            )
            stack.enter_context(patch.object(agent, "engines", stub))
            stack.enter_context(patch.object(designer, "engines", stub))
            stack.enter_context(patch.object(app_mod, "_engines", stub))
        return stack

    def _poll_until_done(self, server, session, *, op: str, turn_id: str, timeout: float = 5.0):
        cursor = 0
        collected_events = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            code, ev = self._post(
                server,
                session,
                {"op": op, "action": "events", "turn_id": turn_id, "cursor": cursor},
            )
            self.assertEqual(code, 200)
            collected_events.extend(ev["events"])
            cursor = ev["cursor"]
            if ev["status"] != "running":
                return ev, collected_events
            time.sleep(0.02)
        self.fail(f"Turn {turn_id} did not finish within {timeout}s")

    def test_agent_prepare_start_events_and_models(self):
        seen_calls = []

        def fake_turn(engine_id, prompt, *, model=None, on_delta=None, cancel_event=None, timeout=120.0):
            seen_calls.append({"engine": engine_id, "model": model, "prompt": prompt})
            part1 = '{"reply":"Increased width to 88 mm.",'
            part2 = '"changes":{"dimensions.width_mm":88}}'
            if on_delta:
                on_delta(part1)
                on_delta(part2)
            return {
                "text": part1 + part2,
                "model": model,
                "engine": engine_id,
                "cancelled": False,
                "usage": None,
            }

        with self._patch_engines(run_turn_fn=fake_turn):
            session, server, plate = self._start_server(demo=False)

            code, opts = self._post(server, session, {"op": "agent", "action": "options"})
            self.assertEqual(code, 200)
            self.assertEqual(
                [p["id"] for p in opts["providers"]],
                ["offline", "openai", "gemini", "anthropic", "openrouter", "ollama"],
            )
            engine_ids = [e["id"] for e in opts["engines"]]
            self.assertIn("opencode", engine_ids)
            self.assertIn("codex", engine_ids)

            code, models_res = self._post(
                server, session, {"op": "agent", "action": "models", "provider": "opencode"}
            )
            self.assertEqual(code, 200)
            self.assertTrue(models_res["ok"])
            self.assertEqual(models_res["engine"], "opencode")
            self.assertEqual(models_res["auth_route"], "Subscription")

            code, prep = self._post(
                server,
                session,
                {
                    "op": "agent",
                    "action": "prepare",
                    "provider": "opencode",
                    "model": "openai/gpt-5-mini",
                    "message": "Make it 8 mm wider",
                    **_scope(plate),
                },
            )
            self.assertEqual(code, 200)
            self.assertIn("challenge", prep)
            self.assertEqual(prep["provider"], "opencode")
            self.assertEqual(prep["model"], "openai/gpt-5-mini")
            self.assertTrue(prep["remote"])
            self.assertEqual(seen_calls, [])

            code, started = self._post(
                server,
                session,
                {
                    "op": "agent",
                    "action": "start",
                    "challenge": prep["challenge"],
                    "remember": False,
                    **_scope(plate),
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual(started["status"], "running")
            turn_id = started["turn_id"]

            # Consumed challenge cannot be reused
            code, reused = self._post(
                server,
                session,
                {"op": "agent", "action": "start", "challenge": prep["challenge"]},
            )
            self.assertEqual(code, 400)
            self.assertIn("expired", reused["error"])

            final_ev, all_events = self._poll_until_done(
                server, session, op="agent", turn_id=turn_id
            )
            self.assertEqual(final_ev["status"], "done")
            self.assertTrue(any(e["type"] == "delta" for e in all_events))
            result = final_ev["result"]
            self.assertEqual(result["provider"], "opencode")
            self.assertEqual(result["reply"], "Increased width to 88 mm.")
            self.assertEqual(result["changes"], {"dimensions.width_mm": "88"})
            self.assertEqual(len(seen_calls), 1)
            self.assertIn("plate-one", seen_calls[0]["prompt"])

    def test_design_joinery_chat_previews_before_explicit_save(self):
        from tests.test_joinery_chat import PLAN, SOURCE
        from workshop.app import studio_capture as capture

        browser = capture.find_browser()
        if not browser:
            self.skipTest("No Chrome or Edge installed")
        calls = []

        def reply(engine, prompt, *, model=None, **kwargs):
            calls.append(prompt)
            return {"text": json.dumps({"reply": "Check spacing.", "joinery": PLAN}),
                    "model": model, "cancelled": False}

        self.enterContext(self._patch_engines(run_turn_fn=reply))
        session, server, _ = self._start_server()
        folder = session.projects / "frame"
        (folder / "out").mkdir(parents=True)
        (folder / "src").mkdir()
        source = folder / "design.toml"
        source.write_bytes(SOURCE)
        wood.build(folder)
        settings.update({"ai_roles.studio_cad": {"engine": "codex", "model": "gpt-5.3-codex"}}, root=self.home)
        profile = self.home / "browser"
        profile.mkdir()
        _, bootstrap, proc, c, _ = capture._open_cdp_session(self.home / "demo", profile, browser)
        self.addCleanup(capture._close_cdp_session, bootstrap, proc, c)
        c.send("Page.navigate", {"url": f"http://{server.host}/?tab=design&project=frame#{session.secret}"})
        c.wait_for("document.querySelector('#designProvider')?.value === 'codex'", timeout=30)
        c.evaluate("""(() => {
          document.querySelector('#question').value = 'Change the pocket holes and screw the cap to the end.';
          document.querySelector('#ask').requestSubmit();
        })()""")
        c.wait_for("!!document.querySelector('dialog[open] #sendAgent')")
        self.assertFalse(calls)
        c.evaluate("document.querySelector('#sendAgent').click()")
        c.wait_for("!!document.querySelector('#sourceDrawer[open] #sourceSaveBtn:enabled')", timeout=45)
        self.assertIn('"joinery"', calls[0])
        self.assertIn('[[screw_joints]]', c.evaluate("document.querySelector('#sourceEditor').value"))
        self.assertEqual(source.read_bytes(), SOURCE)
        c.evaluate("document.querySelector('#sourceSaveBtn').click()")
        c.wait_for("!!document.querySelector('#sourceDrawer:not([open])')", timeout=45)
        self.assertIn(b"[[screw_joints]]", source.read_bytes())
        self.assertFalse(c.exceptions)
        self.assertFalse(c.http_errors)

    def test_packet_direct_open_resolves_codex_and_reviews_piece_context(self):
        """A slow station probe must not strand the piece chat on Offline."""
        from workshop.app import studio_capture as capture

        browser = capture.find_browser()
        if not browser:
            self.skipTest("No Chrome or Edge installed")
        calls = []

        def reply(engine, prompt, *, model=None, **kwargs):
            calls.append((engine, model, prompt))
            return {"text": '{"reply":"Three bores."}', "model": model, "cancelled": False}

        self.enterContext(self._patch_engines(run_turn_fn=reply))
        session, server, _ = self._start_server()
        fixtures.copy_built(session.projects, "wood", "pins", family="dowel")
        settings.update({"ai_roles.studio_cad": {"engine": "codex", "model": "gpt-5.3-codex"}}, root=self.home)
        # Start an empty browser profile, then use the synthetic personal server
        # so the demo's subscription restrictions stay in effect.
        profile = self.home / "browser"
        profile.mkdir()
        _, bootstrap, proc, client, _ = capture._open_cdp_session(self.home / "demo", profile, browser)
        self.addCleanup(capture._close_cdp_session, bootstrap, proc, client)
        release = threading.Event()
        self.addCleanup(release.set)

        def delayed_profile(query):
            release.wait(30)
            return _sample_profile()

        self.enterContext(patch.object(session, "dispatch_station_profile", delayed_profile))
        client.send("Page.navigate", {"url": f"http://{server.host}/?tab=packet&project=pins#{session.secret}"})
        client.wait_for("document.querySelector('#pieceProvider')?.value === 'codex'", timeout=15)
        release.set()
        js = client.evaluate
        self.assertEqual(js("document.querySelector('#pieceModel').value"), "gpt-5.3-codex")
        self.assertIn("Page 1", js("document.querySelector('[data-transfer]').textContent"))
        js("""(() => {
          const input = document.querySelector('.ga-ask form input');
          input.value = 'How many bores?';
          input.form.requestSubmit();
        })()""")
        client.wait_for("!!document.querySelector('dialog[open] #sendAgent')")
        self.assertEqual(calls, [])
        self.assertIn("Selected piece", js("document.querySelector('.editPrompt').textContent"))
        js("document.querySelector('#sendAgent').click()")
        client.wait_for("!document.querySelector('.ga-ask form input').disabled")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:2], ("codex", "gpt-5.3-codex"))
        self.assertIn("dowel-bore", calls[0][2])
        self.assertEqual(js("document.querySelector('[data-thread] .user').textContent"), "How many bores?")
        self.assertIn("Three bores.", js("document.querySelector('[data-thread]').textContent"))
        client.send("Page.navigate", {"url": f"http://{server.host}/?tab=zen&project=pins"})
        client.wait_for("!!document.querySelector('#zenProjectChat')")
        js("document.querySelector('#zenProjectChat').click()")
        client.wait_for("document.querySelector('#designProvider')?.value === 'codex'")
        self.assertFalse(client.http_errors)
        self.assertFalse(client.exceptions)

    def test_blueprint_chat_and_manual_revision_keep_their_own_dimensions(self):
        from PIL import Image
        from workshop.app import studio_capture as capture

        browser = capture.find_browser()
        if not browser:
            self.skipTest("No Chrome or Edge installed")
        calls = []

        def reply(engine, prompt, *, model=None, image_png=None, **kwargs):
            calls.append((engine, bool(image_png)))
            if image_png:
                result = {
                    "domain": "wood", "units": "mm",
                    "spec_fields": {"family": "kitchen", "rows": 2, "case_doors": 1,
                                    "hinge_side": "left", "wall_case": True},
                    "dimensions": [{"key": k, "value_mm": v, "provenance": "measured"}
                                   for k, v in (("width_mm", 720), ("depth_mm", 340),
                                                ("height_mm", 810), ("thickness_mm", 18), ("back_mm", 6))],
                }
            else:
                result = {"reply": "Revised.", "spec_patch": {"width_mm": 760, "hinge_side": "right"}}
            return {"text": json.dumps(result), "model": model, "cancelled": False}

        self.enterContext(self._patch_engines(run_turn_fn=reply))
        session, server, _ = self._start_server()
        role = {"engine": "codex", "model": "gpt-5.3-codex"}
        settings.update({"ai_roles.design_vision": role, "ai_roles.design_chat": role,
                         "units.display_units": "in", "designer.auto_connect": True}, root=self.home)
        image = self.home / "drawing.png"
        Image.new("RGB", (100, 100), "white").save(image)
        profile = self.home / "browser"
        profile.mkdir()
        _, bootstrap, proc, client, _ = capture._open_cdp_session(self.home / "demo", profile, browser)
        self.addCleanup(capture._close_cdp_session, bootstrap, proc, client)
        js, wait = client.evaluate, client.wait_for
        client.send("Page.navigate", {"url": f"http://{server.host}/?tab=zen#{session.secret}"})
        wait("!!document.querySelector('#zenSwitch')")
        js("""(() => {
          const select = document.querySelector('#zenSwitch');
          select.value = '';
          select.dispatchEvent(new Event('change', {bubbles:true}));
        })()""")
        wait("!!document.querySelector('#zenProjectName') && !!document.querySelector('#zenFileInput')")
        doc = client.send("DOM.getDocument", {"depth": 0})
        node = client.send("DOM.querySelector", {"nodeId": doc["root"]["nodeId"], "selector": "#zenFileInput"})
        client.send("DOM.setFileInputFiles", {"nodeId": node["nodeId"], "files": [str(image)]})
        wait("document.querySelector('#zenVisionChoice')?.title.includes('Codex')")
        self.assertFalse(calls)
        for index, message in enumerate(("Model this cabinet.", "Right hinge, 760 mm wide."), 1):
            js("""(() => {
              const field = document.querySelector('#zenChatInput');
              field.value = """ + json.dumps(message) + """;
              field.dispatchEvent(new Event('input', {bubbles:true}));
              field.form.requestSubmit();
            })()""")
            wait(f"document.querySelectorAll('.zenConceptCard').length === {index} && !!document.querySelector('#zenBuildPacket:enabled')", timeout=25)
        self.assertEqual(calls, [("codex", True), ("codex", False)])
        js("""(() => {
          document.querySelector('[data-dim-key="depth_mm"]').value = '14';
          document.querySelector('#zenApplyDimsBtn').click();
        })()""")
        wait("document.querySelectorAll('.zenConceptCard').length === 3", timeout=20)
        for i, side in enumerate(("left", "right", "right")):
            js(f"document.querySelectorAll('.zenConceptCard')[{i}].click()")
            self.assertIn(side, js("document.querySelector('#draftTry [data-motion]').innerText"))
            self.assertEqual(js("document.querySelector('.zenProvBadge').textContent"),
                             "Revised" if i else "Measured")
            self.assertTrue(js("!!document.querySelector('#zenToggleRefBtn')"))
            self.assertEqual(js("document.querySelector('[data-dim-key=depth_mm]').value"),
                             "14" if i == 2 else "13.386")

    def test_small_wood_project_keeps_chat_without_inventing_a_designer_spec(self):
        self.enterContext(self._patch_engines(run_turn_fn=lambda *args, **kwargs: self.fail("Unexpected turn")))
        session, server, _ = self._start_server()
        project = fixtures.copy_built(session.projects, "wood", "pins", family="dowel")
        with self.assertRaises(ValueError):
            designer.spec_from_project(project)
        code, result = self._post(server, session, {"op": "designer", "action": "status", "name": "pins"})
        self.assertEqual(code, 200)
        self.assertIsNone(result["spec"])
        self.assertTrue(result["project"]["digest"])
        self.assertIn("codex", [e["id"] for e in result["engines"]])

    def test_agent_interrupt_and_nonblocking_while_session_lock_busy(self):
        entered = threading.Event()
        release = threading.Event()

        def blocking_turn(engine_id, prompt, *, model=None, on_delta=None, cancel_event=None, timeout=120.0):
            entered.set()
            if on_delta:
                on_delta("Working...")
            while not cancel_event.is_set():
                if release.wait(0.05):
                    break
            return {
                "text": "Working...",
                "model": model,
                "engine": engine_id,
                "cancelled": bool(cancel_event.is_set()),
                "usage": None,
            }

        with self._patch_engines(run_turn_fn=blocking_turn):
            session, server, plate = self._start_server(demo=False)
            code, prep = self._post(
                server,
                session,
                {
                    "op": "agent",
                    "action": "prepare",
                    "provider": "codex",
                    "model": "gpt-5.3-codex",
                    "message": "Check hole spacing",
                    **_scope(plate),
                },
            )
            self.assertEqual(code, 200)
            code, started = self._post(
                server,
                session,
                {"op": "agent", "action": "start", "challenge": prep["challenge"], **_scope(plate)},
            )
            self.assertEqual(code, 200)
            turn_id = started["turn_id"]
            self.assertTrue(entered.wait(timeout=3.0))

            # Even while session.lock is held by another caller, events + interrupt MUST not deadlock.
            with session.lock:
                t0 = time.monotonic()
                code, ev = self._post(
                    server,
                    session,
                    {"op": "agent", "action": "events", "turn_id": turn_id, "cursor": 0},
                )
                self.assertEqual(code, 200)
                self.assertEqual(ev["status"], "running")

                code, intr = self._post(
                    server,
                    session,
                    {"op": "agent", "action": "interrupt", "turn_id": turn_id},
                )
                self.assertEqual(code, 200)
                self.assertTrue(intr["interrupted"])
                self.assertLess(time.monotonic() - t0, 2.0)

            final_ev, _ = self._poll_until_done(server, session, op="agent", turn_id=turn_id)
            self.assertEqual(final_ev["status"], "cancelled")

    def test_designer_llm_spec_patch_4x2_blue_tote_shelf_and_promote(self):
        def fake_turn(engine_id, prompt, *, model=None, on_delta=None, cancel_event=None, timeout=120.0):
            payload = (
                "```json\n"
                + json.dumps(
                    {
                        "reply": "Updated to a blue 4x2 shelf for 27-gal totes.",
                        "spec_patch": {
                            "cols": 4,
                            "rows": 2,
                            "prop": "tote-27gal",
                            "appearance": {
                                "frame_color": "blue",
                                "panel_color": "blue",
                                "accent_color": "blue",
                                "finish": "painted-satin",
                                "sheen": "satin",
                            },
                        },
                    }
                )
                + "\n```"
            )
            if on_delta:
                on_delta(payload)
            return {
                "text": payload,
                "model": model or "gpt-5.3-codex",
                "engine": engine_id,
                "cancelled": False,
                "usage": None,
            }

        with self._patch_engines(run_turn_fn=fake_turn):
            session, server, _ = self._start_server(demo=False)

            code, st = self._post(server, session, {"op": "designer", "action": "status"})
            self.assertEqual(code, 200)
            self.assertIn("engines", st)
            self.assertTrue(any(e["id"] == "codex" and e["ready"] for e in st["engines"]))

            code, started = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "start_prompt",
                    "message": "Make a blue 4x2 shelf for 27-gal totes",
                    "spec": st["spec"],
                    "mode": "grounded3d",
                    "engine": "codex",
                    "engine_model": "gpt-5.3-codex",
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual(started["status"], "running")

            final_ev, _ = self._poll_until_done(
                server, session, op="designer", turn_id=started["turn_id"]
            )
            self.assertEqual(final_ev["status"], "done")
            res = final_ev["result"]
            spec = res["spec"]
            self.assertEqual((spec["cols"], spec["rows"]), (4, 2))
            self.assertEqual(spec["prop"], "tote-27gal")
            self.assertEqual(spec["appearance"]["frame_color"], "blue")
            self.assertEqual(res["preview_metrics"]["tote_count"], 8)
            self.assertGreater(len(res["preview_meshes"]), 5)

            # Promote validated spec to a real wood build -> 0 clashes across 8 tote slots
            code, prom = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "promote",
                    "spec": spec,
                    "concepts": [res["concept"]],
                },
            )
            self.assertEqual(code, 200)
            proj = prom["project"]
            self.assertEqual(proj["status"], "Current")
            self.assertTrue(prom["fff"]["overall_ok"])
            proj_dir = self.home / "projects" / proj["name"]
            _, val_report = wood.validate(proj_dir)
            self.assertEqual(val_report["checks"]["clashes"], 0)
            self.assertEqual(val_report["checks"]["keepout_clashes"], 0)
            self.assertEqual(val_report["checks"]["keepouts"], 8)

    def test_designer_invalid_spec_patch_falls_back_safely_and_supports_interrupt(self):
        # 1. Invalid patch (cols out of range + non-dict patch) falls back to current_spec with warning
        with self._patch_engines(
            run_turn_fn=lambda *a, **kw: {
                "text": json.dumps(
                    {
                        "reply": "Trying out of range grid.",
                        "spec_patch": {"cols": 99, "rows": 2, "unknown_key": 1},
                    }
                ),
                "model": "gpt-5.3-codex",
                "engine": "codex",
                "cancelled": False,
                "usage": None,
            }
        ):
            base = designer.default_spec()
            out = designer.interpret_with_engine(
                "Make it 99 wide", base, engine="codex", model="gpt-5.3-codex", demo=False
            )
            self.assertEqual((out["spec"]["cols"], out["spec"]["rows"]), (3, 3))
            self.assertTrue(any("Ignored" in w for w in out["warnings"]))

        # 2. Designer start_prompt + interrupt + server_close cleanup
        entered = threading.Event()
        cancel_seen = threading.Event()

        def slow_turn(engine_id, prompt, *, model=None, on_delta=None, cancel_event=None, timeout=120.0):
            entered.set()
            while not cancel_event.is_set():
                time.sleep(0.02)
            cancel_seen.set()
            return {"text": "", "model": model, "engine": engine_id, "cancelled": True, "usage": None}

        with self._patch_engines(run_turn_fn=slow_turn):
            session, server, _ = self._start_server(demo=False)
            code, started = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "start_prompt",
                    "message": "2x2 oak shelf",
                    "engine": "opencode",
                },
            )
            self.assertEqual(code, 200)
            self.assertTrue(entered.wait(timeout=3.0))
            code, intr = self._post(
                server,
                session,
                {"op": "designer", "action": "interrupt", "turn_id": started["turn_id"]},
            )
            self.assertEqual(code, 200)
            self.assertTrue(intr["interrupted"])
            self.assertTrue(cancel_seen.wait(timeout=3.0))
            final_ev, _ = self._poll_until_done(
                server, session, op="designer", turn_id=started["turn_id"]
            )
            self.assertEqual(final_ev["status"], "cancelled")

            # Also verify server_close cancels any running turn
            entered.clear()
            cancel_seen.clear()
            code, started2 = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "start_prompt",
                    "message": "2x2 oak shelf",
                    "engine": "opencode",
                },
            )
            self.assertEqual(code, 200)
            self.assertTrue(entered.wait(timeout=3.0))
            server.shutdown()
            server.server_close()
            self.assertTrue(cancel_seen.wait(timeout=3.0))

    def test_demo_mode_blocks_subscription_and_cloud_engines_but_keeps_offline_working(self):
        called = []

        def fail_if_called(*args, **kwargs):
            called.append((args, kwargs))
            raise AssertionError("Subscription engine should never execute in --demo")

        with self._patch_engines(run_turn_fn=fail_if_called, probe_fn=fail_if_called):
            session, server, plate = self._start_server(demo=True)

            # op=agent models/prepare blocked in demo
            for engine_id in ("opencode", "codex"):
                code, err = self._post(
                    server, session, {"op": "agent", "action": "models", "provider": engine_id}
                )
                self.assertEqual(code, 400)
                self.assertIn("without --demo", err["error"])

                code, err2 = self._post(
                    server,
                    session,
                    {
                        "op": "agent",
                        "action": "prepare",
                        "provider": engine_id,
                        "message": "What is the width?",
                        **_scope(plate),
                    },
                )
                self.assertEqual(code, 400)
                self.assertIn("without --demo", err2["error"])

                # op=designer prompt & start_prompt blocked for subscription engines in demo
                for act in ("prompt", "start_prompt"):
                    code, derr = self._post(
                        server,
                        session,
                        {
                            "op": "designer",
                            "action": act,
                            "message": "Paint it blue",
                            "engine": engine_id,
                        },
                    )
                    self.assertEqual(code, 400)
                    self.assertIn("without --demo", derr["error"])

            # Cloud engine blocked in designer too
            code, cerr = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "start_prompt",
                    "message": "Paint it blue",
                    "engine": "openai",
                },
            )
            self.assertEqual(code, 400)
            self.assertIn("without --demo", cerr["error"])

            # Offline + grounded3d remain fully functional in demo
            code, off_agent = self._post(
                server,
                session,
                {
                    "op": "agent",
                    "action": "prepare",
                    "provider": "offline",
                    "message": "What are the dimensions?",
                    **_scope(plate),
                },
            )
            self.assertEqual(code, 200)
            self.assertIn("80", off_agent["reply"])

            code, off_des = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "prompt",
                    "message": "Make a blue 4x2 shelf for 27-gal totes",
                    "mode": "grounded3d",
                    "engine": "offline",
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual((off_des["spec"]["cols"], off_des["spec"]["rows"]), (4, 2))
            self.assertEqual(off_des["spec"]["appearance"]["frame_color"], "blue")
            self.assertEqual(called, [])

    def test_designer_mode_3d_alias_nonblocking_models_and_consented_async_prepare(self):
        seen_calls = []

        def fake_turn(engine_id, prompt, *, model=None, on_delta=None, cancel_event=None, timeout=120.0):
            seen_calls.append({"engine": engine_id, "model": model})
            reply = json.dumps({"reply": "Consented async reply."})
            if on_delta:
                on_delta(reply)
            return {"text": reply, "model": model, "engine": engine_id, "cancelled": False, "usage": None}

        with self._patch_engines(run_turn_fn=fake_turn):
            session, server, plate = self._start_server(demo=False)

            # 1. Designer prompt with mode='3d' normalizes cleanly to 'grounded3d'
            code, des = self._post(
                server,
                session,
                {
                    "op": "designer",
                    "action": "prompt",
                    "message": "Paint it blue",
                    "mode": "3d",
                    "engine": "offline",
                },
            )
            self.assertEqual(code, 200)
            self.assertEqual(des["spec"]["appearance"]["frame_color"], "blue")

            # 2. agent action='models' runs non-blockingly outside session.lock
            with session.lock:
                t0 = time.monotonic()
                code, models_res = self._post(
                    server, session, {"op": "agent", "action": "models", "provider": "opencode"}
                )
                self.assertEqual(code, 200)
                self.assertTrue(models_res["ok"])
                self.assertLess(time.monotonic() - t0, 2.0)

            # 3. Remember consent on first subscription turn, then second prepare returns async turn_id
            code, prep1 = self._post(
                server,
                session,
                {
                    "op": "agent",
                    "action": "prepare",
                    "provider": "codex",
                    "model": "gpt-5.3-codex",
                    "message": "First turn",
                    **_scope(plate),
                },
            )
            self.assertEqual(code, 200)
            code, start1 = self._post(
                server,
                session,
                {
                    "op": "agent",
                    "action": "start",
                    "challenge": prep1["challenge"],
                    "remember": True,
                    **_scope(plate),
                },
            )
            self.assertEqual(code, 200)
            ev1, _ = self._poll_until_done(server, session, op="agent", turn_id=start1["turn_id"])
            self.assertEqual(ev1["status"], "done")

            code, prep2 = self._post(
                server,
                session,
                {
                    "op": "agent",
                    "action": "prepare",
                    "provider": "codex",
                    "model": "gpt-5.3-codex",
                    "message": "Second consented turn",
                    **_scope(plate),
                },
            )
            self.assertEqual(code, 200)
            self.assertIn("turn_id", prep2)
            self.assertEqual(prep2["status"], "running")
            ev2, _ = self._poll_until_done(server, session, op="agent", turn_id=prep2["turn_id"])
            self.assertEqual(ev2["status"], "done")
            self.assertEqual(ev2["result"]["reply"], "Consented async reply.")
            self.assertEqual(len(seen_calls), 2)
