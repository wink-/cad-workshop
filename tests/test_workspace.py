"""Self-contained checks for explicit and sibling data roots."""

import argparse
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests import fixtures
from workshop import core, workspace


class PersonalWorkspaceTest(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="private workspace ")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "workshop app"
        self.root.mkdir()
        self.personal = self.base / "cad-workshop-personal"
        self.selector = self.root / ".cad/workspace.json"

    def cli(self, *argv):
        parser = argparse.ArgumentParser()
        workspace.register(parser.add_subparsers(dest="command"))
        args = parser.parse_args(["workspace", *argv, "--json"])
        stdout = io.StringIO()
        with patch.object(core, "ROOT", self.root), redirect_stdout(stdout):
            self.assertEqual(workspace.run(args), 0)
        return json.loads(stdout.getvalue())

    def test_show_never_creates_or_guesses_a_workspace(self):
        self.assertEqual(workspace.home(self.root), self.root)
        self.assertEqual(self.cli("show")["mode"], "local")
        self.assertEqual(list(self.root.iterdir()), [])
        self.personal.mkdir()
        (self.personal / "projects").mkdir()
        self.assertEqual(workspace.home(self.root), self.root)
        with self.assertRaises(ValueError):
            workspace.use(self.root, self.personal)
        with self.assertRaises(ValueError):
            workspace.init(self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_redirected_cli_preserves_unicode_workspace_path(self):
        target = self.base / "atelier \u00e9tude \u6848\u4f8b"
        (target / "projects").mkdir(parents=True)
        result = subprocess.run(
            [sys.executable, "-Es", "-X", "utf8=0", "-m", "workshop", "workspace", "show"],
            cwd=core.ROOT,
            env={**os.environ, "CAD_WORKSPACE": str(target)},
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(target.name, result.stdout.decode("utf-8"))
        self.assertEqual(list((target / "projects").iterdir()), [])

    def test_create_and_select_without_copying_or_git(self):
        (self.root / "projects").mkdir()
        source = self.root / "projects/private-design"
        source.write_text("data", encoding="utf8")
        result = self.cli("init")
        self.assertEqual(result, self.cli("show"))
        self.assertEqual(result["mode"], "selected")
        self.assertEqual(Path(result["projects"]), self.personal / "projects")
        self.assertEqual(workspace.home(self.root), self.personal)
        self.assertEqual(
            json.loads(self.selector.read_text(encoding="utf8")),
            {"schema": 1, "path": str(self.personal)},
        )
        self.assertEqual(source.read_text(encoding="utf8"), "data")
        for directory in ("projects", "out", "profiles/local"):
            self.assertEqual(list((self.personal / directory).iterdir()), [])
        self.assertFalse((self.personal / ".git").exists())
        self.assertIn(
            "/.cad/", (self.personal / ".gitignore").read_text(encoding="utf8")
        )
        marker = self.personal / ".cad/personal.json"
        self.assertEqual(
            json.loads(marker.read_text(encoding="utf8")),
            {"schema": 1, "kind": "cad-workshop-personal"},
        )
        with self.assertRaises(ValueError):
            workspace.init(self.root)
        self.assertEqual(workspace.home(self.root), self.personal)

    def test_discovery_respects_private_data(self):
        workspace.init(self.root)
        self.selector.unlink()
        (self.root / "projects").mkdir()
        (self.root / "projects/README.md").touch()
        (self.root / "profiles/local").mkdir(parents=True)
        self.assertEqual(self.cli("show")["mode"], "sibling")
        self.assertFalse(self.selector.exists())
        for name in (
            "projects/brief.md",
            ".cad/catalog.sqlite3",
            "profiles/local/material.toml",
        ):
            with self.subTest(name=name):
                path = self.root / name
                path.touch()
                self.assertEqual(workspace.home(self.root), self.root)
                path.unlink()
                self.assertEqual(workspace.home(self.root), self.personal)
        (self.root / "projects/bench").mkdir()
        self.assertEqual(workspace.home(self.root), self.root)
        workspace.use(self.root, self.personal)
        self.assertEqual(workspace.home(self.root), self.personal)

    def test_core_and_review_follow_switch(self):
        from workshop.review import records

        (self.root / "templates").mkdir()
        (self.root / "templates/part.md").write_text("test brief", encoding="utf8")
        workspace.init(self.root)
        with patch.object(core, "ROOT", self.root):
            first = core.new_project("part", "fixture")
            self.assertEqual(first, self.personal / "projects/fixture")
            self.assertEqual(records.project("fixture"), first)
            second = workspace.init(self.root, self.base / "another")
            with self.assertRaises(ValueError):
                core.project("fixture")
            self.assertEqual(
                core.new_project("part", "fixture"), second / "projects/fixture"
            )
            workspace.use(self.root, self.personal)
            self.assertEqual(core.project("fixture"), first)
            self.assertFalse((self.root / "projects").exists())

    def test_switch_and_repair_missing_target(self):
        workspace.init(self.root)
        second = self.base / "private data"
        self.assertEqual(self.cli("init", "../private data")["path"], str(second))
        second.rename(self.base / "moved")
        with self.assertRaises(ValueError):
            workspace.home(self.root)
        self.assertFalse(second.exists())
        self.cli("use", str(self.personal))
        self.assertEqual(workspace.home(self.root), self.personal)
        self.assertEqual(self.cli("use", "../moved")["mode"], "selected")
        self.assertEqual(workspace.home(self.root), self.base / "moved")

    def test_strict_config_and_marker(self):
        workspace.init(self.root)
        for raw in (
            "null",
            "{",
            "[]",
            '{"path":"../x","schema":1}',
            '{"path":"/","path":"/","schema":1}',
            json.dumps({"path": str(self.personal), "schema": True}),
            json.dumps({"path": str(self.personal), "schema": 1, "extra": 0}),
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.selector.write_text(raw, encoding="utf8")
                workspace.home(self.root)
        workspace.use(self.root, self.personal)
        marker = self.personal / workspace.MARKER
        marker.write_text('{"schema":1,"kind":"other"}', encoding="utf8")
        with self.assertRaises(ValueError):
            workspace.home(self.root)
        self.selector.unlink()
        with self.assertRaises(ValueError):
            workspace.home(self.root)

    def test_no_overlap_or_application_targets(self):
        other = self.base / "another checkout"
        (other / "workshop").mkdir(parents=True)
        (other / "workshop/__main__.py").touch()
        for path in (self.root, self.base, self.root / "projects/new", other / "data"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                workspace.init(self.root, path)
        workspace.init(self.root)
        with self.assertRaises(ValueError):
            workspace.init(self.root, self.personal / "nested")
        self.assertFalse((self.personal / "nested").exists())
        (self.personal / "workshop").mkdir()
        (self.personal / "workshop/__main__.py").touch()
        with self.assertRaises(ValueError):
            workspace.home(self.root)

    def test_incomplete_workspace_does_not_fall_back(self):
        workspace.init(self.root)
        (self.personal / "profiles/local").rmdir()
        with self.assertRaises(ValueError):
            workspace.home(self.root)
        self.assertFalse((self.personal / "profiles/local").exists())

    def test_no_linked_paths(self):
        workspace.init(self.root)
        alias = self.base / "alias"
        fixtures.link_path(alias, self.personal)
        with self.assertRaises(ValueError):
            workspace.use(self.root, alias)
        with self.assertRaises(ValueError):
            workspace.init(self.root, alias / ".." / "other")
        (self.personal / "projects").rmdir()
        fixtures.link_path(self.personal / "projects", self.base)
        with self.assertRaises(ValueError):
            workspace.home(self.root)

    def test_dangling_selector(self):
        workspace.init(self.root)
        self.selector.unlink()
        fixtures.link_path(self.selector, self.base / "missing")
        with self.assertRaises(ValueError):
            workspace.home(self.root)

    def test_refuse_hardlinked_selector(self):
        workspace.init(self.root)
        os.link(self.selector, self.root / "other-file")
        with self.assertRaises(ValueError):
            workspace.home(self.root)
        with self.assertRaises(ValueError):
            workspace.use(self.root, self.personal)

    def test_failed_switch_keeps_pointer(self):
        workspace.init(self.root)
        current = self.selector.read_bytes()
        with (
            patch("workshop.workspace.os.replace", side_effect=OSError("busy")),
            self.assertRaises(OSError),
        ):
            workspace.init(self.root, self.base / "second")
        self.assertEqual(self.selector.read_bytes(), current)
        self.assertEqual(list(self.selector.parent.iterdir()), [self.selector])

    def test_permission_error_surfaces_actionable_remediation_on_cli_only(self):
        from workshop import __main__ as cli_main
        from workshop.review import server

        workspace.init(self.root)
        with patch.object(
            Path, "lstat", side_effect=PermissionError(13, "Access is denied")
        ):
            with self.assertRaises(PermissionError) as ctx:
                workspace.show(self.root)
            msg = str(ctx.exception)
            self.assertIn("cad workspace use PATH", msg)
            self.assertIn("ownership/ACLs", msg)

            srv = server.Server(studio=True)
            mcp_reply = srv.call("list_projects", {})
            self.assertTrue(mcp_reply["isError"])
            self.assertIn("Workspace unavailable", mcp_reply["content"][0]["text"])
            self.assertNotIn("Access is denied", mcp_reply["content"][0]["text"])
            self.assertNotIn(str(self.base), mcp_reply["content"][0]["text"])

        with patch(
            "workshop.workspace._discover",
            side_effect=PermissionError(13, "Access is denied"),
        ):
            report = core.doctor([], "generic-pla")
            self.assertFalse(report["ok"])
            self.assertTrue(
                any("cad workspace use PATH" in row["detail"] for row in report["checks"])
            )
            with patch("sys.argv", ["cad", "status"]), self.assertRaises(
                PermissionError
            ) as status_ctx:
                cli_main.main()
            self.assertIn("cad workspace use PATH", str(status_ctx.exception))

    def test_cad_workspace_env_override_and_safety(self):
        workspace.init(self.root)
        env_ws = self.base / "env-workspace"
        env_ws.mkdir()
        with patch.dict(os.environ, {"CAD_WORKSPACE": str(env_ws)}):
            shown = self.cli("show")
            self.assertEqual(shown["mode"], "env")
            self.assertEqual(Path(shown["path"]), env_ws)
            self.assertEqual(workspace.home(self.root), env_ws)
            self.assertEqual(list(env_ws.iterdir()), [])

        for bad in (
            "relative/path",
            str(env_ws / ".." / "escape"),
            str(self.base / "does-not-exist"),
            str(self.root / "inside"),
        ):
            with patch.dict(os.environ, {"CAD_WORKSPACE": bad}):
                with self.assertRaises(ValueError):
                    workspace.home(self.root)

        linked_ws = self.base / "linked-ws"
        fixtures.link_path(linked_ws, env_ws)
        with patch.dict(os.environ, {"CAD_WORKSPACE": str(linked_ws)}):
            with self.assertRaises(ValueError):
                workspace.home(self.root)

        bad_projects = env_ws / "projects"
        other_dir = self.base / "other-dir"
        other_dir.mkdir()
        fixtures.link_path(bad_projects, other_dir)
        with patch.dict(os.environ, {"CAD_WORKSPACE": str(env_ws)}):
            with self.assertRaises(ValueError):
                workspace.home(self.root)
