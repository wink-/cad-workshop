"""Tests for self-hosting deploy files and `cad service` management."""

import argparse
import io
import json
import os
import plistlib
import subprocess
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from setup import privacy
from workshop import service

ROOT = Path(__file__).resolve().parents[1]


class ServiceTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="cad service ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "user_home"
        self.home.mkdir()
        self.app_root = self.base / "cad app"
        self.app_root.mkdir()
        self.python_exe = self.app_root / ".cad" / "venv" / "bin" / "python"

    def _cli(self, *argv):
        parser = argparse.ArgumentParser()
        service.register(parser.add_subparsers(dest="command", required=True))
        args = parser.parse_args(["service", *argv])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = service.run(args)
        self.assertEqual(code, 0)
        return buf.getvalue()

    def test_launchd_plist_generation_and_xml_validity(self):
        out = self._cli(
            "install",
            "--target",
            "darwin",
            "--bind",
            "127.0.0.1",
            "--port",
            "8765",
            "--public-origin",
            "https://cad.example.com",
            "--trusted-proxy",
            "127.0.0.1",
            "--trusted-proxy",
            "10.0.0.0/8",
            "--auth-header",
            "Tailscale-User-Login",
            "--dry-run",
            "--json",
        )
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["target"], "darwin")
        self.assertEqual(data["name"], "com.cadworkshop.server")
        self.assertTrue(data["path"].endswith("com.cadworkshop.server.plist"))
        self.assertFalse(data["installed"])

        parsed = plistlib.loads(data["content"].encode("utf-8"))
        self.assertEqual(parsed["Label"], "com.cadworkshop.server")
        self.assertTrue(parsed["RunAtLoad"])
        self.assertTrue(parsed["KeepAlive"])
        argv = parsed["ProgramArguments"]
        self.assertIn("start", argv)
        self.assertIn("--serve", argv)
        self.assertIn("--no-open", argv)
        self.assertEqual(argv[argv.index("--bind") + 1], "127.0.0.1")
        self.assertEqual(argv[argv.index("--port") + 1], "8765")
        self.assertEqual(argv[argv.index("--public-origin") + 1], "https://cad.example.com")
        self.assertEqual(argv[argv.index("--auth-header") + 1], "Tailscale-User-Login")
        self.assertEqual(argv.count("--trusted-proxy"), 2)

    def test_systemd_unit_generation_and_space_quoting(self):
        res = service.install_service(
            target="linux",
            name="custom-cad",
            bind="0.0.0.0",
            port=9000,
            public_origin="HTTPS://CAD.EXAMPLE.COM/",
            trusted_proxies=["172.16.0.0/12"],
            auth_header="X-Forwarded-User",
            dry_run=True,
            root=self.app_root,
            home_dir=self.home,
            python_exe=self.python_exe,
        )
        self.assertEqual(res["target"], "linux")
        self.assertEqual(res["name"], "custom-cad")
        self.assertEqual(
            Path(res["path"]),
            self.home / ".config" / "systemd" / "user" / "custom-cad.service",
        )
        unit = res["content"]
        self.assertIn("[Unit]", unit)
        self.assertIn("[Service]", unit)
        self.assertIn("[Install]", unit)
        self.assertIn("WantedBy=default.target", unit)
        self.assertIn("Restart=on-failure", unit)
        expected_wd = service._systemd_quote(str(self.app_root))
        expected_exe = service._systemd_quote(str(self.python_exe))
        self.assertIn(f"WorkingDirectory={expected_wd}", unit)
        self.assertIn(f"ExecStart={expected_exe} -Es -m workshop start --serve", unit)
        self.assertIn("--public-origin https://cad.example.com", unit)
        self.assertIn("--trusted-proxy 172.16.0.0/12", unit)
        self.assertIn("--auth-header X-Forwarded-User", unit)
        self.assertFalse((self.home / ".config").exists())

    def test_install_status_uninstall_lifecycle_both_targets(self):
        for target, ext in (("linux", ".service"), ("darwin", ".plist")):
            with self.subTest(target=target):
                installed = service.install_service(
                    target=target,
                    dry_run=False,
                    root=self.app_root,
                    home_dir=self.home,
                    python_exe=self.python_exe,
                    platform_name="win32",
                )
                unit_path = Path(installed["path"])
                self.assertTrue(installed["installed"])
                self.assertTrue(unit_path.is_file())
                self.assertTrue(unit_path.name.endswith(ext))

                st = service.service_status(
                    target=target,
                    home_dir=self.home,
                    platform_name="win32",
                )
                self.assertTrue(st["installed"])

                dry_rm = service.uninstall_service(
                    target=target,
                    dry_run=True,
                    home_dir=self.home,
                    platform_name="win32",
                )
                self.assertFalse(dry_rm["removed"])
                self.assertTrue(unit_path.is_file())

                rm = service.uninstall_service(
                    target=target,
                    dry_run=False,
                    home_dir=self.home,
                    platform_name="win32",
                )
                self.assertTrue(rm["removed"])
                self.assertFalse(unit_path.exists())

                st_after = service.service_status(
                    target=target,
                    home_dir=self.home,
                    platform_name="win32",
                )
                self.assertFalse(st_after["installed"])

    def test_native_manager_commands_mocked(self):
        calls = []

        def fake_run(cmd, capture_output=True, text=True, check=False):
            calls.append(cmd)
            if "is-enabled" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="enabled\n", stderr="")
            if "is-active" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="active\n", stderr="")
            if "show" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="4242\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with (
            patch.object(service.shutil, "which", return_value="/usr/bin/systemctl"),
            patch.object(service.subprocess, "run", side_effect=fake_run),
        ):
            res = service.install_service(
                target="linux",
                dry_run=False,
                root=self.app_root,
                home_dir=self.home,
                python_exe=self.python_exe,
                platform_name="linux",
            )
            self.assertTrue(res["applied"])
            st = service.service_status(
                target="linux",
                home_dir=self.home,
                platform_name="linux",
            )
            self.assertTrue(st["enabled"])
            self.assertTrue(st["active"])
            self.assertEqual(st["pid"], 4242)
            rm = service.uninstall_service(
                target="linux",
                dry_run=False,
                home_dir=self.home,
                platform_name="linux",
            )
            self.assertTrue(rm["applied"])
            self.assertTrue(rm["removed"])

        self.assertEqual(calls[0], ["systemctl", "--user", "daemon-reload"])
        self.assertEqual(
            calls[1], ["systemctl", "--user", "enable", "--now", "cad-workshop.service"]
        )
        self.assertIn(
            ["systemctl", "--user", "disable", "--now", "cad-workshop.service"], calls
        )

    def test_validation_and_symlink_safety(self):
        for kwargs in (
            {"name": "../escape"},
            {"name": "bad/name"},
            {"port": 0},
            {"port": 70000},
            {"bind": "127.0.0.1 0.0.0.0"},
            {"public_origin": "ftp://cad.example.com"},
            {"public_origin": "https://" + "user" + "@" + "cad.example.com"},
            {"public_origin": "https://cad.example.com/subpath"},
            {"trusted_proxies": ["not-an-ip"]},
            {"auth_header": "Bad Header"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                service.install_service(target="linux", dry_run=True, **kwargs)

        with self.assertRaises(ValueError):
            service.resolve_target("auto", platform_name="win32")

        # Refuse symlinked systemd directory
        target_dir = self.home / ".config"
        real_dir = self.base / "real_cfg"
        real_dir.mkdir()
        try:
            os.symlink(real_dir, target_dir, target_is_directory=True)
        except (NotImplementedError, OSError):
            return
        with self.assertRaises(ValueError):
            service.install_service(
                target="linux",
                dry_run=False,
                root=self.app_root,
                home_dir=self.home,
                python_exe=self.python_exe,
                platform_name="win32",
            )


class DeployPackagingTests(TestCase):
    def test_dockerfile_sanity(self):
        text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM python:3.12-slim", text)
        self.assertIn("ENV ", text)
        self.assertIn("CAD_WORKSPACE=/data", text)
        self.assertIn("VOLUME /data", text)
        self.assertIn("EXPOSE 8765", text)
        self.assertIn("USER cad", text)
        self.assertIn("HEALTHCHECK", text)
        self.assertIn("http://127.0.0.1:8765/auth/status", text)
        self.assertIn('"cad", "start", "--serve", "--bind", "0.0.0.0", "--port", "8765", "--no-open"', text)
        # No Node.js / npm installation steps
        lower = text.lower()
        self.assertNotIn("apt-get install -y nodejs", lower)
        self.assertNotIn("npm install", lower)

    def test_docker_compose_sanity(self):
        text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("cad-workshop:", text)
        self.assertIn("./data:/data", text)
        self.assertIn("CAD_WORKSPACE: /data", text)
        self.assertIn("127.0.0.1:8765:8765", text)
        self.assertIn("CAD_VAULT_PASSPHRASE", text)
        self.assertIn("CAD_PUBLIC_ORIGIN", text)
        self.assertIn("# caddy:", text)

    def test_caddyfile_and_deploy_readme_sanity(self):
        caddy = (ROOT / "deploy" / "Caddyfile.example").read_text(encoding="utf-8")
        self.assertIn("cad.example.com", caddy)
        self.assertIn("X-Forwarded-Proto", caddy)
        self.assertIn("flush_interval -1", caddy)

        readme = (ROOT / "deploy" / "README.md").read_text(encoding="utf-8")
        for needle in (
            "cad.example.com",
            "tailscale serve",
            "cad auth set-passphrase",
            "CAD_VAULT_PASSPHRASE",
            "cad service install",
            "cad service status",
            "cad service uninstall",
            "flush_interval -1",
            "tar -czf",
        ):
            self.assertIn(needle, readme)

    def test_privacy_verification_on_all_owned_files(self):
        owned = (
            ROOT / "Dockerfile",
            ROOT / "docker-compose.yml",
            ROOT / "deploy" / "Caddyfile.example",
            ROOT / "deploy" / "README.md",
            ROOT / "workshop" / "service.py",
            ROOT / "tests" / "test_service_and_deploy.py",
        )
        for path in owned:
            with self.subTest(path=str(path.relative_to(ROOT))):
                privacy.verify_text(path.read_bytes())
