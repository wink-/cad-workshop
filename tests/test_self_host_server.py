"""Tests for self-hosted CAD Workshop server mode (`cad app --serve`)."""

import argparse
import http.cookies
import json
import shutil
import subprocess
import threading
import time
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from setup import privacy
from tests import fixtures
from workshop import core, machine
from workshop.app import Server, Session, auth, register, run


def _start_server(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def _stop_server(server, thread):
    server.shutdown()
    thread.join(5)


def _request(host, method, path, body=None, headers=None):
    conn = HTTPConnection(host, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        res = conn.getresponse()
        data = res.read()
        return res.status, res.headers, data
    finally:
        conn.close()


class SelfHostServerTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="workshop serve tpl ")
        cls.addClassCleanup(tmp.cleanup)
        cls._template = fixtures.copy_built(
            Path(tmp.name).resolve() / "projects", "part", "fixture", part="plate"
        )

    def setUp(self):
        tmp = TemporaryDirectory(prefix="workshop serve ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.session = Session(self.home, machine.defaults(), demo=True)
        self.session.projects.mkdir()
        shutil.copytree(self._template, self.session.projects / "fixture")

    def test_cli_flags_and_simple_namespace_compatibility(self):
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="command")
        register(sub)
        args = parser.parse_args(
            [
                "app",
                "--serve",
                "--bind",
                "0.0.0.0",
                "--port",
                "8765",
                "--public-origin",
                "https://cad.example.com",
                "--trusted-proxy",
                "127.0.0.1",
                "--trusted-proxy",
                "10.0.0.0/8",
                "--auth-header",
                "X-Auth-User",
            ]
        )
        self.assertTrue(args.serve)
        self.assertEqual(args.bind, "0.0.0.0")
        self.assertEqual(args.port, 8765)
        self.assertEqual(args.public_origin, "https://cad.example.com")
        self.assertEqual(args.trusted_proxy, ["127.0.0.1", "10.0.0.0/8"])
        self.assertEqual(args.auth_header, "X-Auth-User")

        # Loopback run() still works cleanly when serve flags are absent on SimpleNamespace.
        ns = SimpleNamespace(
            demo=True, port=0, open=False, project=None, model=None
        )
        with patch("workshop.app.Server.serve_forever", return_value=None):
            self.assertEqual(run(ns), 0)

    def test_startup_guards(self):
        with self.assertRaisesRegex(ValueError, "cad auth set-passphrase"):
            Server(self.session, serve=True)

        with self.assertRaisesRegex(ValueError, "cad auth set-passphrase"):
            run(
                SimpleNamespace(
                    demo=True,
                    port=0,
                    open=False,
                    project=None,
                    model=None,
                    serve=True,
                    bind="127.0.0.1",
                    public_origin=None,
                    trusted_proxy=[],
                    auth_header="Tailscale-User-Login",
                )
            )

        with self.assertRaisesRegex(ValueError, "--serve"):
            Server(self.session, serve=False, bind="0.0.0.0")

        # Trusted proxy alone satisfies startup guard without passphrase.
        with Server(self.session, serve=True, trusted_proxies=["127.0.0.1"]) as srv:
            self.assertTrue(srv.serve)

    def test_passphrase_auth_csrf_and_logout(self):
        auth.set_passphrase(self.home, "workshop-secret-42")
        with Server(self.session, serve=True) as server:
            thread = _start_server(server)
            try:
                host = server.host
                origin = f"http://{host}"

                # Public /auth/status works unauthenticated.
                status, _hdrs, body = _request(
                    host, "GET", "/auth/status", headers={"Host": host}
                )
                self.assertEqual(status, 200)
                info = json.loads(body)
                self.assertTrue(info["serve"])
                self.assertFalse(info["authenticated"])
                self.assertTrue(info["passphrase_configured"])

                # / redirects to /login; protected assets, /events, and /api/* return 401.
                status, hdrs, _ = _request(host, "GET", "/", headers={"Host": host})
                self.assertIn(status, (302, 303))
                self.assertEqual(hdrs.get("Location"), "/login")

                for protected in ("/app.js", "/js/api.js", "/events"):
                    status, _, _ = _request(host, "GET", protected, headers={"Host": host})
                    self.assertEqual(status, 401)
                for api_path in ("/api", "/api/unknown"):
                    status, _, _ = _request(
                        host,
                        "POST",
                        api_path,
                        body=b'{"op":"dashboard"}',
                        headers={
                            "Host": host,
                            "Origin": origin,
                            "Content-Type": "application/json",
                        },
                    )
                    self.assertEqual(status, 401)

                # /style.css and /login are accessible unauthenticated.
                status, _, _ = _request(host, "GET", "/style.css", headers={"Host": host})
                self.assertEqual(status, 200)
                status, hdrs, body = _request(
                    host, "GET", "/login", headers={"Host": host}
                )
                self.assertEqual(status, 200)
                html_text = body.decode("utf-8")
                self.assertIn('action="/auth/login"', html_text)
                self.assertIn('href="/style.css"', html_text)
                self.assertNotIn("<script", html_text.lower())
                self.assertNotIn("onclick=", html_text.lower())
                csp = hdrs.get("Content-Security-Policy", "")
                self.assertIn("form-action 'self'", csp)
                self.assertIn("script-src 'self'", csp)
                self.assertEqual(hdrs.get("Referrer-Policy"), "same-origin")

                # Login rejects wrong Origin, Origin: null, and wrong passphrase.
                for bad_origin in ("https://evil.invalid", "null"):
                    status, _, _ = _request(
                        host,
                        "POST",
                        "/auth/login",
                        body=json.dumps({"passphrase": "workshop-secret-42"}).encode(),
                        headers={
                            "Host": host,
                            "Origin": bad_origin,
                            "Content-Type": "application/json",
                        },
                    )
                    self.assertEqual(status, 403)

                status, _, _ = _request(
                    host,
                    "POST",
                    "/auth/login",
                    body=json.dumps({"passphrase": "wrong-passphrase"}).encode(),
                    headers={
                        "Host": host,
                        "Origin": origin,
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 401)

                # Form POST with valid passphrase redirects 303 and issues HttpOnly; SameSite=Lax cookie.
                status, hdrs, _ = _request(
                    host,
                    "POST",
                    "/auth/login",
                    body=b"passphrase=workshop-secret-42",
                    headers={
                        "Host": host,
                        "Origin": origin,
                        "Content-Type": "application/x-www-form-urlencoded",
                    },
                )
                self.assertEqual(status, 303)
                self.assertEqual(hdrs.get("Location"), "/")
                set_cookie = hdrs.get("Set-Cookie", "")
                self.assertIn("httponly", set_cookie.lower())
                self.assertIn("samesite=lax", set_cookie.lower())
                self.assertNotIn("secure", set_cookie.lower())

                jar = http.cookies.SimpleCookie()
                jar.load(set_cookie)
                cookie_header = "; ".join(f"{k}={v.value}" for k, v in jar.items())

                # Authenticated /auth/status returns subject + csrf_token.
                status, _, body = _request(
                    host,
                    "GET",
                    "/auth/status",
                    headers={"Host": host, "Cookie": cookie_header},
                )
                self.assertEqual(status, 200)
                auth_info = json.loads(body)
                self.assertTrue(auth_info["authenticated"])
                self.assertEqual(auth_info["subject"], "owner")
                self.assertEqual(auth_info["auth_method"], "cookie")
                csrf_token = auth_info["csrf_token"]
                self.assertTrue(csrf_token)

                # Authenticated / and /app.js return 200; /login redirects to /.
                status, _, _ = _request(
                    host, "GET", "/", headers={"Host": host, "Cookie": cookie_header}
                )
                self.assertEqual(status, 200)
                status, _, _ = _request(
                    host,
                    "GET",
                    "/app.js",
                    headers={"Host": host, "Cookie": cookie_header},
                )
                self.assertEqual(status, 200)
                status, hdrs, _ = _request(
                    host,
                    "GET",
                    "/login",
                    headers={"Host": host, "Cookie": cookie_header},
                )
                self.assertEqual(status, 303)
                self.assertEqual(hdrs.get("Location"), "/")

                # Authenticated POST /api with CSRF token succeeds.
                status, _, body = _request(
                    host,
                    "POST",
                    "/api",
                    body=b'{"op":"dashboard"}',
                    headers={
                        "Host": host,
                        "Origin": origin,
                        "Cookie": cookie_header,
                        "X-CAD-Token": csrf_token,
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["projects"][0]["name"], "fixture")

                # Wrong X-CAD-Token or wrong Origin is rejected with 403.
                status, _, _ = _request(
                    host,
                    "POST",
                    "/api",
                    body=b'{"op":"dashboard"}',
                    headers={
                        "Host": host,
                        "Origin": origin,
                        "Cookie": cookie_header,
                        "X-CAD-Token": "wrong-token",
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 403)

                status, _, _ = _request(
                    host,
                    "POST",
                    "/api",
                    body=b'{"op":"dashboard"}',
                    headers={
                        "Host": host,
                        "Origin": "http://evil.invalid",
                        "Cookie": cookie_header,
                        "X-CAD-Token": csrf_token,
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 403)

                # Logout revokes session cookie.
                status, hdrs, _ = _request(
                    host,
                    "POST",
                    "/auth/logout",
                    body=b"{}",
                    headers={
                        "Host": host,
                        "Origin": origin,
                        "Cookie": cookie_header,
                        "X-CAD-Token": csrf_token,
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 200)
                self.assertIn("max-age=0", hdrs.get("Set-Cookie", "").lower())

                status, _, _ = _request(
                    host,
                    "POST",
                    "/api",
                    body=b'{"op":"dashboard"}',
                    headers={
                        "Host": host,
                        "Origin": origin,
                        "Cookie": cookie_header,
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 401)
            finally:
                _stop_server(server, thread)

    def test_trusted_proxy_and_public_origin_and_spoof_rejection(self):
        auth.set_passphrase(self.home, "workshop-secret-42")

        # 1. Trusted proxy + public origin HTTPS
        with Server(
            self.session,
            serve=True,
            public_origin="https://cad.example.com",
            trusted_proxies=["127.0.0.1"],
        ) as server:
            thread = _start_server(server)
            try:
                host = server.host
                # Proxy sends internal Host + X-Forwarded-Host/Proto + Tailscale header.
                status, _, body = _request(
                    host,
                    "GET",
                    "/auth/status",
                    headers={
                        "Host": host,
                        "X-Forwarded-Host": "cad.example.com",
                        "X-Forwarded-Proto": "https",
                        "Tailscale-User-Login": "operator-node",
                    },
                )
                self.assertEqual(status, 200)
                info = json.loads(body)
                self.assertTrue(info["authenticated"])
                self.assertEqual(info["subject"], "operator-node")
                self.assertEqual(info["auth_method"], "proxy")

                # Proxy POST /api with public Origin succeeds.
                status, _, _ = _request(
                    host,
                    "POST",
                    "/api",
                    body=b'{"op":"dashboard"}',
                    headers={
                        "Host": host,
                        "X-Forwarded-Host": "cad.example.com",
                        "X-Forwarded-Proto": "https",
                        "Origin": "https://cad.example.com",
                        "Tailscale-User-Login": "operator-node",
                        "X-CAD-Token": info["csrf_token"],
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 200)

                # Invalid Host or mismatched X-Forwarded-Host rejected with 403.
                status, _, _ = _request(
                    host,
                    "GET",
                    "/auth/status",
                    headers={"Host": "evil.invalid"},
                )
                self.assertEqual(status, 403)
                status, _, _ = _request(
                    host,
                    "GET",
                    "/auth/status",
                    headers={
                        "Host": host,
                        "X-Forwarded-Host": "evil.invalid",
                        "X-Forwarded-Proto": "https",
                    },
                )
                self.assertEqual(status, 403)

                # HTTPS public-origin sets Secure flag on login cookie.
                status, hdrs, _ = _request(
                    host,
                    "POST",
                    "/auth/login",
                    body=json.dumps({"passphrase": "workshop-secret-42"}).encode(),
                    headers={
                        "Host": host,
                        "X-Forwarded-Host": "cad.example.com",
                        "X-Forwarded-Proto": "https",
                        "Origin": "https://cad.example.com",
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 200)
                set_cookie = hdrs.get("Set-Cookie", "")
                self.assertIn("httponly", set_cookie.lower())
                self.assertIn("samesite=lax", set_cookie.lower())
                self.assertIn("secure", set_cookie.lower())
            finally:
                _stop_server(server, thread)

        # 2. Untrusted peer (127.0.0.1 is NOT in 10.0.0.0/8) cannot spoof headers.
        with Server(
            self.session,
            serve=True,
            trusted_proxies=["10.0.0.0/8"],
        ) as server:
            thread = _start_server(server)
            try:
                host = server.host
                status, _, body = _request(
                    host,
                    "GET",
                    "/auth/status",
                    headers={
                        "Host": host,
                        "X-Forwarded-Host": "cad.example.com",
                        "X-Forwarded-Proto": "https",
                        "Tailscale-User-Login": "operator-node",
                    },
                )
                self.assertEqual(status, 200)
                self.assertFalse(json.loads(body)["authenticated"])

                # Spoofed X-Forwarded-Host/Proto ignored during Origin check -> 403.
                status, _, _ = _request(
                    host,
                    "POST",
                    "/auth/login",
                    body=json.dumps({"passphrase": "workshop-secret-42"}).encode(),
                    headers={
                        "Host": host,
                        "X-Forwarded-Host": "cad.example.com",
                        "X-Forwarded-Proto": "https",
                        "Origin": "https://cad.example.com",
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 403)

                # Spoofed X-Forwarded-Proto: https does NOT set Secure cookie.
                status, hdrs, _ = _request(
                    host,
                    "POST",
                    "/auth/login",
                    body=json.dumps({"passphrase": "workshop-secret-42"}).encode(),
                    headers={
                        "Host": host,
                        "X-Forwarded-Proto": "https",
                        "Origin": f"http://{host}",
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(status, 200)
                self.assertNotIn("secure", hdrs.get("Set-Cookie", "").lower())
            finally:
                _stop_server(server, thread)

    def test_sse_events_heartbeat_and_project_locks(self):
        with Server(self.session, serve=True, trusted_proxies=["127.0.0.1"]) as server:
            server.sse_heartbeat_s = 0.08
            thread = _start_server(server)
            conn = HTTPConnection(server.host, timeout=10)
            try:
                host = server.host
                origin = f"http://{host}"
                conn.request(
                    "GET",
                    "/events",
                    headers={
                        "Host": host,
                        "Tailscale-User-Login": "operator-node",
                    },
                )
                res = conn.getresponse()
                self.assertEqual(res.status, 200)
                self.assertIn("text/event-stream", res.headers.get("Content-Type", ""))

                def read_until(marker, timeout_s=4.0):
                    buf = b""
                    deadline = time.monotonic() + timeout_s
                    while time.monotonic() < deadline:
                        line = res.fp.readline()
                        if not line:
                            break
                        buf += line
                        if marker in buf:
                            return buf.decode("utf-8")
                    self.fail(f"Timed out waiting for {marker!r}; got {buf!r}")

                connected_text = read_until(b"\n\n")
                self.assertIn("event: connected", connected_text)

                heartbeat_text = read_until(b": heartbeat\n\n")
                self.assertIn(": heartbeat", heartbeat_text)

                # Mutating project operation acquires project_locks and emits SSE event.
                acquired = []
                orig_acquire = self.session.project_locks.acquire

                def tracked_acquire(name):
                    acquired.append(name)
                    return orig_acquire(name)

                with patch.object(
                    self.session.project_locks, "acquire", side_effect=tracked_acquire
                ):
                    proj = self.session.dispatch({"op": "project", "name": "fixture"})
                    status, _, _ = _request(
                        host,
                        "POST",
                        "/api",
                        body=json.dumps(
                            {
                                "op": "build",
                                "name": proj["name"],
                                "sha": proj["sha"],
                                "revision": proj["revision"],
                                "digest": proj["digest"],
                                "intent_sha": proj.get("intent_sha"),
                            }
                        ).encode(),
                        headers={
                            "Host": host,
                            "Origin": origin,
                            "Tailscale-User-Login": "operator-node",
                            "Content-Type": "application/json",
                        },
                    )
                    self.assertEqual(status, 200)
                self.assertIn("fixture", acquired)

                event_text = read_until(b"build_finished")
                event_text += res.fp.readline().decode("utf-8")
                self.assertIn("event: build_finished", event_text)
                self.assertIn('"project": "fixture"', event_text)
                self.assertNotIn(str(self.home), event_text)
            finally:
                # Shutdown must complete cleanly even while SSE client is connected.
                _stop_server(server, thread)
                conn.close()

    def test_privacy_and_js_syntax(self):
        for rel in (
            "workshop/app/__init__.py",
            "workshop/app/js/api.js",
            "workshop/app/app.js",
            "workshop/app/style.css",
            "tests/test_self_host_server.py",
        ):
            privacy.verify_text((core.ROOT / rel).read_bytes())

    @skipUnless(shutil.which("node"), "Node.js is required for JS syntax checks")
    def test_node_syntax(self):
        for rel in ("workshop/app/js/api.js", "workshop/app/app.js"):
            proc = subprocess.run(
                ["node", "--check", str(core.ROOT / rel)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
