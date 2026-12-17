"""Unit tests for self-hosted auth, session cookies, proxy identity, hub, locks, and headless vault."""

import argparse
import hashlib
import json
import os
import sys
import threading
import time
import unittest
from contextlib import redirect_stdout
from email.message import Message
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from workshop import core
from workshop.app import auth
from workshop.intelligence import vault


class PassphraseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cad-auth-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_passphrase_lifecycle_and_scrypt_storage(self):
        self.assertFalse(auth.has_passphrase(self.root))
        self.assertFalse(auth.verify_passphrase(self.root, "correct-horse-battery"))
        self.assertFalse(auth.clear_passphrase(self.root))

        for bad in ("", "short", "1234567", "bad\x00pass", None, 12345678):
            with self.assertRaises(ValueError):
                auth.set_passphrase(self.root, bad)

        secret = "correct-horse-battery"
        with patch("workshop.app.auth.os.chmod", wraps=os.chmod) as chmod_mock:
            auth.set_passphrase(self.root, secret)
        self.assertTrue(any(call.args[1] == 0o600 for call in chmod_mock.call_args_list))

        target = self.root / ".cad" / "auth" / "passphrase.json"
        self.assertTrue(target.is_file())
        if os.name != "nt":
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

        stored = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(stored["schema"], 1)
        self.assertEqual(stored["algorithm"], "scrypt")
        self.assertNotIn(secret, target.read_text(encoding="utf-8"))

        self.assertTrue(auth.has_passphrase(self.root))
        self.assertTrue(auth.verify_passphrase(self.root, secret))
        self.assertFalse(auth.verify_passphrase(self.root, "wrong-passphrase"))
        self.assertFalse(auth.verify_passphrase(self.root, ""))
        self.assertFalse(auth.verify_passphrase(self.root, "a\x00b12345"))

        # Re-setting generates a fresh random salt.
        first_salt = stored["salt"]
        auth.set_passphrase(self.root, secret)
        second = json.loads(target.read_text(encoding="utf-8"))
        self.assertNotEqual(first_salt, second["salt"])
        self.assertTrue(auth.verify_passphrase(self.root, secret))

        self.assertTrue(auth.clear_passphrase(self.root))
        self.assertFalse(auth.has_passphrase(self.root))
        self.assertFalse(auth.verify_passphrase(self.root, secret))
        self.assertFalse(auth.clear_passphrase(self.root))

    def test_corrupted_passphrase_file_fails_closed(self):
        auth.set_passphrase(self.root, "valid-passphrase-1")
        target = self.root / ".cad" / "auth" / "passphrase.json"
        target.write_text("{not-json", encoding="utf-8")
        self.assertFalse(auth.has_passphrase(self.root))
        self.assertFalse(auth.verify_passphrase(self.root, "valid-passphrase-1"))

    def test_symlink_is_rejected(self):
        auth.set_passphrase(self.root, "valid-passphrase-1")
        with patch.object(Path, "is_symlink", return_value=True):
            with self.assertRaises(ValueError):
                auth.has_passphrase(self.root)
            with self.assertRaises(ValueError):
                auth.verify_passphrase(self.root, "valid-passphrase-1")
            with self.assertRaises(ValueError):
                auth.clear_passphrase(self.root)

    def test_cli_register_and_run(self):
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="command", required=True)
        auth.register(sub)

        def run_cli(*argv):
            args = parser.parse_args(["auth", *argv])
            buf = StringIO()
            with (
                patch.object(core, "data_root", return_value=self.root),
                redirect_stdout(buf),
            ):
                rc = auth.run(args)
            return rc, buf.getvalue()

        rc, out = run_cli("status", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {"ok": True, "configured": False})

        with (
            patch("sys.stdin.isatty", return_value=False),
            self.assertRaises(ValueError),
        ):
            run_cli("set-passphrase")

        secret = "cli-secret-passphrase"
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("getpass.getpass", return_value=secret),
        ):
            rc, out = run_cli("set-passphrase", "--json")
        self.assertEqual(rc, 0)
        self.assertNotIn(secret, out)
        self.assertEqual(json.loads(out), {"ok": True, "configured": True})

        rc, out = run_cli("status", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out), {"ok": True, "configured": True})

        rc, out = run_cli("clear", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(
            json.loads(out), {"ok": True, "configured": False, "cleared": True}
        )


class SessionCookieStoreTests(unittest.TestCase):
    def test_issue_parse_verify_revoke_and_expiry(self):
        now = [1000.0]
        with patch.object(auth.time, "monotonic", side_effect=lambda: now[0]):
            store = auth.SessionCookieStore(ttl_seconds=60, secure=False)
            sid, set_cookie = store.issue(subject="owner")
            self.assertIn(f"{auth.COOKIE_NAME}={sid}", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=Lax", set_cookie)
            self.assertIn("Max-Age=60", set_cookie)
            self.assertNotIn("Secure", set_cookie)

            cookie_hdr = f"other=1; {auth.COOKIE_NAME}={sid}; theme=dark"
            self.assertEqual(store.parse_cookie(cookie_hdr), sid)
            self.assertEqual(store.verify(cookie_hdr), "owner")
            self.assertIsNone(store.verify(f"{auth.COOKIE_NAME}=wrong-id"))
            self.assertIsNone(store.verify(None))

            now[0] += 59.0
            self.assertEqual(store.verify(cookie_hdr), "owner")
            now[0] += 1.0
            self.assertIsNone(store.verify(cookie_hdr))

            sid2, _ = store.issue(subject="tailnet-owner")
            hdr2 = f"{auth.COOKIE_NAME}={sid2}"
            self.assertEqual(store.verify(hdr2), "tailnet-owner")
            store.revoke(hdr2)
            self.assertIsNone(store.verify(hdr2))

        secure_store = auth.SessionCookieStore(ttl_seconds=120, secure=True)
        _, secure_cookie = secure_store.issue()
        self.assertIn("; Secure", secure_cookie)
        clear_hdr = secure_store.clear_header()
        self.assertIn("Max-Age=0", clear_hdr)
        self.assertIn("HttpOnly", clear_hdr)
        self.assertIn("SameSite=Lax", clear_hdr)
        self.assertIn("; Secure", clear_hdr)

    def test_rejects_invalid_ttl_or_subject(self):
        with self.assertRaises(ValueError):
            auth.SessionCookieStore(ttl_seconds=0)
        store = auth.SessionCookieStore()
        for bad_subject in ("", "   ", "owner\nadmin", "owner\radmin", "a\x00b"):
            with self.assertRaises(ValueError):
                store.issue(subject=bad_subject)


class TrustedIdentityAndOriginTests(unittest.TestCase):
    def test_trusted_identity_ip_cidr_and_sanitization(self):
        proxies = ("127.0.0.1", "100.64.0.0/10", "fd7a:115c:a1e0::/48")
        headers = {"tailscale-user-login": "  tailnet-owner  "}

        self.assertEqual(
            auth.trusted_identity(headers, "127.0.0.1", proxies), "tailnet-owner"
        )
        self.assertEqual(
            auth.trusted_identity(headers, "100.101.202.3", proxies), "tailnet-owner"
        )
        self.assertEqual(
            auth.trusted_identity(headers, "fd7a:115c:a1e0::42", proxies),
            "tailnet-owner",
        )
        self.assertEqual(
            auth.trusted_identity(headers, "::ffff:127.0.0.1", proxies), "tailnet-owner"
        )

        # Untrusted or invalid peers never trust identity headers.
        self.assertIsNone(auth.trusted_identity(headers, "192.168.1.50", proxies))
        self.assertIsNone(auth.trusted_identity(headers, "not-an-ip", proxies))
        self.assertIsNone(auth.trusted_identity(headers, "127.0.0.1", []))

        # Rejects newlines, carriage returns, NUL, empty values, and duplicate headers.
        for bad_val in ("user\nadmin", "user\radmin", "user\x00", "   ", "\n"):
            self.assertIsNone(
                auth.trusted_identity(
                    {"Tailscale-User-Login": bad_val}, "127.0.0.1", proxies
                )
            )

        msg = Message()
        msg["Tailscale-User-Login"] = "user-one"
        msg["Tailscale-User-Login"] = "user-two"
        self.assertIsNone(auth.trusted_identity(msg, "127.0.0.1", proxies))

        msg_single = Message()
        msg_single["X-Auth-User"] = " operator "
        self.assertEqual(
            auth.trusted_identity(
                msg_single, "127.0.0.1", proxies, identity_header="X-Auth-User"
            ),
            "operator",
        )

    def test_parse_public_origin(self):
        self.assertEqual(
            auth.parse_public_origin("https://CAD.Example.COM:8443"),
            ("https", "cad.example.com:8443"),
        )
        self.assertEqual(
            auth.parse_public_origin("http://localhost:8080"),
            ("http", "localhost:8080"),
        )
        self.assertEqual(
            auth.parse_public_origin("http://[::1]:8765"),
            ("http", "[::1]:8765"),
        )
        for bad in (
            "",
            "cad.example.com",
            "ftp://cad.example.com",
            "https://cad.example.com/",
            "https://cad.example.com/app",
            "https://cad.example.com?x=1",
            "https://cad.example.com?",
            "https://cad.example.com#frag",
            "https://cad.example.com#",
            "https://user@localhost",
            "https://user:pass@localhost",
            " https://cad.example.com",
            "https://cad.example.com:99999",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                auth.parse_public_origin(bad)


class EventHubAndLocksTests(unittest.TestCase):
    def test_event_hub_pub_sub_limits_and_full_queue(self):
        hub = auth.EventHub(max_subscribers=2)
        q1 = hub.subscribe()
        q2 = hub.subscribe()
        with self.assertRaises(ValueError):
            hub.subscribe()

        delivered = hub.publish("build_finished", {"project": "plate", "ok": True})
        self.assertEqual(delivered, 2)
        self.assertEqual(
            q1.get_nowait(),
            {"type": "build_finished", "payload": {"project": "plate", "ok": True}},
        )
        self.assertEqual(
            q2.get_nowait(),
            {"type": "build_finished", "payload": {"project": "plate", "ok": True}},
        )

        hub.unsubscribe(q2)
        hub.unsubscribe(q2)  # Idempotent.
        self.assertEqual(hub.publish("project_updated", {"project": "plate"}), 1)
        self.assertTrue(q2.empty())

        # Overflowing a slow subscriber keeps latest events without blocking.
        for idx in range(70):
            self.assertEqual(hub.publish("tick", {"seq": idx}), 1)
        drained = []
        while not q1.empty():
            drained.append(q1.get_nowait()["payload"]["seq"])
        self.assertEqual(drained[-1], 69)

    def test_project_locks_serialize_same_project_and_allow_distinct_projects(self):
        locks = auth.ProjectLocks()
        with locks.acquire("alpha") as lock_a:
            self.assertIsInstance(lock_a, type(threading.Lock()))
            self.assertTrue(lock_a.locked())

        active = 0
        max_active = 0
        guard = threading.Lock()
        errors = []

        def worker():
            nonlocal active, max_active
            try:
                for _ in range(10):
                    with locks.acquire("alpha"):
                        with guard:
                            active += 1
                            max_active = max(max_active, active)
                        time.sleep(0.002)
                        with guard:
                            active -= 1
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(max_active, 1)

        # Distinct project names do not block each other.
        entered_beta = threading.Event()
        release_alpha = threading.Event()

        def hold_alpha():
            with locks.acquire("alpha"):
                release_alpha.wait(timeout=2)

        t = threading.Thread(target=hold_alpha)
        t.start()
        try:
            with locks.acquire("beta"):
                entered_beta.set()
            self.assertTrue(entered_beta.is_set())
        finally:
            release_alpha.set()
            t.join(timeout=2)


class HeadlessVaultTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cad-vault-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.object(core, "data_root", return_value=self.home))

    def test_default_still_ignores_env_and_fails_closed(self):
        env = {
            "GEMINI_API_KEY": "AIzaSyntheticEnvKey123",
            "OPENAI_API_KEY": "sk-synthetic-env-key",
        }
        with (
            patch.object(vault, "sys", SimpleNamespace(platform="other")),
            patch.object(vault, "os", SimpleNamespace(environ=env)),
        ):
            with self.assertRaises(vault.Unavailable) as err:
                vault.get("gemini")
            self.assertIsNone(err.exception.__context__)

    def test_opt_in_encrypted_vault_roundtrip_tamper_and_wrong_passphrase(self):
        env = {"CAD_VAULT_PASSPHRASE": "vault-master-passphrase"}
        with patch.object(vault, "os", SimpleNamespace(environ=env)):
            self.assertEqual(vault.name(), "Encrypted workspace vault")
            self.assertIsNone(vault.get("openai"))
            vault.put("openai", "synthetic-openai-secret")
            vault.put("anthropic", "synthetic-anthropic-secret")

            enc_file = self.home / ".cad" / "vault.enc.json"
            self.assertTrue(enc_file.is_file())
            if os.name != "nt":
                self.assertEqual(enc_file.stat().st_mode & 0o777, 0o600)
            raw_text = enc_file.read_text(encoding="utf-8")
            self.assertNotIn("synthetic-openai-secret", raw_text)
            self.assertNotIn("vault-master-passphrase", raw_text)
            parsed = json.loads(raw_text)
            self.assertEqual(parsed["schema"], 1)
            self.assertEqual(parsed["kdf"], "scrypt")

            self.assertEqual(vault.get("openai"), "synthetic-openai-secret")
            self.assertEqual(vault.get("anthropic"), "synthetic-anthropic-secret")
            self.assertIsNone(vault.get("gemini"))

            vault.remove("openai")
            self.assertIsNone(vault.get("openai"))
            self.assertEqual(vault.get("anthropic"), "synthetic-anthropic-secret")

        # Wrong passphrase fails closed without context or secret leak.
        wrong_env = {"CAD_VAULT_PASSPHRASE": "wrong-passphrase"}
        with patch.object(vault, "os", SimpleNamespace(environ=wrong_env)):
            with self.assertRaises(vault.Unavailable) as err:
                vault.get("anthropic")
            self.assertIsNone(err.exception.__context__)
            self.assertNotIn("wrong-passphrase", str(err.exception))

        # Tampered HMAC fails closed.
        tampered = json.loads(enc_file.read_text(encoding="utf-8"))
        tampered["hmac"] = "A" * 43 + "="
        enc_file.write_text(json.dumps(tampered), encoding="utf-8")
        with patch.object(vault, "os", SimpleNamespace(environ=env)):
            with self.assertRaises(vault.Unavailable):
                vault.get("anthropic")

    def test_opt_in_encrypted_vault_rejects_symlinks(self):
        env = {"CAD_VAULT_PASSPHRASE": "vault-master-passphrase"}
        with (
            patch.object(vault, "os", SimpleNamespace(environ=env)),
            patch.object(Path, "is_symlink", return_value=True),
        ):
            with self.assertRaises(vault.Unavailable):
                vault.put("gemini", "synthetic-gemini")

    def test_opt_in_env_key_fallback_only_when_enabled(self):
        env = {
            "CAD_ALLOW_ENV_KEYS": "1",
            "GEMINI_API_KEY": "synthetic-gemini-env",
            "OPENAI_API_KEY": "synthetic-openai-env",
            "ANTHROPIC_API_KEY": "synthetic-anthropic-env",
            "OPENROUTER_API_KEY": "synthetic-openrouter-env",
        }
        with (
            patch.object(vault, "sys", SimpleNamespace(platform="other")),
            patch.object(vault, "os", SimpleNamespace(environ=env)),
        ):
            self.assertEqual(vault.get("gemini"), "synthetic-gemini-env")
            self.assertEqual(vault.get("openai"), "synthetic-openai-env")
            self.assertEqual(vault.get("anthropic"), "synthetic-anthropic-env")
            self.assertEqual(vault.get("openrouter"), "synthetic-openrouter-env")
            # Writes still fail closed without an active writable vault.
            with self.assertRaises(vault.Unavailable):
                vault.put("gemini", "other")

        # Unset env key returns None when CAD_ALLOW_ENV_KEYS=1 so listing works.
        partial_env = {"CAD_ALLOW_ENV_KEYS": "1", "GEMINI_API_KEY": "synthetic-gemini"}
        with (
            patch.object(vault, "sys", SimpleNamespace(platform="other")),
            patch.object(vault, "os", SimpleNamespace(environ=partial_env)),
        ):
            self.assertEqual(vault.get("gemini"), "synthetic-gemini")
            self.assertIsNone(vault.get("openai"))

        # Invalid env value fails closed.
        bad_env = {"CAD_ALLOW_ENV_KEYS": "1", "OPENAI_API_KEY": "bad key\n"}
        with (
            patch.object(vault, "sys", SimpleNamespace(platform="other")),
            patch.object(vault, "os", SimpleNamespace(environ=bad_env)),
        ):
            with self.assertRaises(vault.Unavailable):
                vault.get("openai")

        # Encrypted vault takes precedence over env fallback when both are set.
        both_env = {
            "CAD_VAULT_PASSPHRASE": "vault-master-passphrase",
            "CAD_ALLOW_ENV_KEYS": "1",
            "OPENAI_API_KEY": "synthetic-openai-env",
            "GEMINI_API_KEY": "synthetic-gemini-env",
        }
        with patch.object(vault, "os", SimpleNamespace(environ=both_env)):
            vault.put("openai", "synthetic-openai-vault")
            self.assertEqual(vault.get("openai"), "synthetic-openai-vault")
            self.assertEqual(vault.get("gemini"), "synthetic-gemini-env")


if __name__ == "__main__":
    unittest.main()
