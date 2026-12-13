"""Offline tests using two separate workspaces and a private bare test repository."""

import io
import json
import subprocess
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from workshop import backup, core, sync


class Projects(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)
        self.a = self.temp / "first machine"
        self.b = self.temp / "second machine"
        self.a.mkdir()
        self.b.mkdir()
        (self.b / "projects").mkdir()
        self.folder = core.new_project("building", "cabin", self.a / "projects")
        self.other = self.b / "projects/cabin"
        (self.folder / "references/survey.txt").write_text("private")
        (self.folder / "src/master.FCStd").write_bytes(b"model")
        (self.folder / "out").mkdir()
        (self.folder / "out/demo.pdf").write_bytes(b"plot")
        (self.folder / ".env").write_text("private")


class Backups(Projects):
    def test_private_snapshot_and_restore(self):
        (self.folder / "brief.md").write_text("work in progress")
        path = backup.backup(self.a, "cabin")
        with ZipFile(path) as z:
            self.assertEqual(
                set(z.namelist()),
                {"design.toml", "brief.md", "src/master.FCStd", "snapshot.json"},
            )
        self.assertEqual(backup.restore(self.b, path), self.other)
        self.assertEqual((self.other / "src/master.FCStd").read_bytes(), b"model")
        self.assertEqual((self.other / "brief.md").read_text(), "work in progress")
        self.assertFalse((self.other / ".git").exists())
        with self.assertRaisesRegex(ValueError, "already exists"):
            backup.restore(self.b, path)

    def test_explicit_references(self):
        archive = backup.backup(self.a, "cabin", True)
        backup.restore(self.b, archive)
        self.assertEqual((self.other / "references/survey.txt").read_text(), "private")

    def test_bad_archive_is_not_published(self):
        archive = backup.backup(self.a, "cabin")
        bad = self.temp / "wrong.zip"
        with ZipFile(archive) as z, ZipFile(bad, "w") as changed:
            for name in z.namelist():
                changed.writestr(
                    name, z.read(name) if name != "brief.md" else b"corrupt"
                )
        with self.assertRaisesRegex(ValueError, "checksum"):
            backup.restore(self.b, bad)
        self.assertFalse(self.other.exists())
        self.assertEqual(list((self.b / "projects").iterdir()), [])

    def test_no_escaping_paths_or_secrets(self):
        for path in (
            "src/../brief.md",
            "src/.env",
            "src/C:/temp",
            "src/COM1.FCStd",
            "references/dir\\name",
            "/tmp/test",
            "out/picture",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                backup.valid(path)
        (self.folder / "src/.secret").write_text("private")
        with self.assertRaises(ValueError):
            backup.backup(self.a, "cabin")


class Sync(Projects):
    def setUp(self):
        super().setUp()
        self.remote = self.temp / "storage with spaces.git"
        sync.git(self.temp, "init", "--bare", "-b", "main", str(self.remote))

    def action(self, cmd, root=None, **options):
        args = (
            dict(
                action=cmd,
                name="cabin",
                remote=str(self.remote),
                message="update cabin",
                include=[],
                json=True,
            )
            | options
        )
        stream = io.StringIO()
        with redirect_stdout(stream):
            sync.run(Namespace(**args), (root or self.a) / "projects")
        return json.loads(stream.getvalue())

    def pair(self):
        self.action("init")
        self.action("push")
        self.action("clone", self.b)

    def test_windows_toml_round_trip_preserves_bytes(self):
        path = self.folder / "design.toml"
        crlf = path.read_text(encoding="utf8").replace("\n", "\r\n").encode("utf8")
        self.assertTrue(crlf.endswith(b"\r\n"))
        path.write_bytes(crlf)
        self.pair()
        self.assertEqual((self.other / "design.toml").read_bytes(), crlf)
        lf = crlf.replace(b"\r\n", b"\n")
        (self.other / "design.toml").write_bytes(lf)
        self.action("push", self.b)
        self.action("pull")
        self.assertEqual(path.read_bytes(), lf)

    def test_sync_and_explicit_cad_masters(self):
        self.action("init")
        self.assertFalse(sync.git(self.remote, "branch", "--list"))
        self.assertIsNone(self.action("status")["revision"])
        out = self.action("push", include=["src/master.FCStd"])
        self.assertEqual(
            out["tracked"], ["brief.md", "design.toml", "src/master.FCStd"]
        )
        self.action("clone", self.b)
        self.assertEqual((self.other / "src/master.FCStd").read_bytes(), b"model")
        for name in ("out", ".env", "references/survey.txt"):
            self.assertFalse((self.other / name).exists())
        (self.other / "brief.md").write_text("revised brief")
        self.action("push", self.b)
        self.action("pull")
        self.assertEqual((self.folder / "brief.md").read_text(), "revised brief")
        self.assertEqual((self.folder / "references/survey.txt").read_text(), "private")
        self.assertEqual(self.action("status")["changes"], [])

    def test_simultaneous_edits_are_never_overwritten(self):
        self.pair()
        (self.folder / "brief.md").write_text("local")
        (self.other / "brief.md").write_text("elsewhere")
        self.action("push", self.b)
        with self.assertRaisesRegex(ValueError, "Local edits"):
            self.action("pull")
        with self.assertRaisesRegex(ValueError, "Remote has new edits"):
            self.action("push")
        self.assertEqual((self.folder / "brief.md").read_text(), "local")
        self.assertEqual(sync.git(self.remote, "show", "main:brief.md"), "elsewhere")

    def test_pull_stops_before_untracked_collision(self):
        self.pair()
        (self.other / "src/master.FCStd").write_bytes(b"another")
        self.action("push", self.b, include=["src/master.FCStd"])
        with self.assertRaisesRegex(ValueError, "untracked file"):
            self.action("pull")
        self.assertEqual((self.folder / "src/master.FCStd").read_bytes(), b"model")

    def test_private_github_required(self):
        with patch("subprocess.check_output") as query:
            for spec in (
                "wink-/cad-workshop",
                "bad",
                "-arg/name",
                "http://github.com/X/Y",
                "a:b@foo/b",
            ):
                with self.assertRaises(ValueError):
                    sync.remote_url(spec)
            query.assert_not_called()
            for owner, visibility in [
                ("owner/design", "PUBLIC"),
                ("other/design", "PRIVATE"),
            ]:
                query.return_value = json.dumps(
                    dict(visibility=visibility, nameWithOwner=owner)
                )
                with self.assertRaisesRegex(ValueError, "private"):
                    sync.remote_url("owner/design")
            query.return_value = json.dumps(
                dict(visibility="PRIVATE", nameWithOwner="Owner/design")
            )
            self.assertEqual(
                sync.remote_url("owner/design"), "https://github.com/owner/design.git"
            )
            query.side_effect = subprocess.CalledProcessError(1, "gh")
            with self.assertRaisesRegex(ValueError, "Cannot confirm"):
                sync.remote_url("owner/design")

    def test_existing_projects_and_nested_git_are_preserved(self):
        self.pair()
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.action("clone", self.b)
        with self.assertRaisesRegex(ValueError, "Existing Git"):
            self.action("init")
        with self.assertRaisesRegex(ValueError, "bare Git"):
            sync.remote_url(str(self.folder))
        with self.assertRaisesRegex(ValueError, "matching design"):
            self.action("clone", self.b, name="other")
        self.assertFalse((self.b / "projects/other").exists())

    def test_no_workshop_files_or_secrets(self):
        self.action("init")
        for path in [
            ".env",
            "references/survey.txt",
            "out/demo.pdf",
            "../brief.md",
            "src/../secret.py",
            "src/.git/config",
            "src/secret.pem",
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.action("push", include=[path])
        self.assertFalse(sync.git(self.remote, "branch", "--list"))
        sync.git(self.folder, "add", "--force", ".env")
        with self.assertRaises(ValueError):
            self.action("push")
        self.assertFalse(sync.git(self.remote, "branch", "--list"))

    def test_preexisting_unsafe_commit_is_not_sent(self):
        self.pair()
        sync.git(self.folder, "add", "--force", ".env")
        for changes in [(), ("rm", "--cached", ".env")]:
            if changes:
                sync.git(self.folder, *changes)
            sync.git(
                self.folder,
                "-c",
                "user.name=Workshop",
                "-c",
                "user.email=workshop@localhost",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-qm",
                "test",
            )
        with self.assertRaisesRegex(ValueError, "Unsupported project entry"):
            self.action("push")
        self.assertEqual(sync.git(self.remote, "rev-list", "--count", "main"), "1")

    def test_rejects_redirection(self):
        self.action("init")
        sync.git(
            self.folder,
            "remote",
            "set-url",
            "--push",
            "origin",
            "https://example.com/another.git",
        )
        with self.assertRaisesRegex(ValueError, "remote changed"):
            self.action("push")

    def test_linked_source_never_added(self):
        self.action("init")
        try:
            (self.folder / "src/link.dxf").symlink_to(self.folder / ".env")
        except OSError:
            self.skipTest("This system cannot create test links")
        with self.assertRaisesRegex(ValueError, "Linked"):
            self.action("push", include=["src/link.dxf"])
        with self.assertRaisesRegex(ValueError, "Linked"):
            backup.backup(self.a, "cabin")
