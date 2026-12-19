"""Tests for clean Web Studio server lifecycle management (`cad stop`, `cad restart`, `cad start -d`)."""

import contextlib
import http.client
import json
import os
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import psutil

from workshop import core, workspace
from workshop.app import lifecycle


def _init_temp_workspace(root: Path) -> Path:
    ws = root / "ws"
    ws.mkdir(parents=True)
    for rel in workspace.DIRECTORIES:
        (ws / rel).mkdir(parents=True, exist_ok=True)
    (ws / workspace.MARKER).write_text(
        json.dumps({"schema": 1, "kind": workspace.SIBLING}) + "\n",
        encoding="utf-8",
    )
    return ws


def _run_cad_cli(ws: Path, *cli_args: str, timeout: float = 30.0) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["CAD_WORKSPACE"] = str(ws)
    return subprocess.run(
        [sys.executable, "-Es", "-m", "workshop", *cli_args],
        cwd=core.ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _auth_status(port: int, fragment_secret: str | None = None) -> tuple[int, dict]:
    headers = {}
    if fragment_secret:
        headers["X-CAD-Token"] = fragment_secret
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)) as conn:
        conn.request("GET", "/auth/status", headers=headers)
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        return resp.status, body


class ServerLifecycleUnitTests(unittest.TestCase):
    def test_background_local_workspace_does_not_pass_checkout_as_override(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            root.mkdir()
            (root / "projects").mkdir()
            with patch.object(core, "ROOT", root), patch.object(
                lifecycle.subprocess, "Popen", side_effect=RuntimeError("capture launch")
            ) as start:
                with self.assertRaisesRegex(RuntimeError, "capture launch"):
                    lifecycle.spawn_background({}, home=root)
                env = start.call_args.kwargs["env"]
                self.assertNotIn(workspace.ENV_VAR, env)
                with patch.dict(os.environ, env, clear=True):
                    self.assertEqual(workspace.home(root), root)

    def test_state_write_rejects_secrets_and_cleans_stale_pid(self):
        with TemporaryDirectory() as tmp:
            ws = _init_temp_workspace(Path(tmp))
            with self.assertRaises(ValueError):
                lifecycle.write_state(
                    ws,
                    {"pid": os.getpid(), "birth": 1.0, "port": 8080, "secret": "nope"},
                )

            # Record with wrong birth time must be treated as stale / not running.
            proc = psutil.Process(os.getpid())
            state_file = lifecycle.write_state(
                ws,
                {
                    "pid": os.getpid(),
                    "birth": proc.create_time() - 500.0,
                    "port": 51234,
                },
            )
            self.assertTrue(state_file.is_file())
            self.assertIsNone(lifecycle.read_state(ws))
            self.assertFalse(state_file.exists())

            stopped = lifecycle.stop_server(ws)
            self.assertEqual(stopped, {"stopped": False, "reason": "not_running"})

    def test_simultaneous_startups_cannot_replace_a_live_server_record(self):
        with TemporaryDirectory() as tmp:
            ws = _init_temp_workspace(Path(tmp))
            proc = psutil.Process()

            def claim(port):
                try:
                    lifecycle.write_state(ws, dict(pid=proc.pid, birth=proc.create_time(), port=port))
                    return port
                except ValueError as exc:
                    self.assertIn("cad restart", str(exc))
                    return None

            with ThreadPoolExecutor(max_workers=6) as pool:
                winners = [p for p in pool.map(claim, range(50000, 50012)) if p]
            self.assertEqual(len(winners), 1)
            self.assertEqual(lifecycle.read_state(ws)["port"], winners[0])
            self.assertFalse(list((ws / ".cad").glob(".server.*.tmp")))
            with patch.object(lifecycle.subprocess, "Popen") as start:
                with self.assertRaisesRegex(ValueError, "cad restart"):
                    lifecycle.spawn_background({}, home=ws)
                start.assert_not_called()

    def test_birth_mismatch_refuses_to_stop_unrelated_process(self):
        with TemporaryDirectory() as tmp:
            ws = _init_temp_workspace(Path(tmp))
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                child_proc = psutil.Process(child.pid)
                lifecycle.write_state(
                    ws,
                    {
                        "pid": child.pid,
                        "birth": child_proc.create_time() - 100.0,
                        "port": 51235,
                    },
                )
                res = lifecycle.stop_server(ws)
                self.assertEqual(res, {"stopped": False, "reason": "not_running"})
                self.assertIsNone(child.poll())
            finally:
                child.terminate()
                child.wait(timeout=5)


class ServerLifecycleIntegrationTests(unittest.TestCase):
    def test_detached_start_restart_stop_and_demo_isolation(self):
        with TemporaryDirectory() as tmp:
            ws = _init_temp_workspace(Path(tmp))
            demo_proc = None
            try:
                started = lifecycle.spawn_background(
                    {"port": 0, "demo": False},
                    home=ws,
                    timeout=25.0,
                )
                pid1 = int(started["pid"])
                port1 = int(started["port"])
                secret1 = urlsplit(started["url"]).fragment
                self.assertTrue(secret1)
                self.addCleanup(lambda: lifecycle.stop_server(ws, timeout=3.0))

                state_file = lifecycle.state_path(ws)
                self.assertTrue(state_file.is_file())
                raw_state = state_file.read_text(encoding="utf-8")
                self.assertNotIn(secret1, raw_state)
                parsed = json.loads(raw_state)
                self.assertEqual(parsed["pid"], pid1)
                self.assertEqual(parsed["port"], port1)
                for forbidden in ("secret", "csrf_token", "url", "token"):
                    self.assertNotIn(forbidden, parsed)

                status1, body1 = _auth_status(port1)
                self.assertEqual(status1, 200)
                self.assertTrue(body1.get("authenticated"))

                # Starting a --demo server must not overwrite or clear the personal server state.
                demo_res = lifecycle.spawn_background(
                    {"port": 0, "demo": True},
                    home=None,
                    timeout=35.0,
                )
                demo_pid = int(demo_res["pid"])
                demo_proc = psutil.Process(demo_pid)
                self.assertEqual(json.loads(state_file.read_text(encoding="utf-8"))["pid"], pid1)
                if demo_proc.is_running():
                    demo_proc.terminate()
                    demo_proc.wait(timeout=5)

                # Restart via CLI (`cad restart -d --no-open --json`).
                r_restart = _run_cad_cli(ws, "restart", "-d", "--no-open", "--json", timeout=35.0)
                self.assertEqual(r_restart.returncode, 0, r_restart.stderr)
                # Stop/restart prints JSON object from run()
                restarted = json.loads(r_restart.stdout)
                pid2 = int(restarted["pid"])
                port2 = int(restarted["port"])
                secret2 = urlsplit(restarted["url"]).fragment
                self.assertNotEqual(pid2, pid1)
                self.assertFalse(psutil.pid_exists(pid1) and psutil.Process(pid1).is_running())
                self.assertNotEqual(secret2, secret1)

                status2, body2 = _auth_status(port2)
                self.assertEqual(status2, 200)
                self.assertTrue(body2.get("authenticated"))
                self.assertEqual(json.loads(state_file.read_text(encoding="utf-8"))["pid"], pid2)

                # Stop via CLI (`cad stop --json`).
                r_stop = _run_cad_cli(ws, "stop", "--json")
                self.assertEqual(r_stop.returncode, 0, r_stop.stderr)
                stopped = json.loads(r_stop.stdout)
                self.assertTrue(stopped.get("stopped"))
                self.assertEqual(stopped.get("pid"), pid2)
                self.assertFalse(state_file.exists())

                # Second stop is an idempotent no-op.
                r_stop2 = _run_cad_cli(ws, "stop", "--json")
                self.assertEqual(r_stop2.returncode, 0, r_stop2.stderr)
                stopped2 = json.loads(r_stop2.stdout)
                self.assertFalse(stopped2.get("stopped"))
                self.assertEqual(stopped2.get("reason"), "not_running")
            finally:
                if demo_proc is not None:
                    try:
                        if demo_proc.is_running():
                            demo_proc.kill()
                    except psutil.NoSuchProcess:
                        pass
                lifecycle.stop_server(ws, timeout=3.0)


if __name__ == "__main__":
    unittest.main()
