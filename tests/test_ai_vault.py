"""Synthetic credentials only. Never touch a CAD Workshop provider entry."""

import ctypes as ct
import subprocess
import sys
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock, patch

from workshop.intelligence import vault


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(vault, "_SERVICE", "test-" + uuid.uuid4().hex))

    def platform(self, name):
        self.enterContext(patch.object(vault, "sys", SimpleNamespace(platform=name)))

    def test_rejects_arbitrary_identity_or_invalid_secret(self):
        self.platform("win32")
        with patch.object(vault, "_windows") as backend:
            for provider in ("other", "Gemini", "../openai", "", None, []):
                with self.assertRaisesRegex(ValueError, "provider"):
                    vault.get(provider)
            for key in ("", "x\ny", "x y", "\t", "é", "\x00", "x" * 1025, None, 1):
                with self.assertRaisesRegex(ValueError, "whitespace"):
                    vault.put("anthropic", key)
            backend.assert_not_called()

    def test_missing_store_or_bad_content_fails_closed(self):
        self.platform("other")
        with self.assertRaises(vault.Unavailable):
            vault.put("gemini", "synthetic")
        self.platform("darwin")
        with patch.object(vault, "_mac", return_value="bad content"):
            with self.assertRaises(vault.Unavailable):
                vault.get("openrouter")
        with patch.object(vault, "_mac", side_effect=OSError("private details")):
            with self.assertRaises(vault.Unavailable) as error:
                vault.remove("openai")
            self.assertNotIn("private", str(error.exception))
            self.assertIsNone(error.exception.__context__)

    @unittest.skipUnless(sys.platform == "win32", "Needs Windows Credential Manager")
    def test_windows_disposable_round_trip(self):
        self.assertEqual(vault.name(), "Windows Credential Manager")
        try:
            self.assertIsNone(vault.get("gemini"))
        except vault.Unavailable:
            self.skipTest("Credential Manager not available to this login")
        self.addCleanup(vault.remove, "gemini")
        vault.put("gemini", "synthetic")
        self.assertEqual(vault.get("gemini"), "synthetic")
        self.assertIsNone(vault.get("anthropic"))
        vault.put("gemini", "x" * 1024)
        self.assertEqual(vault.get("gemini"), "x" * 1024)
        vault.remove("gemini")
        self.assertIsNone(vault.get("gemini"))

    def test_linux_uses_fixed_binary_and_secret_only_on_stdin(self):
        self.platform("linux")
        env = {
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/example",
            "UNRELATED": "private",
        }
        self.enterContext(patch.object(vault, "os", SimpleNamespace(environ=env)))
        run = self.enterContext(patch.object(vault.subprocess, "run"))
        run.return_value = subprocess.CompletedProcess([], 0, b"", b"")
        vault.put("openrouter", "synthetic")
        args, kwargs = run.call_args
        self.assertEqual(args[0][:2], ["/usr/bin/secret-tool", "store"])
        self.assertEqual(
            args[0][-4:], ["service", vault._SERVICE, "provider", "openrouter"]
        )
        self.assertNotIn("synthetic", str(args))
        self.assertEqual(kwargs["input"], b"synthetic")
        self.assertNotIn("UNRELATED", kwargs["env"])
        self.assertGreater(kwargs["timeout"], 0)
        run.return_value = subprocess.CompletedProcess([], 0, b"synthetic", b"")
        self.assertEqual(vault.get("openrouter"), "synthetic")
        self.assertEqual(run.call_args.args[0][1], "lookup")
        run.return_value = subprocess.CompletedProcess([], 1, b"", b"")
        vault.remove("openrouter")
        self.assertEqual(run.call_args_list[-2].args[0][1], "clear")
        self.assertIsNone(vault.get("openrouter"))
        with self.assertRaises(vault.Unavailable):
            vault.put("openrouter", "synthetic")
        run.side_effect = [
            subprocess.CompletedProcess([], 1, b"", b""),
            subprocess.CompletedProcess([], 0, b"synthetic", b""),
        ]
        with self.assertRaises(vault.Unavailable):
            vault.remove("openrouter")

    def test_linux_errors_do_not_echo_helper_output_or_call_remote_bus(self):
        self.platform("linux")
        env = {}
        self.enterContext(patch.object(vault, "os", SimpleNamespace(environ=env)))
        run = self.enterContext(patch.object(vault.subprocess, "run"))
        run.side_effect = [
            subprocess.CompletedProcess([], 1, b"", b"private diagnostic"),
            subprocess.CompletedProcess([], 0, b"private\xff", b""),
            subprocess.TimeoutExpired("private", 15),
            FileNotFoundError("private"),
        ]
        for _ in range(4):
            with self.assertRaises(vault.Unavailable) as error:
                vault.get("gemini")
            self.assertNotIn("private", str(error.exception))
        env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/run/test;tcp:host=test"
        with self.assertRaises(vault.Unavailable):
            vault.put("gemini", "synthetic")
        self.assertEqual(run.call_count, 4)

    def test_mac_update_only_adds_when_missing(self):
        self.platform("darwin")
        cf, sec = Mock(), Mock()

        class Ref(ct.c_void_p):
            @classmethod
            def in_dll(cls, lib, name):
                return cls(1)

        class Callback(ct.c_byte):
            @classmethod
            def in_dll(cls, lib, name):
                return cls()

        self.enterContext(patch.object(ct, "CDLL", side_effect=[cf, sec] * 6))
        self.enterContext(patch.object(ct, "c_void_p", Ref))
        self.enterContext(patch.object(ct, "c_byte", Callback))
        cf.CFStringCreateWithCString.return_value = 2
        cf.CFDictionaryCreate.return_value = 3
        cf.CFDataCreate.return_value = 4
        sec.SecItemUpdate.side_effect = [-25300, 0, -1]
        sec.SecItemAdd.return_value = 0
        sec.SecItemDelete.return_value = sec.SecItemCopyMatching.return_value = -25300
        vault.put("openai", "synthetic")
        cf.CFDataCreate.assert_called_once_with(None, b"synthetic", 9)
        vault.put("openai", "replacement")
        with self.assertRaises(vault.Unavailable):
            vault.put("openai", "declined")
        sec.SecItemAdd.assert_called_once()
        sec.SecItemDelete.assert_not_called()
        self.assertIsNone(vault.get("openai"))
        vault.remove("openai")
        payload = ct.create_string_buffer(b"synthetic")

        def found(query, result):
            ct.cast(result, ct.POINTER(Ref))[0] = Ref(5)
            return 0

        sec.SecItemCopyMatching.side_effect = found
        cf.CFDataGetLength.return_value = 9
        cf.CFDataGetBytePtr.return_value = ct.addressof(payload)
        self.assertEqual(vault.get("openai"), "synthetic")
        cf.CFRelease.assert_any_call(cf.CFDataGetLength.call_args.args[0])
