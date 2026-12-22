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

    def test_check_readonly_and_fix_incomplete_workspace(self):
        from workshop import workspace_check

        workspace.init(self.root)
        (self.personal / "out").rmdir()
        (self.personal / "profiles/local").rmdir()
        (self.personal / workspace.MARKER).unlink()
        stale_server = self.personal / ".cad/server.json"
        stale_server.write_text(
            json.dumps({"pid": 999999, "birth": 1.0, "port": 8123}),
            encoding="utf-8",
        )
        before = workspace_check.check(self.root)
        self.assertFalse(before["ok"])
        codes = {i["code"] for i in before["issues"]}
        self.assertTrue(
            {"missing_directory", "missing_marker", "stale_server_state"} <= codes
        )
        self.assertFalse((self.personal / "out").exists())
        self.assertFalse((self.personal / "profiles/local").exists())
        self.assertFalse((self.personal / workspace.MARKER).exists())
        self.assertTrue(stale_server.exists())

        after = workspace_check.check(self.root, fix=True)
        self.assertTrue(after["ok"])
        fixed_codes = {f["code"] for f in after["fixed"]}
        self.assertTrue(
            {"missing_directory", "missing_marker", "stale_server_state"} <= fixed_codes
        )
        self.assertTrue(stale_server.exists() is False)
        self.assertEqual(workspace.use(self.root, self.personal), self.personal)
        self.assertEqual(workspace.home(self.root), self.personal)

    def test_check_git_sync_prepares_and_preserves_custom_ignore(self):
        from workshop import workspace_check

        workspace.init(self.root)
        preview = workspace_check.check(self.root, git_sync=True)
        codes = {i["code"] for i in preview["issues"]}
        self.assertTrue(
            {"git_ignore_blocks_sync", "missing_gitattributes", "empty_required_dir"}
            <= codes
        )
        self.assertEqual(
            (self.personal / ".gitignore").read_text(encoding="utf-8"),
            workspace_check.DEFAULT_INIT_GITIGNORE,
        )
        self.assertFalse((self.personal / ".gitattributes").exists())

        fixed = workspace_check.check(self.root, fix=True, git_sync=True)
        self.assertTrue(fixed["ok"])
        ignore_text = (self.personal / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("/projects/*/out/", ignore_text)
        self.assertIn("/.cad/server.json", ignore_text)
        self.assertIn("*.toml text eol=lf", (self.personal / ".gitattributes").read_text(encoding="utf-8"))
        for rel in ("projects", "profiles/local", "out"):
            self.assertTrue((self.personal / rel / ".gitkeep").is_file())

        custom = "# custom\n/projects/\n"
        (self.personal / ".gitignore").write_text(custom, encoding="utf-8")
        res = workspace_check.check(self.root, fix=True, git_sync=True)
        self.assertEqual(
            (self.personal / ".gitignore").read_text(encoding="utf-8"), custom
        )
        self.assertTrue(
            any(
                i["code"] == "git_ignore_blocks_sync" and not i["fixable"]
                for i in res["issues"]
            )
        )

    def test_check_scans_projects_stale_lock_and_catalog(self):
        from workshop import machine, workspace_check
        from workshop.app import projects as app_projects

        workspace.init(self.root)
        projects_dir = self.personal / "projects"

        # 1. Valid built part project, then introduce CRLF drift to trigger Rebuild.
        good = core.new_project("part", "good-part", base=projects_dir)
        app_projects.build(good, machine.defaults())
        toml_path = good / "design.toml"
        raw_toml = toml_path.read_bytes()
        toml_path.write_bytes(
            raw_toml.replace(b"\r\n", b"\n")
            if b"\r\n" in raw_toml
            else raw_toml.replace(b"\n", b"\r\n")
        )
        lock = good / "out" / ".workshop-save"
        lock.mkdir()

        # 2. Mismatched name.
        mismatch = projects_dir / "folder-a"
        mismatch.mkdir()
        (mismatch / "design.toml").write_text(
            'name = "other-name"\nkind = "part"\n', encoding="utf-8"
        )

        # 3. Invalid TOML.
        bad_toml = projects_dir / "bad-toml"
        bad_toml.mkdir()
        (bad_toml / "design.toml").write_text("name = [broken\n", encoding="utf-8")

        # 4. Missing design.toml.
        missing = projects_dir / "no-design"
        missing.mkdir()

        # 5. Invalid project name.
        bad_name = projects_dir / "Bad Name"
        bad_name.mkdir()

        # 6. Linked project directory.
        link_target = self.base / "link-target"
        link_target.mkdir()
        fixtures.link_path(projects_dir / "linked-proj", link_target)

        # 7. Catalog sidecar warning (skips opening DB), then corrupt SQLite error once clean.
        wal = self.personal / ".cad/catalog.sqlite3-wal"
        wal.write_bytes(b"wal")
        corrupt_db = self.personal / ".cad/catalog.sqlite3"
        corrupt_db.write_bytes(b"not a sqlite database")

        result = workspace_check.check(self.root)
        self.assertFalse(result["ok"])
        by_code = {(i["target"], i["code"]) for i in result["issues"]}
        self.assertIn(("good-part", "stale_save_lock"), by_code)
        self.assertIn(("good-part", "stale_revision"), by_code)
        self.assertIn(("folder-a", "name_mismatch"), by_code)
        self.assertIn(("bad-toml", "invalid_toml"), by_code)
        self.assertIn(("no-design", "missing_design_toml"), by_code)
        self.assertIn(("Bad Name", "invalid_project_name"), by_code)
        self.assertIn(("linked-proj", "linked_path"), by_code)
        self.assertIn((".cad/catalog.sqlite3-wal", "sqlite_sidecar"), by_code)
        self.assertNotIn((".cad/catalog.sqlite3", "catalog_error"), by_code)
        self.assertTrue(wal.exists())
        wal.unlink()
        result = workspace_check.check(self.root)
        self.assertIn(
            (".cad/catalog.sqlite3", "catalog_error"),
            {(i["target"], i["code"]) for i in result["issues"]},
        )
        self.assertEqual(result["projects_needing_rebuild"], 1)
        self.assertEqual(result["projects_broken"], 5)

        # Fix stale lock and rebuild CRLF-drifted project.
        repaired = workspace_check.check(self.root, fix=True, rebuild=True)
        self.assertFalse(lock.exists())
        good_row = next(r for r in repaired["projects"] if r["name"] == "good-part")
        self.assertEqual(good_row["status"], "Current")
        self.assertTrue(good_row["ok"])

        # CLI returns exit code 1 when errors remain, 0 when JSON printed for clean workspace.
        from workshop.catalog import records as catalog_records

        builtin_items = catalog_records.builtin()
        parser = argparse.ArgumentParser()
        workspace.register(parser.add_subparsers(dest="command"))
        args = parser.parse_args(["workspace", "check", "--json"])
        stdout = io.StringIO()
        with (
            patch.object(core, "ROOT", self.root),
            patch.object(catalog_records, "builtin", return_value=builtin_items),
            redirect_stdout(stdout),
        ):
            self.assertEqual(workspace.run(args), 1)
        self.assertFalse(json.loads(stdout.getvalue())["ok"])

    def test_check_rebuilds_obsolete_review_drawing_without_changing_joinery(self):
        from workshop import wood, workspace_check
        from workshop.review import records

        workspace.init(self.root)
        project = self.personal / "projects/fixture"
        project.mkdir()
        source = project / "design.toml"
        source.write_text(
            """name = "fixture"
kind = "wood"
family = "workbench"
frame = "explicit"
units = "in"
currency = "USD"
material = "ply"
width_in = 16
depth_in = 12
height_in = 10.75
thickness_in = 0.75
[[extra_boards]]
id = "post"
material = "pine"
origin_in = [0,0,0]
size_in = [2,2,10]
role = "leg"
[[extra_panels]]
id = "cap"
material = "ply"
origin_in = [0,0,10]
size_in = [16,12,0.75]
role = "top"
""",
            encoding="utf8",
        )
        original = source.read_bytes()
        # Simulate a different generator version. Every saved hash still matches.
        with patch("workshop.wood.sheet.sheet", return_value=b"<svg/>"):
            first, _ = wood.build(project)
        initial = records.read(project)
        findings = records.describe(initial)["findings"]
        scan = workspace_check.check(self.root, fix=True)
        self.assertFalse(scan["ok"])
        self.assertEqual(scan["projects_needing_rebuild"], 1)
        self.assertEqual(scan["projects_validated"], 0)
        self.assertEqual(scan["projects_ready"], 0)
        self.assertEqual(scan["issues"][0]["code"], "validation_failed")
        self.assertIn("Incorrect review drawing", scan["issues"][0]["message"])
        self.assertEqual(records.history(project), [first.name])

        repaired = self.cli("check", "--project", "fixture", "--rebuild")
        self.assertEqual(repaired["projects_validated"], 1)
        self.assertEqual(repaired["projects_for_review"], 1)
        self.assertEqual(repaired["projects"][0]["status"], "Review")
        self.assertIn("NO_MACHINING", repaired["projects"][0]["review_codes"])
        self.assertEqual([f["code"] for f in repaired["fixed"]], ["rebuilt_project"])
        self.assertEqual(records.read(project, first.name).digest, initial.digest)
        self.assertEqual(records.describe(records.read(project))["findings"], findings)
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(self.cli("check", "--rebuild")["fixed"])
        self.assertEqual(len(records.history(project)), 2)

    def test_failed_revalidation_never_publishes_a_candidate(self):
        from workshop import machine, workspace_check
        from workshop.app import projects
        from workshop.parts import workflow
        from workshop.review import records

        workspace.init(self.root)
        folder = core.new_project("part", "spacer", base=self.personal / "projects")
        first = projects.build(folder, machine.defaults())
        self.assertEqual(projects.describe(folder)["status"], "Current")
        with patch.object(workflow, "validate", side_effect=ValueError("bad export")):
            result = workspace_check.check(self.root, rebuild=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["issues"][0]["code"], "rebuild_failed")
        self.assertFalse(result["fixed"])
        self.assertEqual(result["projects_validated"], 0)
        self.assertEqual(records.history(folder), [first.name])
        self.assertEqual(workflow.validate(folder)[0], first)

    def test_check_explicit_path_uses_its_own_profile_and_keeps_saved_choice(self):
        from workshop import workspace_check
        from workshop.parts import catalog, workflow
        from workshop.review import records

        workspace.init(self.root)
        other = workspace.init(self.root, self.base / "other workspace")
        folder = core.new_project("part", "pin", base=other / "projects")
        profile = other / "profiles/local/fixture-pla.toml"
        profile.write_bytes((catalog.PROFILES / "print/generic-pla.toml").read_bytes())
        with patch.object(core, "ROOT", self.root):
            initial, _ = workflow.build(folder, "fixture-pla")
            workspace.use(self.root, self.personal)
            result = workspace_check.check(self.root, other)
            self.assertEqual(result["projects_validated"], 1)
            self.assertEqual(catalog.profile_directory("local"), self.personal / "profiles/local")
            # A missing profile must never silently switch to the station default.
            profile.rename(self.personal / "profiles/local/fixture-pla.toml")
            result = workspace_check.check(self.root, other, rebuild=True)
            self.assertFalse(result["ok"])
            self.assertEqual(result["projects_validated"], 0)
            self.assertIn("fixture-pla", result["issues"][0]["message"])
            self.assertEqual(records.history(folder), [initial.name])
            self.assertEqual(workspace.home(self.root), self.personal)

    def test_scoped_rebuild_rejects_unknown_names_and_partial_git_checks(self):
        from workshop import workspace_check

        workspace.init(self.root)
        root = self.personal / "projects"
        one, two, other = [core.new_project("part", n, base=root) for n in ("one", "two", "other")]
        for names in ([], ["../other"], ["one", "missing"]):
            with self.assertRaises(ValueError):
                workspace_check.check(self.root, rebuild=True, projects=names)
        with self.assertRaisesRegex(ValueError, "full workspace"):
            workspace_check.check(self.root, projects=["one"], git_sync=True)
        self.assertFalse(list((one / "out").glob("build-*")))
        result = self.cli("check", "--project", "two", "--project", "one", "--rebuild")
        self.assertEqual(result["projects_checked"], 2)
        self.assertEqual(result["projects_validated"], 2)
        self.assertTrue(list((two / "out").glob("build-*")))
        self.assertFalse(list((other / "out").glob("build-*")))

    def test_check_git_sync_upload_preflight(self):
        from workshop import workspace_check
        from workshop.app import lifecycle

        workspace.init(self.root)
        # Prepare clean git-sync config and init a git repo inside the temp workspace.
        self.assertTrue(workspace_check.check(self.root, fix=True, git_sync=True)["ok"])
        # Preserve empty Git config values after other tests restore os.environ on Windows.
        subprocess.check_call(
            ["git", "-C", str(self.personal), "init", "-q"],
            env=os.environ.copy(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.check_call(
            [
                "git",
                "-C",
                str(self.personal),
                "remote",
                "add",
                "origin",
                "https://github.com/wink-/cad-workshop.git",
            ],
            env=os.environ.copy(),
        )

        # 1. Nested .git repo inside a project folder.
        nested_dir = self.personal / "projects" / "nested-proj"
        (nested_dir / ".git").mkdir(parents=True)
        (nested_dir / "design.toml").write_text(
            'name = "nested-proj"\nkind = "part"\n', encoding="utf-8"
        )

        # 2. Secret filename (force-check with non-ignored name) and secret content.
        env_secret = nested_dir / "credentials.json"
        env_secret.write_text('{"note": "placeholder"}\n', encoding="utf-8")
        token_value = "ghp_" + ("a" * 24)
        pem_header = "-----BEGIN " + "RSA " + "PRIVATE KEY-----"
        cred_url = "https://u" + ":pw@" + "example.org/x"
        secret_file = self.personal / "projects" / "nested-proj" / "notes.txt"
        secret_file.write_text(
            f"{token_value}\n{pem_header}\n{cred_url}\n", encoding="utf-8"
        )

        # 3. Large & oversized files (using patched thresholds).
        large_file = self.personal / "projects" / "nested-proj" / "medium.bin"
        large_file.write_bytes(b"\0" * 1200)
        huge_file = self.personal / "projects" / "nested-proj" / "huge.bin"
        huge_file.write_bytes(b"\0" * 2400)

        # 4. OS junk file (remove from .gitignore temporarily to verify warning).
        ignore_path = self.personal / ".gitignore"
        orig_ignore = ignore_path.read_text(encoding="utf-8")
        ignore_path.write_text(
            orig_ignore.replace(".DS_Store\n", ""), encoding="utf-8"
        )
        junk = self.personal / "projects" / "nested-proj" / ".DS_Store"
        junk.write_bytes(b"junk")

        # 5. Live Studio + SQLite WAL sidecar under --git-sync.
        cat_db = self.personal / ".cad" / "catalog.sqlite3"
        cat_wal = self.personal / ".cad" / "catalog.sqlite3-wal"
        from workshop.catalog import ledger, records as catalog_records

        ledger.load(cat_db, catalog_records.builtin(), events=[])
        cat_db.touch()
        cat_wal.write_bytes(b"wal")
        server_json = self.personal / ".cad" / "server.json"
        server_json.write_text(
            json.dumps({"pid": os.getpid(), "birth": 1.0, "port": 8123}),
            encoding="utf-8",
        )

        with (
            patch.object(workspace_check, "_WARN_FILE_BYTES", 1024),
            patch.object(workspace_check, "_BLOCK_FILE_BYTES", 2048),
            patch.object(lifecycle, "is_running", return_value=True),
        ):
            res = workspace_check.check(self.root, git_sync=True)

        self.assertFalse(res["ok"])
        self.assertTrue(res["git_upload_checked"])
        codes = {(i["target"], i["code"], i["severity"]) for i in res["issues"]}
        self.assertIn(("origin", "public_remote", "error"), codes)
        self.assertIn(("projects/nested-proj", "nested_git_repo", "error"), codes)
        self.assertIn(("projects/nested-proj/credentials.json", "secret_file", "error"), codes)
        self.assertIn(("projects/nested-proj/notes.txt", "secret_detected", "error"), codes)
        self.assertIn(("projects/nested-proj/medium.bin", "large_file", "warning"), codes)
        self.assertIn(("projects/nested-proj/huge.bin", "oversized_file", "error"), codes)
        self.assertIn(("projects/nested-proj/.DS_Store", "os_junk_file", "warning"), codes)
        self.assertIn((".cad/server.json", "studio_running", "error"), codes)
        self.assertIn((".cad/catalog.sqlite3-wal", "sqlite_sidecar", "error"), codes)
        self.assertTrue(cat_wal.exists())
        # Never echo secret values in messages.
        all_messages = " ".join(i["message"] for i in res["issues"])
        self.assertNotIn(token_value, all_messages)
        self.assertNotIn(cred_url, all_messages)

        # Clean up all blockers and verify private remote passes cleanly.
        subprocess.check_call(
            [
                "git",
                "-C",
                str(self.personal),
                "remote",
                "set-url",
                "origin",
                "https://github.com/example/my-private-cad.git",
            ],
            env=os.environ.copy(),
        )
        import shutil

        shutil.rmtree(nested_dir / ".git")
        env_secret.unlink()
        secret_file.unlink()
        large_file.unlink()
        huge_file.unlink()
        junk.unlink()
        cat_wal.unlink(missing_ok=True)
        cat_db.unlink(missing_ok=True)
        server_json.unlink()
        ignore_path.write_text(orig_ignore, encoding="utf-8")

        clean = workspace_check.check(self.root, git_sync=True)
        self.assertTrue(clean["ok"], clean["issues"])
        self.assertEqual(clean["issues"], [])
