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
            "projects/fixture/design.toml",
            ".cad/settings.json",
            "profiles/local/desk.toml",
            "tests/.env.local",
            "examples/kit/part.step",
            "docs/out/path.md",
            "library/sources/gear.pdf",
            "examples/private/report.py",
            "arsenal/finds.toml",
            "examples/assembly/out/swing.json",
            ".envrc",
            "deploy/.env-backup",
        ):
            self.assertFalse(privacy.path_ok(name), name)
        for name in (
            "README.md",
            "roadmap.md",
            "projects/README.md",
            ".env.example",
            "workshop/core.py",
            "workshop/arsenal/schema.py",
            "workshop/app/app.js",
            "workshop/app/new_module.js",
            "examples/assembly/swing.json",
            "examples/electronics/controller.kicad_pcb",
            "integrations/baku_scene.js",
        ):
            self.assertTrue(privacy.path_ok(name), name)
        with self.assertRaises(ValueError):
            list(privacy.entries(b"120000 blob bad\tdocs/link.md\0", False))

    def test_verify_text_filters_private_content_and_allows_relays(self):
        for allowed in (
            b"git" + b"@github.com",
            b"123+tester" + b"@users.noreply.github.com",
            b"cursoragent" + b"@cursor.com",
            b"noreply" + b"@anthropic.com",
        ):
            privacy.verify_text(allowed)
        for raw in (
            b"tester" + b"@" + b"example.org",
            b"/" + b"home" + b"/person",
            b"C:\\" + b"Users" + b"\\person\\doc.txt",
            b"data\x00secret",
            b"gh" + b"p_" + b"x" * 35,
            b"-----BEGIN " + b"PRIVATE KEY-----",
        ):
            with self.assertRaises(ValueError):
                privacy.verify_text(raw)
        secret_term = "SampleSecretAlias"
        with self.assertRaisesRegex(ValueError, "Blocked local term") as ctx:
            privacy.verify_text(
                f"authored by {secret_term.lower()}".encode("utf-8"),
                extra_terms=(secret_term,),
            )
        self.assertNotIn(secret_term.lower(), str(ctx.exception).lower())

    def test_checks_tracked_staged_and_local_terms_without_scanning_history(self):
        with TemporaryDirectory() as d:
            root = Path(d)

            def git(*args, email="cursoragent" + "@" + "cursor.com", name="Cursor Agent"):
                subprocess.run(
                    [
                        "git",
                        "-c",
                        f"user.name={name}",
                        "-c",
                        f"user.email={email}",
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
            p.write_text("unsafe" + "@" + "example.org", encoding="utf-8")
            git("add", "README.md")
            git("commit", "-qm", "Draft")

            failed = subprocess.run(
                [sys.executable, "-I", privacy.__file__],
                cwd=root,
                env=os.environ.copy(),
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn(b"Personal email", failed.stderr)
            self.assertNotIn(b"unsafe", failed.stderr)

            p.write_text("Generic example", encoding="utf-8")
            git("commit", "-qam", "Replace text")
            with chdir(root), patch.dict(
                os.environ,
                {
                    "GIT_CONFIG_COUNT": "1",
                    "GIT_CONFIG_KEY_0": "test.empty",
                    "GIT_CONFIG_VALUE_0": "",
                },
            ):
                # Restoring a Windows environment can drop empty inherited values.
                with patch.dict(os.environ, {"TEST_CONFIG": "1"}):
                    pass
                self.assertEqual(
                    privacy.git("config", "--get", "test.empty").strip(), b""
                )
                privacy.verify_objects(
                    {
                        privacy.git("rev-parse", "HEAD:README.md").decode().strip(): (
                            "README.md"
                        )
                    }
                )
            passed = subprocess.run(
                [sys.executable, "-I", privacy.__file__],
                cwd=root,
                env=os.environ.copy(),
                capture_output=True,
                check=False,
            )
            self.assertEqual(passed.returncode, 0, passed.stderr)

            # Optional local .cad/blocked-terms.txt blocks tracked files and commit messages.
            term = "LocalOnlyName"
            cad_dir = root / ".cad"
            cad_dir.mkdir()
            (cad_dir / "blocked-terms.txt").write_text(
                f"# local private terms\n\n{term}\n", encoding="utf-8"
            )
            clean_msg = root / "clean.txt"
            clean_msg.write_text("Normal commit message\n", encoding="utf-8")
            blocked_msg = root / "blocked.txt"
            blocked_msg.write_text(f"Note about {term.lower()}\n", encoding="utf-8")
            msg_ok = subprocess.run(
                [sys.executable, "-I", privacy.__file__, "--message", str(clean_msg)],
                cwd=root,
                env=os.environ.copy(),
                capture_output=True,
                check=False,
            )
            self.assertEqual(msg_ok.returncode, 0, msg_ok.stderr)
            msg_bad = subprocess.run(
                [sys.executable, "-I", privacy.__file__, "--message", str(blocked_msg)],
                cwd=root,
                env=os.environ.copy(),
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(msg_bad.returncode, 0)
            self.assertIn(b"Blocked local term", msg_bad.stderr)
            self.assertNotIn(term.lower().encode(), msg_bad.stderr.lower())

            p.write_text(f"Mentions {term.lower()}\n", encoding="utf-8")
            git("add", "README.md")
            staged_bad = subprocess.run(
                [sys.executable, "-I", privacy.__file__, "--staged"],
                cwd=root,
                env=os.environ.copy(),
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(staged_bad.returncode, 0)
            self.assertIn(b"Blocked local term", staged_bad.stderr)
            self.assertNotIn(term.lower().encode(), staged_bad.stderr.lower())

            p.write_text("Generic example\n", encoding="utf-8")
            git("add", "README.md")
            staged_ok = subprocess.run(
                [sys.executable, "-I", privacy.__file__, "--staged"],
                cwd=root,
                env=os.environ.copy(),
                capture_output=True,
                check=False,
            )
            self.assertEqual(staged_ok.returncode, 0, staged_ok.stderr)
            git("commit", "-qm", "Keep clean")
            tracked_ok = subprocess.run(
                [sys.executable, "-I", privacy.__file__],
                cwd=root,
                env=os.environ.copy(),
                capture_output=True,
                check=False,
            )
            self.assertEqual(tracked_ok.returncode, 0, tracked_ok.stderr)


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
