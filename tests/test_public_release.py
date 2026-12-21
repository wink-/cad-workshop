"""Guard public source boundaries and exercise a separate station."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from contextlib import chdir

from setup import privacy
from workshop import backup, catalog, core, workspace
from workshop.parts import catalog as printers
from workshop.review import records


class PublicSourceTests(TestCase):
    def test_path_policy(self):
        for name in (
            ".agents/unreviewed",
            ".agents/unreviewed.json",
            "projects/fixture/design.toml",
            ".cad/settings.json",
            "profiles/local/desk.toml",
            "tests/.env.local",
            "examples/kit/part.step",
            "docs/out/path.md",
            "library/sources/gear.pdf",
            "workshop/app/unreviewed.js",
            "local.py",
            "examples/private/report.py",
        ):
            self.assertFalse(privacy.path_ok(name), name)
        for name in (
            ".agents/environment.json",
            ".agents/plugins/marketplace.json",
            ".agents/setup",
            ".antigravity-plugin/plugin.json",
            ".claude-plugin/plugin.json",
            ".claude-plugin/marketplace.json",
            "README.md",
            "roadmap.md",
            "Dockerfile",
            "docker-compose.yml",
            "deploy/Caddyfile.example",
            "deploy/README.md",
            "deploy/supabase-schema.sql",
            "plugin.json",
            "mcp.json",
            "mcp_config.json",
            ".mcp.json",
            "hooks.json",
            "hooks/hooks.json",
            "hooks/pre_tool_use.py",
            "agents/cad-reviewer.md",
            "rules/AGENTS.md",
            "assets/logo.svg",
            "projects/README.md",
            "workshop/core.py",
            "workshop/app/app.js",
            "workshop/app/viewer.js",
            "workshop/app/js/agent.js",
            "workshop/app/js/api.js",
            "workshop/app/js/engines.js",
            "workshop/app/js/shared.js",
            "workshop/app/js/table.js",
            "workshop/app/js/turns.js",
            "workshop/app/js/ui.js",
            "workshop/app/js/views/benchmarks.js",
            "workshop/app/js/views/cloud-gpu.js",
            "workshop/app/js/views/design.js",
            "workshop/app/js/views/engineering.js",
            "workshop/app/js/views/fleet.js",
            "workshop/app/js/views/home.js",
            "workshop/app/js/views/motion.js",
            "workshop/app/motion.css",
            "workshop/app/zen.css",
            "workshop/app/js/views/packet.js",
            "workshop/app/js/views/settings-view.js",
            "workshop/app/js/views/zen.js",
            "workshop/app/js/views/zen-calibration.js",
            "workshop/app/js/views/zen-design.js",
            "workshop/app/js/views/zen-engine-dialog.js",
            "workshop/app/js/views/zen-fff.js",
            "workshop/app/js/views/zen-instructions.js",
            "workshop/app/js/views/zen-intake.js",
            "workshop/app/js/views/zen-state.js",
            "workshop/app/js/studio-materials.js",
            "workshop/app/js/studio-render.js",
            "workshop/app/vendor/three.core.min.js",
            "workshop/app/vendor/three.module.min.js",
            "workshop/app/vendor/OrbitControls.js",
            "workshop/app/vendor/RoomEnvironment.js",
            "workshop/app/vendor/VENDOR.md",
            "examples/shed/shed.toml",
            "examples/electronics/controller.kicad_pcb",
        ):
            self.assertTrue(privacy.path_ok(name), name)
        with self.assertRaises(ValueError):
            list(privacy.entries(b"120000 blob bad\tdocs/link.md\0", False))

    def test_only_reviewed_assembly_json_is_publishable(self):
        script = "examples/assembly/swing.json"
        for staged, header in ((True, "100644 abc 0"), (False, "100644 blob abc")):
            with self.subTest(staged=staged):
                entry = f"{header}\t{script}\0".encode()
                self.assertEqual(list(privacy.entries(entry, staged)), [("abc", script)])
                with self.assertRaises(ValueError):
                    privacy.verify_blob(b"data\0secret", script, "abc", staged=staged)
        for name in (
            "examples/assembly/inspection.json",
            "examples/assembly/out/swing.json",
            "examples/other/swing.json",
        ):
            self.assertFalse(privacy.path_ok(name), name)

    def test_identities_and_sensitive_text(self):
        private = b"tester" + b"@" + b"example.org"
        relay = b"123+tester@users.noreply.github.com"
        privacy.verify_identity(b"Test <" + relay + b"> 1111111111 +0000")
        with self.assertRaises(ValueError):
            privacy.verify_identity(b"Test <" + private + b"> 1111111111 +0000")
        for raw in (
            private,
            b"/" + b"home" + b"/person",
            b"data\x00secret",
            b"gh" + b"p_" + b"x" * 35,
            b"-----BEGIN " + b"PRIVATE KEY-----",
        ):
            with self.assertRaises(ValueError):
                privacy.verify_text(raw)

    def test_deleted_secret_still_fails_in_history(self):
        with TemporaryDirectory() as d:
            root = Path(d)

            def git(*args):
                subprocess.run(
                    [
                        "git",
                        "-c",
                        "user.name=Test",
                        "-c",
                        "user.email=123+test@users.noreply.github.com",
                        "-c",
                        "commit.gpgSign=false",
                        *args,
                    ],
                    cwd=root,
                    env=os.environ.copy(),
                    check=True,
                    capture_output=True,
                )

            git("init", "-q")
            p = root / "README.md"
            p.write_text("unsafe" + "@" + "example.org", encoding="utf8")
            git("add", "README.md")
            git("commit", "-qm", "Draft")
            p.write_text("Generic example", encoding="utf8")
            git("commit", "-qam", "Replace text")
            with chdir(root), patch.dict(os.environ, {
                "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "test.empty",
                "GIT_CONFIG_VALUE_0": "",
            }):
                # Restoring a Windows environment can drop empty inherited values.
                with patch.dict(os.environ, {"TEST_CONFIG": "1"}):
                    pass
                self.assertEqual(privacy.git("config", "--get", "test.empty").strip(), b"")
                privacy.verify_objects({privacy.git("rev-parse", "HEAD:README.md").decode().strip(): "README.md"})
            result = subprocess.run(
                [sys.executable, "-I", privacy.__file__],
                cwd=root,
                env=os.environ.copy(),
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Personal email", result.stderr)
            self.assertNotIn(b"unsafe", result.stderr)


class StationIntegration(TestCase):
    def test_personal_files_do_not_enter_source_checkout(self):
        with TemporaryDirectory(prefix="workshop paths ") as tmp:
            base = Path(tmp).resolve()
            app = base / "checkout"
            app.mkdir()
            data = workspace.init(app)
            profiles = app / "profiles"
            (profiles / "print").mkdir(parents=True)
            default = printers.PROFILES / "print" / "generic-pla.toml"
            (profiles / "print" / default.name).write_bytes(default.read_bytes())
            (app / "templates").mkdir()
            (app / "templates" / "part.md").write_bytes(
                (core.ROOT / "templates/part.md").read_bytes()
            )
            parser = argparse.ArgumentParser()
            catalog.register(parser.add_subparsers(dest="command"))
            with patch.object(printers, "PROFILES", profiles):
                sample = printers.profile("generic-pla")
                target = printers.save_local("sample", sample, "# Example only")
                self.assertEqual(target, data / "profiles/local/sample.toml")
                self.assertEqual(printers.profile("sample"), sample)
            with patch.object(core, "ROOT", app):
                part = core.new_project("part", "spacer")
                self.assertEqual(part, data / "projects/spacer")
                self.assertEqual(core.project("spacer"), part)
                self.assertEqual(records.project("spacer"), part)
                archive = backup.backup(core.data_root(), "spacer")
                self.assertTrue(archive.is_relative_to(data))
            catalog.execute(
                parser.parse_args(
                    ["catalog", "receive", "M4", "fasteners", "--location", "shelf"]
                ),
                workspace.home(app),
            )
            self.assertTrue((data / ".cad/catalog.sqlite3").exists())
            for path in [
                "projects",
                ".cad/catalog.sqlite3",
                "profiles/local",
                ".cad/backups",
            ]:
                self.assertFalse((app / path).exists())
            selector = json.loads(
                (app / ".cad/workspace.json").read_text(encoding="utf8")
            )
            self.assertEqual(Path(selector["path"]), data)
