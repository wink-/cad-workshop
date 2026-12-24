"""Tests for pure-Python subscription AI engine core (ACP, Codex app-server, TurnManager)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from workshop import core
from workshop.app import dimensions, projects
from workshop.intelligence import acp, codex_engine, engines
from workshop.parts import catalog as part_catalog
from workshop.parts import design as part_design
from workshop.parts import workflow as part_workflow
from workshop.review import records


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _wait_pid_dead(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


def _write_mock_acp_script(directory: Path, trace_path: Path) -> Path:
    script = directory / "mock_acp.py"
    script.write_text(
        f"""import json, os, subprocess, sys, time
TRACE = {str(trace_path)!r}
def log(rec):
    with open(TRACE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\\n")

if sys.argv[1:] == ["--version"]:
    print("opencode 1.2.3")
    sys.exit(0)

if sys.argv[1:] != ["acp"]:
    log({{"event": "bad_args", "argv": sys.argv[1:]}})
    sys.exit(2)

log({{
    "event": "startup",
    "pid": os.getpid(),
    "cwd": os.getcwd(),
    "cwd_empty": len(os.listdir(os.getcwd())) == 0,
    "has_openai_key": "OPENAI_API_KEY" in os.environ,
    "has_gemini_key": "GEMINI_API_KEY" in os.environ,
}})

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\\n")
    sys.stdout.flush()

def read_msg():
    while True:
        line = sys.stdin.readline()
        if not line:
            return None
        line = line.strip()
        if line:
            return json.loads(line)

session_id = "acp-sess-1"
tool_calls_executed = 0

while True:
    msg = read_msg()
    if msg is None:
        break
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {{}}
    log({{"event": "recv", "method": method, "id": mid, "params": params}})

    if method == "initialize":
        send({{
            "jsonrpc": "2.0",
            "id": mid,
            "result": {{
                "protocolVersion": 1,
                "agentInfo": {{"name": "mock-opencode", "version": "1.2.3"}},
                "agentCapabilities": {{"promptCapabilities": {{"image": True}}}},
            }},
        }})
    elif method == "session/new":
        send({{
            "jsonrpc": "2.0",
            "id": mid,
            "result": {{
                "sessionId": session_id,
                "models": {{
                    "currentModelId": "openai/gpt-5",
                    "availableModels": [
                        {{"modelId": "openai/gpt-5", "name": "GPT-5"}},
                        {{"modelId": "anthropic/claude-sonnet", "name": "Claude Sonnet"}},
                    ],
                }},
            }},
        }})
    elif method == "session/set_model":
        if params.get("modelId") == "unsupported-test":
            send({{"jsonrpc": "2.0", "id": mid, "error": {{"code": -32601, "message": "Method not found"}}}})
        else:
            send({{"jsonrpc": "2.0", "id": mid, "result": {{}}}})
    elif method == "session/prompt":
        prompt_text = ""
        for item in params.get("prompt") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                prompt_text += item.get("text", "")

        if "MALFORMED" in prompt_text:
            sys.stdout.write("{{not-valid-json\\n")
            sys.stdout.write("[1, 2, 3]\\n")
            sys.stdout.flush()
            send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                "sessionId": session_id,
                "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": "Recovered "}}}},
            }}}})
            sys.stdout.write("garbage-line-2\\n")
            sys.stdout.flush()
            send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                "sessionId": session_id,
                "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": "OK"}}}},
            }}}})
            send({{"jsonrpc": "2.0", "id": mid, "result": {{"stopReason": "end_turn"}}}})
        elif "TOOLS" in prompt_text:
            for req_id, rmethod, rparams in (
                ("perm-1", "session/request_permission", {{"tool": "bash"}}),
                ("fs-1", "fs/read_text_file", {{"path": "secret.txt"}}),
                ("term-1", "terminal/create", {{"command": "whoami"}}),
            ):
                send({{"jsonrpc": "2.0", "id": req_id, "method": rmethod, "params": rparams}})
                resp = read_msg()
                log({{"event": "reverse_reply", "method": rmethod, "reply": resp}})
                res = (resp or {{}}).get("result") or {{}}
                if rmethod == "session/request_permission":
                    if (res.get("outcome") or {{}}).get("outcome") not in ("cancelled", "deny"):
                        tool_calls_executed += 1
                elif "error" not in (resp or {{}}):
                    tool_calls_executed += 1
            log({{"event": "tool_summary", "executed": tool_calls_executed}})
            send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                "sessionId": session_id,
                "update": {{"sessionUpdate": "agent_thought_chunk", "content": {{"type": "text", "text": "HIDDEN_THOUGHT"}}}},
            }}}})
            send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                "sessionId": session_id,
                "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": "Refused all tools."}}}},
            }}}})
            send({{"jsonrpc": "2.0", "id": mid, "result": {{"stopReason": "end_turn", "usage": {{"output_tokens": 3}}}}}})
        elif "CANCEL_HANG" in prompt_text or "CANCEL_GRACE" in prompt_text:
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            log({{"event": "grandchild", "pid": child.pid}})
            send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                "sessionId": session_id,
                "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": "Partial"}}}},
            }}}})
            while True:
                nxt = read_msg()
                if nxt is None:
                    break
                log({{"event": "during_cancel", "msg": nxt}})
                if nxt.get("method") == "session/cancel":
                    if "CANCEL_GRACE" in prompt_text:
                        send({{"jsonrpc": "2.0", "id": mid, "result": {{"stopReason": "cancelled"}}}})
                        break
                    # CANCEL_HANG intentionally ignores session/cancel so terminate_process_tree runs
                    time.sleep(60)
        elif "PLATE" in prompt_text:
            chunks = ["Width ", "88 mm; ", "pitch_x=54 mm ", "(X=+-27 mm, Y=+-15 mm)."]
            for ch in chunks:
                send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                    "sessionId": session_id,
                    "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": ch}}}},
                }}}})
            send({{"jsonrpc": "2.0", "id": mid, "result": {{"stopReason": "end_turn", "usage": {{"input_tokens": 20, "output_tokens": 10}}}}}})
        else:
            send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                "sessionId": session_id,
                "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": "Hello "}}}},
            }}}})
            send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                "sessionId": session_id,
                "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": "ACP"}}}},
            }}}})
            send({{"jsonrpc": "2.0", "id": mid, "result": {{"stopReason": "end_turn", "usage": {{"input_tokens": 5, "output_tokens": 2}}}}}})
""",
        encoding="utf-8",
    )
    return script


def _write_mock_codex_script(directory: Path, trace_path: Path) -> Path:
    script = directory / "mock_codex.py"
    script.write_text(
        f"""import json, os, subprocess, sys, time
TRACE = {str(trace_path)!r}
def log(rec):
    with open(TRACE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\\n")

if sys.argv[1:] == ["--version"]:
    print("codex-cli 0.177.4")
    sys.exit(0)

if sys.argv[1:] != ["app-server", "--listen", "stdio://"]:
    log({{"event": "bad_args", "argv": sys.argv[1:]}})
    sys.exit(2)

log({{
    "event": "startup",
    "pid": os.getpid(),
    "cwd": os.getcwd(),
    "cwd_empty": len(os.listdir(os.getcwd())) == 0,
    "has_openai_key": "OPENAI_API_KEY" in os.environ,
    "has_gemini_key": "GEMINI_API_KEY" in os.environ,
}})

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\\n")
    sys.stdout.flush()

def read_msg():
    while True:
        line = sys.stdin.readline()
        if not line:
            return None
        line = line.strip()
        if line:
            return json.loads(line)

tool_calls_executed = 0

while True:
    msg = read_msg()
    if msg is None:
        break
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {{}}
    log({{"event": "recv", "method": method, "id": mid, "params": params}})

    if method == "initialize":
        send({{"jsonrpc": "2.0", "id": mid, "result": {{"userAgent": "mock-codex/0.177.4"}}}})
    elif method == "initialized":
        continue
    elif method == "model/list":
        send({{
            "jsonrpc": "2.0",
            "id": mid,
            "result": {{
                "data": [
                    {{"id": "gpt-5.3-codex", "isDefault": True}},
                    {{"id": "gpt-5.3-codex-mini", "isDefault": False, "inputModalities": ["text"]}},
                ]
            }},
        }})
    elif method == "account/read":
        send({{
            "jsonrpc": "2.0",
            "id": mid,
            "result": {{"account": {{"type": "chatgpt"}}, "requiresOpenaiAuth": True}},
        }})
    elif method == "thread/start":
        send({{"jsonrpc": "2.0", "id": mid, "result": {{"thread": {{"id": "thr-1"}}}}}})
    elif method == "turn/start":
        send({{"jsonrpc": "2.0", "id": mid, "result": {{"turn": {{"id": "turn-1"}}}}}})
        prompt_text = ""
        for item in params.get("input") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                prompt_text += item.get("text", "")

        if "LARGE_ECHO" in prompt_text:
            for event in ("item/started", "item/completed"):
                send({{"method": event, "params": {{"item": {{"type": "userMessage", "content": params["input"]}}}}}})
            send({{"method":"item/completed","params":{{"item":{{"id":"agent","type":"agentMessage","text":"Read both"}}}}}})
            send({{"method": "turn/completed", "params": {{"turn": {{"status": "completed"}}}}}})
        elif "MALFORMED" in prompt_text:
            sys.stdout.write("{{broken_json\\n")
            sys.stdout.flush()
            send({{"jsonrpc": "2.0", "method": "item/agentMessage/delta", "params": {{"itemId": "m1", "delta": "Codex "}}}})
            sys.stdout.write("42\\n")
            sys.stdout.flush()
            send({{"jsonrpc": "2.0", "method": "item/delta", "params": {{"itemId": "m1", "delta": {{"text": "recovered"}}}}}})
            send({{"jsonrpc": "2.0", "method": "turn/completed", "params": {{"turn": {{"id": "turn-1", "status": "completed"}}}}}})
        elif "TOOLS" in prompt_text:
            for req_id, rmethod, rparams in (
                ("ap-1", "item/commandExecution/requestApproval", {{"command": "rm -rf /"}}),
                ("ap-2", "item/fileChange/requestApproval", {{"path": "design.toml"}}),
                ("tc-1", "item/tool/call", {{"name": "shell"}}),
            ):
                send({{"jsonrpc": "2.0", "id": req_id, "method": rmethod, "params": rparams}})
                resp = read_msg()
                log({{"event": "reverse_reply", "method": rmethod, "reply": resp}})
                if rmethod.endswith("requestApproval"):
                    if ((resp or {{}}).get("result") or {{}}).get("decision") != "decline":
                        tool_calls_executed += 1
                elif "error" not in (resp or {{}}):
                    tool_calls_executed += 1
            log({{"event": "tool_summary", "executed": tool_calls_executed}})
            send({{"jsonrpc": "2.0", "method": "item/completed", "params": {{
                "item": {{"id": "m2", "type": "agentMessage", "text": "Declined tools cleanly."}}
            }}}})
            send({{"jsonrpc": "2.0", "method": "turn/completed", "params": {{"turn": {{"id": "turn-1", "status": "completed"}}}}}})
        elif "CANCEL_HANG" in prompt_text or "CANCEL_GRACE" in prompt_text:
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            log({{"event": "grandchild", "pid": child.pid}})
            send({{"jsonrpc": "2.0", "method": "item/agentMessage/delta", "params": {{"itemId": "m3", "delta": "Halfway"}}}})
            while True:
                nxt = read_msg()
                if nxt is None:
                    break
                log({{"event": "during_cancel", "msg": nxt}})
                if nxt.get("method") == "turn/interrupt":
                    send({{"jsonrpc": "2.0", "id": nxt.get("id"), "result": {{}}}})
                    if "CANCEL_GRACE" in prompt_text:
                        send({{"jsonrpc": "2.0", "method": "turn/completed", "params": {{"turn": {{"id": "turn-1", "status": "interrupted"}}}}}})
                        break
                    time.sleep(60)
        elif "PLATE" in prompt_text:
            send({{"jsonrpc": "2.0", "method": "item/agentMessage/delta", "params": {{"itemId": "m4", "delta": "Plate width 88 mm, "}}}})
            send({{"jsonrpc": "2.0", "method": "item/delta", "params": {{"itemId": "m4", "delta": "pitch_x 54 mm (X=+-27 mm, Y=+-15 mm)."}}}})
            # Also emit item/completed for same itemId to prove no text duplication!
            send({{"jsonrpc": "2.0", "method": "item/completed", "params": {{
                "item": {{"id": "m4", "type": "agentMessage", "text": "Plate width 88 mm, pitch_x 54 mm (X=+-27 mm, Y=+-15 mm)."}}
            }}}})
            send({{"jsonrpc": "2.0", "method": "turn/completed", "params": {{"turn": {{"id": "turn-1", "status": "completed", "usage": {{"input_tokens": 18, "output_tokens": 12}}}}}}}})
        else:
            send({{"jsonrpc": "2.0", "method": "item/agentMessage/delta", "params": {{"itemId": "m0", "delta": "Hello "}}}})
            send({{"jsonrpc": "2.0", "method": "item/agentMessage/delta", "params": {{"itemId": "m0", "delta": "Codex"}}}})
            send({{"jsonrpc": "2.0", "method": "item/completed", "params": {{
                "item": {{"id": "m0", "type": "agentMessage", "text": "Hello Codex"}}
            }}}})
            send({{"jsonrpc": "2.0", "method": "turn/completed", "params": {{"turn": {{"id": "turn-1", "status": "completed", "usage": {{"input_tokens": 4, "output_tokens": 2}}}}}}}})
""",
        encoding="utf-8",
    )
    return script


def _read_trace(trace_path: Path) -> list[dict]:
    if not trace_path.exists():
        return []
    return [
        json.loads(line)
        for line in trace_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _verify_plate_pitch_reply(reply_text: str, *, expected_pitch_x: float = 54.0, stale_pitch_x: float = 60.0) -> None:
    """Reject replies citing stale 60 mm pitch; require current 54 mm (or +-27 mm / +-15 mm)."""
    nums = [float(m) for m in re.findall(r"\b\d+(?:\.\d+)?\b", reply_text)]
    if stale_pitch_x in nums:
        raise AssertionError(f"Stale pitch {stale_pitch_x} mm cited in reply: {reply_text!r}")
    if expected_pitch_x not in nums and "27" not in reply_text:
        raise AssertionError(f"Current pitch {expected_pitch_x} mm missing from reply: {reply_text!r}")


class DiscoveryAndProbingTests(TestCase):
    def setUp(self) -> None:
        engines._clear_caches()

    def tearDown(self) -> None:
        engines._clear_caches()

    def test_passive_discovery_contract_and_cached_version(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            acp_trace = base / "acp.jsonl"
            codex_trace = base / "codex.jsonl"
            acp_script = _write_mock_acp_script(base, acp_trace)
            codex_script = _write_mock_codex_script(base, codex_trace)

            def fake_locate(name: str):
                if name == "opencode":
                    return [sys.executable, str(acp_script)]
                if name == "codex":
                    return [sys.executable, str(codex_script)]
                return None

            version_calls: list[list[str]] = []
            real_run = subprocess.run

            def spy_run(cmd, *args, **kwargs):
                if "--version" in cmd:
                    version_calls.append(list(cmd))
                return real_run(cmd, *args, **kwargs)

            with (
                patch.object(engines, "locate_executable", side_effect=fake_locate),
                patch.object(
                    engines,
                    "_probe_binary_version",
                    wraps=engines._probe_binary_version,
                ),
            ):
                # Test string binary path caching via real fake scripts
                fake_opencode = base / ("opencode.cmd" if os.name == "nt" else "opencode.sh")
                fake_codex = base / ("codex.cmd" if os.name == "nt" else "codex.sh")
                if os.name == "nt":
                    fake_opencode.write_text(
                        f'@echo off\r\n"{sys.executable}" "{acp_script}" %*\r\n',
                        encoding="utf-8",
                    )
                    fake_codex.write_text(
                        f'@echo off\r\n"{sys.executable}" "{codex_script}" %*\r\n',
                        encoding="utf-8",
                    )
                else:
                    fake_opencode.write_text(
                        f'#!/bin/sh\nexec "{sys.executable}" "{acp_script}" "$@"\n',
                        encoding="utf-8",
                    )
                    fake_codex.write_text(
                        f'#!/bin/sh\nexec "{sys.executable}" "{codex_script}" "$@"\n',
                        encoding="utf-8",
                    )
                    fake_opencode.chmod(0o755)
                    fake_codex.chmod(0o755)

                with (
                    patch.object(
                        engines,
                        "locate_executable",
                        side_effect=lambda name: {
                            "opencode": str(fake_opencode),
                            "codex": str(fake_codex),
                        }.get(name),
                    ),
                    patch("workshop.intelligence.engines.subprocess.run", side_effect=spy_run),
                ):
                    rows1 = engines.discover_engines(demo=False)
                    rows2 = engines.discover_engines(demo=False)
                    demo_rows = engines.discover_engines(demo=True)

            self.assertEqual(
                [r["id"] for r in rows1],
                ["offline", "opencode", "codex", "openai", "gemini", "anthropic", "openrouter", "ollama"],
            )
            required_keys = {
                "id",
                "name",
                "category",
                "auth_route",
                "installed",
                "ready",
                "remote",
                "version",
                "models",
                "default_model",
                "detail",
                "setup_hint",
            }
            for row in rows1:
                self.assertEqual(set(row.keys()), required_keys)
                self.assertIsInstance(row["models"], list)
                self.assertIsInstance(row["default_model"], str)

            by_id = {r["id"]: r for r in rows1}
            self.assertEqual(by_id["offline"]["category"], "local")
            self.assertEqual(by_id["offline"]["auth_route"], "Local")
            self.assertEqual(by_id["opencode"]["category"], "subscription")
            self.assertTrue(by_id["opencode"]["installed"])
            self.assertTrue(by_id["opencode"]["ready"])
            self.assertEqual(by_id["opencode"]["version"], "1.2.3")
            self.assertEqual(by_id["codex"]["category"], "subscription")
            self.assertTrue(by_id["codex"]["installed"])
            self.assertTrue(by_id["codex"]["ready"])
            self.assertEqual(by_id["codex"]["version"], "0.177.4")
            self.assertEqual(len(version_calls), 2)  # Cached across rows2 & demo_rows!
            self.assertEqual(rows2[1]["version"], "1.2.3")
            self.assertFalse(acp_trace.exists())
            self.assertFalse(codex_trace.exists())

            demo_by_id = {r["id"]: r for r in demo_rows}
            self.assertFalse(demo_by_id["opencode"]["ready"])
            self.assertFalse(demo_by_id["codex"]["ready"])

    def test_windows_wrapper_command_resolution(self):
        with patch("workshop.intelligence.engines.os.name", "nt"):
            cmd_ps1 = engines.resolve_command(
                r"C:\tools\codex.ps1", extra_args=("app-server", "--listen", "stdio://")
            )
            self.assertIn("-ExecutionPolicy", cmd_ps1)
            self.assertIn("Bypass", cmd_ps1)
            self.assertIn("-File", cmd_ps1)
            self.assertEqual(
                cmd_ps1[-4:], [r"C:\tools\codex.ps1", "app-server", "--listen", "stdio://"]
            )
            cmd_bat = engines.resolve_command(
                r"C:\tools\codex.cmd", extra_args=("app-server", "--listen", "stdio://")
            )
            self.assertEqual(cmd_bat[1:3], ["/c", r"C:\tools\codex.cmd"])

    def test_probe_engine_models_caches_and_rejects_demo(self):
        with self.assertRaises(ValueError):
            engines.probe_engine_models("opencode", demo=True)
        with self.assertRaises(ValueError):
            engines.probe_engine_models("openai", demo=False)

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            acp_trace = base / "acp.jsonl"
            codex_trace = base / "codex.jsonl"
            acp_script = _write_mock_acp_script(base, acp_trace)
            codex_script = _write_mock_codex_script(base, codex_trace)

            with patch.object(
                engines,
                "locate_executable",
                side_effect=lambda name: None,
            ):
                # Test probe with patched AcpClient / CodexAppServerClient pointing to real subprocesses
                with (
                    patch("workshop.intelligence.acp.locate_executable", return_value=[sys.executable, str(acp_script)]),
                    patch("workshop.intelligence.codex_engine.locate_executable", return_value=[sys.executable, str(codex_script)]),
                ):
                    res_acp = engines.probe_engine_models("opencode", demo=False)
                    res_codex = engines.probe_engine_models("codex", demo=False)

            self.assertTrue(res_acp["ok"])
            self.assertEqual(res_acp["engine"], "opencode")
            self.assertEqual(res_acp["models"], ["openai/gpt-5", "anthropic/claude-sonnet"])
            self.assertEqual(res_acp["default_model"], "openai/gpt-5")
            self.assertEqual(res_acp["auth_route"], "Subscription")

            self.assertTrue(res_codex["ok"])
            self.assertEqual(res_codex["engine"], "codex")
            self.assertEqual(res_codex["models"], ["gpt-5.3-codex", "gpt-5.3-codex-mini"])
            self.assertEqual(res_codex["default_model"], "gpt-5.3-codex")
            self.assertEqual(res_codex["vision_models"], ["gpt-5.3-codex"])
            self.assertIsNone(res_acp["vision_models"])
            self.assertEqual(res_codex["auth_route"], "Subscription")

            discovered = {r["id"]: r for r in engines.discover_engines(demo=False)}
            self.assertEqual(discovered["opencode"]["models"], ["openai/gpt-5", "anthropic/claude-sonnet"])
            self.assertEqual(discovered["codex"]["models"], ["gpt-5.3-codex", "gpt-5.3-codex-mini"])


class AcpSubprocessTests(TestCase):
    def test_handshake_streaming_set_model_fallback_and_env_isolation(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            trace = base / "acp_trace.jsonl"
            script = _write_mock_acp_script(base, trace)
            deltas: list[str] = []

            with (
                patch.dict(os.environ, {"OPENAI_API_KEY": "sk-" + "proj-secret-test", "GEMINI_API_KEY": "AI" + "zaSecretTest123"}),
                acp.AcpClient([sys.executable, str(script)]) as client,
            ):
                result = client.run_turn(
                    "Say hello",
                    model="unsupported-test",
                    on_delta=deltas.append,
                    timeout=15.0,
                )

            self.assertEqual(result["text"], "Hello ACP")
            self.assertEqual(deltas, ["Hello ", "ACP"])
            self.assertFalse(result["cancelled"])
            self.assertEqual(result["engine"], "opencode")
            self.assertEqual(result["usage"], {"input_tokens": 5, "output_tokens": 2})

            events = _read_trace(trace)
            startup = next(e for e in events if e["event"] == "startup")
            self.assertTrue(startup["cwd_empty"])
            self.assertIn("cad-acp-", Path(startup["cwd"]).name)
            self.assertFalse(startup["has_openai_key"])
            self.assertFalse(startup["has_gemini_key"])
            self.assertTrue(_wait_pid_dead(startup["pid"]))

            methods = [e["method"] for e in events if e["event"] == "recv"]
            self.assertEqual(
                methods,
                ["initialize", "session/new", "session/set_model", "session/prompt"],
            )

    def test_permission_and_tool_refusal_plus_thought_filtering(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            trace = base / "acp_tools.jsonl"
            script = _write_mock_acp_script(base, trace)

            with acp.AcpClient([sys.executable, str(script)]) as client:
                result = client.run_turn("TOOLS check", timeout=15.0)
                refused = client.refused_requests

            self.assertEqual(result["text"], "Refused all tools.")
            self.assertNotIn("HIDDEN_THOUGHT", result["text"])
            self.assertEqual(
                refused,
                ["session/request_permission", "fs/read_text_file", "terminal/create"],
            )

            events = _read_trace(trace)
            summary = next(e for e in events if e["event"] == "tool_summary")
            self.assertEqual(summary["executed"], 0)
            replies = {e["method"]: e["reply"] for e in events if e["event"] == "reverse_reply"}
            self.assertEqual(
                replies["session/request_permission"]["result"],
                {"outcome": {"outcome": "cancelled"}},
            )
            self.assertEqual(replies["fs/read_text_file"]["error"]["code"], -32000)
            self.assertEqual(replies["terminal/create"]["error"]["code"], -32000)

    def test_malformed_json_recovery(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            trace = base / "acp_malformed.jsonl"
            script = _write_mock_acp_script(base, trace)

            with acp.AcpClient([sys.executable, str(script)]) as client:
                result = client.run_turn("MALFORMED stream", timeout=15.0)
                bad_count = client.malformed_lines

            self.assertEqual(result["text"], "Recovered OK")
            self.assertEqual(bad_count, 3)

    def test_mid_turn_cancel_and_process_tree_cleanup(self):
        for mode in ("CANCEL_GRACE", "CANCEL_HANG"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                base = Path(tmp)
                trace = base / f"acp_{mode}.jsonl"
                script = _write_mock_acp_script(base, trace)
                cancel = threading.Event()
                deltas: list[str] = []

                def on_delta(chunk: str) -> None:
                    deltas.append(chunk)
                    cancel.set()

                with acp.AcpClient([sys.executable, str(script)]) as client:
                    result = client.run_turn(
                        f"{mode} now",
                        on_delta=on_delta,
                        cancel_event=cancel,
                        timeout=15.0,
                    )

                self.assertTrue(result["cancelled"])
                self.assertEqual(deltas, ["Partial"])
                events = _read_trace(trace)
                startup = next(e for e in events if e["event"] == "startup")
                grandchild = next(e for e in events if e["event"] == "grandchild")
                self.assertTrue(
                    any(
                        e["event"] == "during_cancel"
                        and e["msg"].get("method") == "session/cancel"
                        for e in events
                    )
                )
                self.assertTrue(_wait_pid_dead(startup["pid"]))
                self.assertTrue(_wait_pid_dead(grandchild["pid"]))

    def test_acp_config_options_model_discovery_and_set_config_option(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            trace = base / "acp_cfg.jsonl"
            script = base / "mock_acp_v2.py"
            script.write_text(
                f"""import json, sys
TRACE = {str(trace)!r}
def log(rec):
    with open(TRACE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\\n")
def send(obj):
    sys.stdout.write(json.dumps(obj) + "\\n")
    sys.stdout.flush()
while True:
    line = sys.stdin.readline()
    if not line:
        break
    msg = json.loads(line)
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {{}}
    log({{"method": method, "params": params}})
    if method == "initialize":
        send({{"jsonrpc": "2.0", "id": mid, "result": {{"protocolVersion": 1}}}})
    elif method == "session/new":
        send({{"jsonrpc": "2.0", "id": mid, "result": {{
            "sessionId": "ses-v2",
            "configOptions": [
                {{
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "type": "select",
                    "currentValue": "openai/gpt-6.1-sol",
                    "options": [
                        {{"value": "openai/gpt-6.1-sol", "name": "GPT-6.1 Sol"}},
                        {{"value": "console-google/gemini-3.8-flash", "name": "Default / Google / Gemini 3.8 Flash"}},
                    ],
                }},
                {{"id": "mode", "name": "Mode", "category": "mode", "type": "select", "currentValue": "build", "options": []}},
            ],
        }}}})
    elif method == "session/set_config_option":
        send({{"jsonrpc": "2.0", "id": mid, "result": {{"configOptions": []}}}})
    elif method == "session/set_model":
        send({{"jsonrpc": "2.0", "id": mid, "error": {{"code": -32601, "message": "Method not found: session/set_model"}}}})
    elif method == "session/prompt":
        send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
            "sessionId": "ses-v2",
            "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": "Selected via configOptions"}}}},
        }}}})
        send({{"jsonrpc": "2.0", "id": mid, "result": {{"stopReason": "end_turn"}}}})
""",
                encoding="utf-8",
            )
            with acp.AcpClient([sys.executable, str(script)]) as client:
                listed = client.list_models()
                self.assertTrue(listed["ok"])
                self.assertEqual(
                    listed["models"],
                    ["openai/gpt-6.1-sol", "console-google/gemini-3.8-flash"],
                )
                self.assertEqual(listed["default_model"], "openai/gpt-6.1-sol")
                self.assertEqual(
                    listed["model_labels"]["console-google/gemini-3.8-flash"],
                    "Default / Google / Gemini 3.8 Flash",
                )
            with acp.AcpClient([sys.executable, str(script)]) as client:
                res = client.run_turn(
                    "Design test",
                    model="console-google/gemini-3.8-flash",
                    timeout=15.0,
                )
                self.assertEqual(res["text"], "Selected via configOptions")
            events = _read_trace(trace)
            set_cfg = next(e for e in events if e["method"] == "session/set_config_option")
            self.assertEqual(
                set_cfg["params"],
                {
                    "sessionId": "ses-v2",
                    "configId": "model",
                    "value": "console-google/gemini-3.8-flash",
                },
            )
            self.assertFalse(any(e["method"] == "session/set_model" for e in events))


class CodexAppServerSubprocessTests(TestCase):
    def test_handshake_streaming_dedup_and_env_isolation(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            trace = base / "codex_trace.jsonl"
            script = _write_mock_codex_script(base, trace)
            deltas: list[str] = []

            with (
                patch.dict(os.environ, {"OPENAI_API_KEY": "sk-" + "proj-secret-test", "GEMINI_API_KEY": "AI" + "zaSecretTest123"}),
                codex_engine.CodexAppServerClient([sys.executable, str(script)]) as client,
            ):
                result = client.run_turn(
                    "Say hello",
                    on_delta=deltas.append,
                    timeout=15.0,
                )

            self.assertEqual(result["text"], "Hello Codex")
            self.assertEqual(deltas, ["Hello ", "Codex"])
            self.assertEqual(result["model"], "gpt-5.3-codex")
            self.assertFalse(result["cancelled"])
            self.assertEqual(result["engine"], "codex")

            events = _read_trace(trace)
            startup = next(e for e in events if e["event"] == "startup")
            self.assertTrue(startup["cwd_empty"])
            self.assertIn("cad-codex-", Path(startup["cwd"]).name)
            self.assertFalse(startup["has_openai_key"])
            self.assertFalse(startup["has_gemini_key"])
            self.assertTrue(_wait_pid_dead(startup["pid"]))

            methods = [e["method"] for e in events if e["event"] == "recv"]
            self.assertEqual(
                methods,
                ["initialize", "initialized", "model/list", "thread/start", "turn/start"],
            )
            thread_req = next(
                e["params"] for e in events if e.get("method") == "thread/start"
            )
            self.assertEqual(thread_req["approvalPolicy"], "never")
            self.assertEqual(thread_req["sandbox"], "read-only")
            self.assertTrue(thread_req["ephemeral"])

    def test_approval_and_tool_decline_zero_executed(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            trace = base / "codex_tools.jsonl"
            script = _write_mock_codex_script(base, trace)

            with codex_engine.CodexAppServerClient([sys.executable, str(script)]) as client:
                result = client.run_turn("TOOLS check", timeout=15.0)
                refused = client.refused_requests

            self.assertEqual(result["text"], "Declined tools cleanly.")
            self.assertEqual(
                refused,
                [
                    "item/commandExecution/requestApproval",
                    "item/fileChange/requestApproval",
                    "item/tool/call",
                ],
            )
            events = _read_trace(trace)
            summary = next(e for e in events if e["event"] == "tool_summary")
            self.assertEqual(summary["executed"], 0)
            replies = {e["method"]: e["reply"] for e in events if e["event"] == "reverse_reply"}
            self.assertEqual(
                replies["item/commandExecution/requestApproval"]["result"],
                {"decision": "decline"},
            )
            self.assertEqual(
                replies["item/fileChange/requestApproval"]["result"],
                {"decision": "decline"},
            )
            self.assertEqual(replies["item/tool/call"]["error"]["code"], -32000)

    def test_malformed_json_recovery(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            trace = base / "codex_malformed.jsonl"
            script = _write_mock_codex_script(base, trace)

            with codex_engine.CodexAppServerClient([sys.executable, str(script)]) as client:
                result = client.run_turn("MALFORMED stream", timeout=15.0)
                bad_count = client.malformed_lines

            self.assertEqual(result["text"], "Codex recovered")
            self.assertEqual(bad_count, 2)

    def test_mid_turn_cancel_and_process_tree_cleanup(self):
        for mode in ("CANCEL_GRACE", "CANCEL_HANG"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                base = Path(tmp)
                trace = base / f"codex_{mode}.jsonl"
                script = _write_mock_codex_script(base, trace)
                cancel = threading.Event()
                deltas: list[str] = []

                def on_delta(chunk: str) -> None:
                    deltas.append(chunk)
                    cancel.set()

                with codex_engine.CodexAppServerClient([sys.executable, str(script)]) as client:
                    result = client.run_turn(
                        f"{mode} now",
                        on_delta=on_delta,
                        cancel_event=cancel,
                        timeout=15.0,
                    )

                self.assertTrue(result["cancelled"])
                self.assertEqual(deltas, ["Halfway"])
                events = _read_trace(trace)
                startup = next(e for e in events if e["event"] == "startup")
                grandchild = next(e for e in events if e["event"] == "grandchild")
                self.assertTrue(
                    any(
                        e["event"] == "during_cancel"
                        and e["msg"].get("method") == "turn/interrupt"
                        for e in events
                    )
                )
                self.assertTrue(_wait_pid_dead(startup["pid"]))
                self.assertTrue(_wait_pid_dead(grandchild["pid"]))

    if os.name == "nt":
        def test_windows_cmd_wrapper_invocation(self):
            with TemporaryDirectory() as tmp:
                base = Path(tmp)
                trace = base / "codex_cmd.jsonl"
                script = _write_mock_codex_script(base, trace)
                wrapper = base / "codex.cmd"
                wrapper.write_text(
                    f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n',
                    encoding="utf-8",
                )
                with codex_engine.CodexAppServerClient(str(wrapper)) as client:
                    result = client.run_turn("Say hello", timeout=15.0)
                self.assertEqual(result["text"], "Hello Codex")


class VisionTransportTests(TestCase):
    def test_oversize_record_is_drained_without_dispatching_json_suffix(self):
        from io import BytesIO

        rpc = engines.JsonRpcStdioClient(["unused"])
        rpc.expect_image_echo("Q" * 200)
        suffix = b'{"method":"suffix"}\n'
        record = b"x" * (engines.MAX_LINE_BYTES + 201) + suffix
        repeated = b'{"method":"repeat","params":"' + b"Q" * 400 + b"x" * engines.MAX_LINE_BYTES + b'"}\n'
        rpc._proc = Mock(stdout=BytesIO(record + repeated + b'{"method":"next"}\n'))
        rpc._read_stdout()
        self.assertEqual(rpc.malformed_lines, 2)
        self.assertEqual(rpc._notifications.get_nowait(), ("notification", "next", None))
        self.assertEqual(rpc._notifications.get_nowait(), ("eof", None, None))
        rpc._proc = None
        rpc.close()
        self.assertEqual(rpc._image_echo, b"")

    def test_codex_large_inline_image_echo_is_one_record(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            script = _write_mock_codex_script(base, base / "trace.jsonl")
            with codex_engine.CodexAppServerClient([sys.executable, str(script)]) as client:
                result = client.run_turn("LARGE_ECHO", image_png=b"X" * 1_250_000, timeout=15)
                self.assertEqual(result["text"], "Read both")
                self.assertEqual(client.malformed_lines, 0)

    def test_image_inputs_and_read_only_boundaries(self):
        for provider, write_script, method, field, image in (
            (
                "opencode",
                _write_mock_acp_script,
                "session/prompt",
                "prompt",
                {"type": "image", "data": "iVBORw==", "mimeType": "image/png"},
            ),
            (
                "codex",
                _write_mock_codex_script,
                "turn/start",
                "input",
                {"type": "image", "url": "data:image/png;base64,iVBORw=="},
            ),
        ):
            with self.subTest(provider=provider), TemporaryDirectory() as tmp:
                base = Path(tmp)
                trace = base / "trace.jsonl"
                script = write_script(base, trace)
                module = acp if provider == "opencode" else codex_engine
                with patch.object(
                    module,
                    "locate_executable",
                    return_value=[sys.executable, str(script)],
                ):
                    engines.run_engine_turn(
                        provider, "Read", image_png=b"\x89PNG", timeout=15
                    )
                requests = {
                    r["method"]: r["params"]
                    for r in _read_trace(trace)
                    if r.get("event") == "recv"
                }
                self.assertEqual(
                    requests[method][field], [{"type": "text", "text": "Read"}, image]
                )
                if provider == "codex":
                    self.assertEqual(requests["thread/start"]["sandbox"], "read-only")
                    self.assertIn("account/read", requests)
                else:
                    self.assertEqual(requests["session/new"]["mcpServers"], [])

    def test_reject_unsupported_vision_before_sending(self):
        for client_type, write_script, old, new, model in (
            (
                acp.AcpClient,
                _write_mock_acp_script,
                '"image": True',
                '"image": False',
                None,
            ),
            (acp.AcpClient, _write_mock_acp_script, "", "", "unsupported-test"),
            (
                codex_engine.CodexAppServerClient,
                _write_mock_codex_script,
                '"chatgpt"',
                '"apiKey"',
                None,
            ),
            (
                codex_engine.CodexAppServerClient,
                _write_mock_codex_script,
                "",
                "",
                "gpt-5.3-codex-mini",
            ),
        ):
            with (
                self.subTest(client=client_type, model=model),
                TemporaryDirectory() as tmp,
            ):
                base = Path(tmp)
                trace = base / "trace.jsonl"
                script = write_script(base, trace)
                if old:
                    script.write_text(
                        script.read_text(encoding="utf8").replace(old, new),
                        encoding="utf8",
                    )
                with client_type([sys.executable, str(script)]) as client:
                    with self.assertRaises(engines.VisionUnavailable):
                        client.run_turn(
                            "Read", image_png=b"\x89PNG", model=model, timeout=15
                        )
                methods = [r.get("method") for r in _read_trace(trace)]
                self.assertNotIn("turn/start", methods)
                self.assertNotIn("session/prompt", methods)


class TurnManagerTests(TestCase):
    def test_windows_cleanup_skips_an_already_terminated_process(self):
        proc = Mock(spec=subprocess.Popen)
        proc.pid = 1234
        proc.poll.return_value = 0
        with patch.object(engines, "os", name="os") as platform, patch.object(subprocess, "run") as run:
            platform.name = "nt"
            engines.terminate_process_tree(proc)
        run.assert_not_called()
        proc.kill.assert_not_called()

    def test_concurrent_cursor_polling_and_bounds(self):
        mgr = engines.TurnManager()
        try:
            def fast_fn(emit, _cancel):
                emit({"type": "status", "detail": "starting"})
                emit({"type": "delta", "text": "alpha "})
                emit({"type": "delta", "text": "beta"})
                return {"text": "alpha beta", "cancelled": False}

            def flood_fn(emit, _cancel):
                for i in range(600):
                    emit({"type": "delta", "text": f"{i},"})
                return {"text": "done", "cancelled": False}

            tid1 = mgr.start_turn("scope-a", fast_fn)
            tid2 = mgr.start_turn("scope-b", flood_fn)

            seen_types: list[str] = []
            cursor1 = 0
            for _ in range(100):
                polled = mgr.poll_events(tid1, cursor1)
                seen_types.extend(ev["type"] for ev in polled["events"])
                cursor1 = polled["cursor"]
                if polled["status"] != "running":
                    break
                time.sleep(0.02)

            self.assertEqual(seen_types, ["status", "delta", "delta", "done"])
            self.assertEqual(mgr.poll_events(tid1, cursor1)["events"], [])

            for _ in range(150):
                polled2 = mgr.poll_events(tid2, 0)
                if polled2["status"] != "running":
                    break
                time.sleep(0.02)
            self.assertEqual(polled2["status"], "done")
            self.assertLessEqual(len(polled2["events"]), engines.MAX_TURN_EVENTS)
            self.assertEqual(polled2["events"][-1]["type"], "done")
        finally:
            mgr.close_all()

    def test_text_buffer_cap_and_close_all_terminates_children(self):
        mgr = engines.TurnManager()
        try:
            def huge_fn(emit, _cancel):
                chunk = "x" * 1024
                for _ in range(300):
                    emit({"type": "delta", "text": chunk})
                return {"text": "ok"}

            tid_huge = mgr.start_turn("scope-huge", huge_fn)
            for _ in range(100):
                polled = mgr.poll_events(tid_huge, 0)
                if polled["status"] != "running":
                    break
                time.sleep(0.02)
            total_text = sum(
                len(ev.get("text", "").encode("utf-8"))
                for ev in polled["events"]
                if ev["type"] == "delta"
            )
            self.assertLessEqual(total_text, engines.MAX_TURN_TEXT_BYTES)

            with TemporaryDirectory() as tmp:
                base = Path(tmp)
                trace = base / "close_all.jsonl"
                script = _write_mock_acp_script(base, trace)
                started = threading.Event()

                def hanging_fn(emit, cancel):
                    with acp.AcpClient([sys.executable, str(script)]) as client:
                        return client.run_turn(
                            "CANCEL_HANG",
                            on_delta=lambda d: (emit({"type": "delta", "text": d}), started.set()),
                            cancel_event=cancel,
                            timeout=30.0,
                        )

                tid_hang = mgr.start_turn("scope-hang", hanging_fn)
                self.assertTrue(started.wait(timeout=5.0))
                res = mgr.interrupt_turn(tid_hang)
                self.assertTrue(res["interrupted"])
                mgr.close_all()

                final = mgr.poll_events(tid_hang, 0)
                self.assertEqual(final["status"], "cancelled")
                events = _read_trace(trace)
                startup = next(e for e in events if e["event"] == "startup")
                grandchild = next(e for e in events if e["event"] == "grandchild")
                self.assertTrue(_wait_pid_dead(startup["pid"]))
                self.assertTrue(_wait_pid_dead(grandchild["pid"]))
        finally:
            mgr.close_all()


class TwoRevisionMountingPlateFixtureTests(TestCase):
    def tearDown(self) -> None:
        engines._clear_caches()

    def test_two_revision_m4_plate_and_engine_pitch_verification(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            projects_dir = base / "projects"
            projects_dir.mkdir()

            # Revision 1: standard M4 plate (80 x 50 x 5 mm, pitch_x=60, pitch_y=30)
            plate_dir = core.new_project(
                "part", "m4-plate", base=projects_dir, part="plate", fastener="M4"
            )
            part_workflow.build(plate_dir, "generic-pla")
            rev1_rec = records.read(plate_dir)
            self.assertEqual(rev1_rec.data["dimensions"]["width_mm"], 80)
            self.assertEqual(rev1_rec.data["dimensions"]["pitch_x_mm"], 60)
            self.assertEqual(rev1_rec.data["dimensions"]["pitch_y_mm"], 30)

            # Revision 2: change pitch_x_mm from 60 -> 54 mm (X=+-27 mm, Y=+-15 mm)
            raw = (plate_dir / "design.toml").read_bytes()
            updated_raw = dimensions.change(raw, "dimensions.pitch_x_mm", "54")
            (plate_dir / "design.toml").write_bytes(updated_raw)
            part_workflow.build(plate_dir, "generic-pla")

            history = projects.history(plate_dir)
            self.assertEqual(len(history), 2)
            rev2_rec = records.read(plate_dir)
            self.assertEqual(rev2_rec.data["dimensions"]["pitch_x_mm"], 54)
            self.assertEqual(rev2_rec.data["dimensions"]["pitch_y_mm"], 30)

            # Preview widening width 80 -> 88 mm preserving X=+-27 mm, Y=+-15 mm
            wider_raw = dimensions.change(updated_raw, "dimensions.width_mm", "88")
            import tomllib

            wider_data = tomllib.loads(wider_raw.decode("utf-8-sig"))
            profile = part_catalog.profile("generic-pla")
            layout = part_design.layout(wider_data, profile)
            self.assertEqual(layout.size, (88, 50, 5))
            coords = sorted((round(h.x, 6), round(h.y, 6)) for h in layout.holes)
            self.assertEqual(
                coords,
                [(-27.0, -15.0), (-27.0, 15.0), (27.0, -15.0), (27.0, 15.0)],
            )

            prompt = (
                f"PLATE check: revision={rev2_rec.directory.name}, "
                f"width={layout.width} mm, pitch_x={wider_data['dimensions']['pitch_x_mm']} mm, "
                f"pitch_y={wider_data['dimensions']['pitch_y_mm']} mm."
            )

            # Verify scripted adapter, ACP mock, and Codex mock against 54 mm vs stale 60 mm
            engines.register_scripted_adapter(
                "scripted-stale",
                lambda p, **kw: {"text": "Width is 88 mm with 60 mm hole pitch.", "model": "mock"},
            )
            stale_reply = engines.run_engine_turn("scripted-stale", prompt)
            with self.assertRaises(AssertionError):
                _verify_plate_pitch_reply(stale_reply["text"])

            engines.register_scripted_adapter(
                "scripted-fresh",
                lambda p, **kw: {
                    "text": "Width is 88 mm with 54 mm pitch (X=+-27 mm, Y=+-15 mm).",
                    "model": "mock",
                },
            )
            fresh_reply = engines.run_engine_turn("scripted-fresh", prompt)
            _verify_plate_pitch_reply(fresh_reply["text"])

            trace_acp = base / "plate_acp.jsonl"
            trace_codex = base / "plate_codex.jsonl"
            acp_script = _write_mock_acp_script(base, trace_acp)
            codex_script = _write_mock_codex_script(base, trace_codex)

            with (
                patch("workshop.intelligence.acp.locate_executable", return_value=[sys.executable, str(acp_script)]),
                patch("workshop.intelligence.codex_engine.locate_executable", return_value=[sys.executable, str(codex_script)]),
            ):
                acp_reply = engines.run_engine_turn("opencode", prompt)
                codex_reply = engines.run_engine_turn("codex", prompt)

            _verify_plate_pitch_reply(acp_reply["text"])
            _verify_plate_pitch_reply(codex_reply["text"])
