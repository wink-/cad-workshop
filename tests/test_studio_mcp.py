"""Studio MCP discovery tools are read-only, path-free and backwards compatible."""

import argparse
import json
import re
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from setup import privacy
from tests import fixtures
from workshop import core, machine, wood
from workshop.app import assistant, projects as app_projects
from workshop.parts import catalog, design
from workshop.review import server


def unpack(reply):
    if reply["isError"]:
        raise AssertionError(reply)
    return json.loads(reply["content"][0]["text"])


def fake_home_path(*parts):
    return "/" + "home" + "/" + "/".join(("alice", *parts))


def fake_win_path(*parts):
    return "C:\\" + "Users\\" + "\\".join(("alice", *parts))


def fake_secret(kind="openai"):
    if kind == "openai":
        return "sk-" + "proj-" + "a" * 24
    if kind == "github":
        return "gh" + "p_" + "b" * 24
    return "AI" + "za" + "c" * 24


class StudioMCPConfigTests(TestCase):
    def test_missing_name_and_studio_exits_cleanly_with_usage_error(self):
        parser = argparse.ArgumentParser(prog="cad")
        server.register(parser.add_subparsers(dest="command"))
        for argv in (["mcp"], ["mcp", "--allow-skills"], ["mcp", "--config"]):
            with self.subTest(argv=argv):
                args = parser.parse_args(argv)
                with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit) as ctx:
                    server.run(args)
                self.assertEqual(ctx.exception.code, 2)
                self.assertIn("usage:", err.getvalue())
                self.assertIn("--studio", err.getvalue())

        ns = SimpleNamespace(
            name=None,
            studio=False,
            allow_preview=False,
            allow_catalog=False,
            allow_machine=False,
            allow_jobs=False,
            allow_ai_review=False,
            allow_skills=False,
            config=False,
        )
        with redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit) as ctx:
            server.run(ns)
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("--studio", err.getvalue())

        with self.assertRaises(ValueError):
            server.config()
        with self.assertRaises(ValueError):
            server.Server()
        with self.assertRaises(ValueError):
            server.Server("CON", studio=True)

    def test_studio_config_and_default_tool_sets(self):
        parser = argparse.ArgumentParser()
        server.register(parser.add_subparsers())
        with patch.object(machine, "load") as load:
            with redirect_stdout(StringIO()) as out:
                rc = server.run(parser.parse_args(["mcp", "--studio", "--config"]))
            self.assertEqual(rc, 0)
            load.assert_not_called()

        cfg_doc = json.loads(out.getvalue())
        self.assertEqual(list(cfg_doc["mcpServers"]), ["cad-workshop"])
        entry = cfg_doc["mcpServers"]["cad-workshop"]
        self.assertEqual(entry["command"], sys.executable)
        self.assertEqual(
            entry["args"],
            [
                "-I",
                str(core.ROOT / "setup" / "review_server.py"),
                "mcp",
                "--studio",
            ],
        )

        studio_srv = server.Server(studio=True)
        expected_studio = (
            set(server.STUDIO_TOOLS)
            | set(server.CATALOG_TOOLS)
            | set(server.MACHINE_TOOLS)
            | set(server.STUDIO_REVIEW_TOOLS)
            | set(server.SETTINGS_READ_TOOLS)
        )
        self.assertEqual(set(studio_srv.tools), expected_studio)
        self.assertNotIn("get_preview", studio_srv.tools)
        self.assertNotIn("list_jobs", studio_srv.tools)
        self.assertNotIn("ai_review_summary", studio_srv.tools)
        self.assertNotIn("validate_project", studio_srv.tools)
        self.assertNotIn("build_project", studio_srv.tools)
        for tool in server.STUDIO_REVIEW_TOOLS:
            schema = studio_srv.tools[tool]["inputSchema"]
            self.assertIn("project", schema["required"])
            self.assertIn("project", schema["properties"])

        # Even if project flags are passed without a project name, per-project-only tools remain excluded.
        no_proj = server.Server(
            None, preview=True, jobs=True, ai_review=True, studio=True
        )
        self.assertEqual(set(no_proj.tools), expected_studio)

        # Supplying a project name alongside studio=True includes the base project tools without a project arg.
        with_proj = server.Server("probe", studio=True)
        self.assertEqual(
            set(with_proj.tools),
            expected_studio,
        )
        for tool in server.STUDIO_REVIEW_TOOLS:
            self.assertNotIn("project", with_proj.tools[tool]["inputSchema"]["required"])

    def test_allow_skills_flag_and_backwards_compat(self):
        parser = argparse.ArgumentParser()
        server.register(parser.add_subparsers())
        with redirect_stdout(StringIO()) as out:
            rc = server.run(
                parser.parse_args(["mcp", "probe", "--allow-skills", "--config"])
            )
        self.assertEqual(rc, 0)
        cfg = json.loads(out.getvalue())["mcpServers"]["cad-probe"]
        self.assertEqual(cfg["args"][2:], ["mcp", "probe", "--allow-skills"])

        skills_only = server.Server("probe", skills=True)
        self.assertEqual(
            set(skills_only.tools),
            (set(server.TOOLS) - {"get_preview"}) | set(server.STUDIO_TOOLS),
        )
        self.assertNotIn("search_catalog", skills_only.tools)
        self.assertNotIn("machine_inventory", skills_only.tools)

        plain = server.Server("probe")
        self.assertEqual(set(plain.tools), set(server.TOOLS) - {"get_preview"})
        for tool_name in server.STUDIO_TOOLS:
            self.assertTrue(plain.call(tool_name, {})["isError"])

    def test_studio_applies_machine_settings_and_fails_safely(self):
        parser = argparse.ArgumentParser()
        server.register(parser.add_subparsers())
        with (
            patch.object(machine, "load") as load,
            patch.object(machine, "apply") as apply,
            patch.object(server, "_serve", return_value=0) as serve,
        ):
            self.assertEqual(server.run(parser.parse_args(["mcp", "--studio"])), 0)
            apply.assert_called_once_with(load.return_value)
            self.assertEqual(serve.call_count, 1)

            load.side_effect = ValueError(fake_home_path("private-machine"))
            with redirect_stderr(StringIO()) as err:
                self.assertEqual(server.run(parser.parse_args(["mcp", "--studio"])), 1)
            self.assertNotIn("alice", err.getvalue())
            self.assertEqual(serve.call_count, 1)


class StudioToolsTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="studio mcp ")
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.root_patch = self.enterContext(
            patch.object(core, "data_root", return_value=self.ws)
        )
        self.server = server.Server(studio=True)

    def test_schemas_and_annotations(self):
        self.assertEqual(
            set(server.STUDIO_TOOLS),
            {
                "list_skills",
                "get_skill",
                "check_wood_program",
                "list_templates",
                "list_projects",
                "station_profile",
            },
        )
        for name in server.STUDIO_TOOLS:
            tool = self.server.tools[name]
            self.assertEqual(
                tool["annotations"],
                {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "openWorldHint": False,
                    "idempotentHint": True,
                },
            )
            schema = tool["inputSchema"]
            self.assertEqual(schema["type"], "object")
            self.assertFalse(schema["additionalProperties"])
            if name == "get_skill":
                self.assertEqual(schema["required"], ["name"])
                self.assertEqual(set(schema["properties"]), {"name"})
            elif name == "check_wood_program":
                self.assertEqual(schema["required"], ["program"])
                self.assertEqual(set(schema["properties"]),
                                 {"program", "material", "include_parts", "appearance", "board_trim_mm"})
                self.assertEqual(schema["properties"]["appearance"]["type"], "object")
                self.assertEqual(schema["properties"]["board_trim_mm"]["minimum"], 0)
                self.assertEqual(schema["properties"]["include_parts"]["type"], "boolean")
            else:
                self.assertEqual(schema["required"], [])
                self.assertEqual(schema["properties"], {})

    def test_wood_dry_run_never_writes_or_calls_a_model(self):
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"}}
        instructions = self.server.process(init)["result"]["instructions"]
        self.assertIn("check_wood_program", instructions)
        self.assertIn("fabrication", instructions)
        self.assertNotIn("check_wood_program", server.Server("demo").process(init)["result"]["instructions"])
        program = {"units": "in", "parts": [
            {"id": "foot", "at": [0, 0, 0], "size": [2, 3, 4]},
            {"id": "cap", "at": [0, 0, 3], "size": [4, 3, 1]},
        ]}
        before = set(self.ws.rglob("*"))
        with patch("workshop.intelligence.engines.run_engine_turn") as engine:
            failure = self.server.call("check_wood_program", {"program": program})
            result = unpack(failure)
            self.assertEqual(failure["structuredContent"], result)
            self.assertFalse(result["ok"])
            self.assertIn("foot overlaps cap", result["issues"][0])
            program["parts"][1]["at"][2] = 4
            result = unpack(self.server.call("check_wood_program", {"program": program}))
            self.assertEqual(result["size_mm"], [101.6, 76.2, 127])
            self.assertEqual(result["face_contacts"], 1)
            self.assertTrue(result["ok"])
            program["parts"][1]["at"][2] = {"face": "foot.z+"}
            reply = self.server.call("check_wood_program", {"program": program, "include_parts": True})
            details = unpack(reply)
            self.assertEqual(reply["structuredContent"], details)
            self.assertEqual(details["parts"][1]["id"], "cap")
            self.assertEqual(details["parts"][1]["min_mm"], [0, 0, 101.6])
            engine.assert_not_called()
        self.assertEqual(set(self.ws.rglob("*")), before)
        self.assertTrue(self.server.call("check_wood_program", {"path": "other"})["isError"])

    def test_all_shipped_guides_match_mcp_and_resolve_local_links(self):
        root = Path(__file__).resolve().parents[1]
        files = {
            p.parent.name.removeprefix("workshop-"): p
            for p in (root / ".agents/skills").glob("workshop-*/SKILL.md")
        }
        listed = unpack(self.server.call("list_skills", {}))["skills"]
        self.assertCountEqual([s["name"] for s in listed], files.keys())
        for item in listed:
            name = item["name"]
            with self.subTest(skill=name):
                path = files[name]
                guide = unpack(self.server.call("get_skill", {"name": name}))
                body = path.read_text(encoding="utf8").split("---", 2)[2].strip()
                self.assertEqual(guide["guide"], body)
                self.assertEqual(guide["description"], item["description"])
                privacy.verify_text(body.encode("utf8"))
                for target in re.findall(r"\]\((?!https?://|#)([^)#]+)", body):
                    linked = (path.parent / target).resolve()
                    self.assertTrue(linked.is_relative_to(root) and linked.is_file(), target)

    def test_list_skills_and_get_skill(self):
        listed = unpack(self.server.call("list_skills", {}))
        names = {item["name"]: item["description"] for item in listed["skills"]}
        self.assertIn("start", names)
        self.assertIn("parts", names)
        self.assertIn("buildings", names)
        self.assertTrue(all(names.values()))
        privacy.verify_text(json.dumps(listed).encode("utf8"))

        start_skill = unpack(self.server.call("get_skill", {"name": "start"}))
        self.assertEqual(start_skill["name"], "start")
        self.assertIn("./cad status --json", start_skill["guide"])
        self.assertIn("./cad start", start_skill["guide"])
        self.assertIn("./cad mcp --studio --config", start_skill["guide"])
        privacy.verify_text(json.dumps(start_skill).encode("utf8"))

        parts_skill = unpack(self.server.call("get_skill", {"name": "parts"}))
        self.assertEqual(parts_skill["name"], "parts")
        self.assertIn("mounting plate", parts_skill["description"])

        for bad_name in ("nonexistent", "START", "workshop-parts", "../parts", "start "):
            reply = self.server.call("get_skill", {"name": bad_name})
            self.assertTrue(reply["isError"], bad_name)

    def test_list_templates(self):
        data = unpack(self.server.call("list_templates", {}))
        self.assertEqual(data["kinds"], list(core.TEMPLATES))
        self.assertEqual(set(data["templates"]), set(core.TEMPLATES))
        self.assertEqual(data["parts"], dict(design.PARTS))
        self.assertEqual(data["hardware"], list(catalog.hardware()))
        self.assertEqual(data["wood_families"], list(wood.FAMILIES))
        self.assertEqual(data["units"], ["mm", "in"])
        privacy.verify_text(json.dumps(data).encode("utf8"))

    def test_list_projects_empty_and_populated_without_paths(self):
        empty = unpack(self.server.call("list_projects", {}))
        self.assertEqual(empty, {"projects": [], "total": 0})

        with patch(
            "workshop.workspace.home",
            side_effect=PermissionError("host workspace blocked"),
        ):
            self.assertEqual(
                catalog.profile_directory("local"), self.ws / "profiles" / "local"
            )
            projects_dir = self.ws / "projects"
            projects_dir.mkdir()
            fixtures.copy_built(projects_dir, "part", "mount-plate", part="plate")
            core.new_project("plan", "draft-plan", base=projects_dir, units="mm")

            # Create a broken project to confirm error strings with paths never leak.
            broken = projects_dir / "broken-part"
            broken.mkdir()
            (broken / "design.toml").write_text('name = "broken-part"\nkind = "part"\n', encoding="utf8")
            (broken / "out").mkdir()
            (broken / "out" / "build-20260101-000000-000000Z").mkdir()

            data = unpack(self.server.call("list_projects", {}))
        self.assertEqual(data["total"], 3)
        by_name = {row["name"]: row for row in data["projects"]}
        self.assertEqual(set(by_name), {"mount-plate", "draft-plan", "broken-part"})
        self.assertEqual(by_name["mount-plate"]["kind"], "part")
        self.assertEqual(by_name["mount-plate"]["status"], "Current")
        self.assertIn("envelope_mm", by_name["mount-plate"]["metrics"])
        self.assertEqual(by_name["draft-plan"]["status"], "Unbuilt")
        self.assertEqual(by_name["broken-part"]["status"], "Rebuild")
        self.assertNotIn("error", by_name["broken-part"])
        self.assertNotIn("files", by_name["mount-plate"])

        wire = json.dumps(data)
        self.assertNotIn(str(self.ws), wire)
        self.assertNotIn(str(core.ROOT), wire)
        privacy.verify_text(wire.encode("utf8"))

    def test_list_projects_rejects_linked_directory(self):
        outside = self.ws / "outside"
        outside.mkdir()
        fixtures.link_path(self.ws / "projects", outside)
        reply = self.server.call("list_projects", {})
        self.assertTrue(reply["isError"])
        self.assertNotIn(str(self.ws), str(reply))
        self.assertNotIn("outside", str(reply))

    def test_station_profile_uses_adapt_and_scrubs_paths_and_secrets(self):
        fake_adapt = SimpleNamespace(
            profile=Mock(
                return_value={
                    "station": {"os": "Linux", "arch": "x86_64", "cpu_cores": 8},
                    "summary_text": f"Found checkout at {core.ROOT} and user at {fake_home_path('cad')}",
                    "workflows": [{"id": "core_cad", "status": "ready"}],
                    "ai": {"saved_providers": ["openai"]},
                    "limits": [
                        f"Missing binary in {fake_win_path('AppData')}",
                        f"Ignore key {fake_secret('openai')} and {fake_secret('github')}",
                    ],
                }
            )
        )
        with patch.dict(sys.modules, {"workshop.capabilities.adapt": fake_adapt}):
            data = unpack(self.server.call("station_profile", {}))
        fake_adapt.profile.assert_called_once_with()
        wire = json.dumps(data)
        self.assertNotIn(str(core.ROOT), wire)
        self.assertNotIn(str(self.ws), wire)
        self.assertNotIn("alice", wire)
        self.assertNotIn("sk-", wire)
        self.assertNotIn("gh" + "p_", wire)
        self.assertIn("[local-path]", wire)
        self.assertIn("[redacted]", wire)
        privacy.verify_text(wire.encode("utf8"))

    def test_station_profile_fallback_and_safe_failure(self):
        class MissingAdapt:
            def __getattr__(self, item):
                raise ImportError("missing adapt")

        with (
            patch.dict(sys.modules, {"workshop.capabilities.adapt": MissingAdapt()}),
            patch(
                "workshop.capabilities.read",
                side_effect=[
                    {
                        "os": {"system": "Linux", "machine": "x86_64"},
                        "cpu": {"physical_cores": 4, "logical_cores": 8},
                        "ram_total_mib": 16384,
                        "gpus": [],
                        "software": {
                            "freecad": {"installed": False, "version": None},
                            "blender": {"installed": False},
                            "prusaslicer": {"installed": False},
                            "ollama": {"installed": False},
                            "codex": {"installed": False},
                        },
                    },
                    {"store": "missing", "reference": True, "runtime": True},
                    {"items": [f"Ignored path {fake_home_path('secret')}"]},
                ],
            ),
        ):
            data = unpack(self.server.call("station_profile", {}))
        self.assertEqual(data["source"], "fallback")
        self.assertEqual(data["station"]["cpu_cores"], 4)
        self.assertEqual(len(data["workflows"]), 9)
        self.assertIn("assembly", {w["id"] for w in data["workflows"]})
        wire = json.dumps(data)
        self.assertNotIn("alice", wire)
        privacy.verify_text(wire.encode("utf8"))

        # Even if adapt raises with a private path AND capabilities.read fails, minimal fallback works cleanly.
        failing_adapt = SimpleNamespace(
            profile=Mock(side_effect=RuntimeError(fake_home_path("secret-error")))
        )
        with (
            patch.dict(sys.modules, {"workshop.capabilities.adapt": failing_adapt}),
            patch("workshop.capabilities.read", side_effect=OSError(fake_home_path("bad"))),
        ):
            minimal = unpack(self.server.call("station_profile", {}))
        self.assertEqual(minimal["source"], "minimal-fallback")
        self.assertNotIn("alice", json.dumps(minimal))

        # NaN or oversized response is blocked cleanly.
        bad_adapt = SimpleNamespace(
            profile=Mock(
                side_effect=[
                    {"bad": float("nan"), "path": fake_home_path("leak")},
                    {"huge": "x" * (server.MAX_STUDIO_BYTES + 100)},
                ]
            )
        )
        with patch.dict(sys.modules, {"workshop.capabilities.adapt": bad_adapt}):
            for _ in range(2):
                reply = self.server.call("station_profile", {})
                self.assertTrue(reply["isError"])
                self.assertNotIn("alice", str(reply))
                self.assertLess(len(json.dumps(reply)), 300)

    def test_reject_bad_arguments_before_any_read(self):
        with (
            patch.object(assistant, "skills") as skills,
            patch.object(app_projects, "projects") as projs,
            patch("workshop.capabilities.read") as cap_read,
        ):
            for tool in ("list_skills", "list_templates", "list_projects", "station_profile"):
                for bad in (None, [], {"extra": 1}, {"path": "../other"}, {"project": "x"}):
                    self.assertTrue(self.server.call(tool, bad)["isError"], (tool, bad))

            for bad in (
                {},
                None,
                [],
                {"name": ""},
                {"name": " "},
                {"name": 42},
                {"name": True},
                {"name": "\nstart"},
                {"name": "\x00"},
                {"name": "x" * 65},
                {"name": "start", "extra": 1},
                {"name": "../secret"},
            ):
                self.assertTrue(self.server.call("get_skill", bad)["isError"], bad)

            skills.assert_not_called()
            projs.assert_not_called()
            cap_read.assert_not_called()

    def test_workspace_switch_guard(self):
        (self.ws / "projects").mkdir()
        other = self.ws / "other-ws"
        other.mkdir()

        # Switch workspace after Server initialization.
        self.root_patch.return_value = other
        with patch.object(app_projects, "projects") as projs:
            for tool, args in (
                ("list_projects", {}),
                ("list_skills", {}),
                ("get_skill", {"name": "start"}),
                ("list_templates", {}),
                ("station_profile", {}),
            ):
                reply = self.server.call(tool, args)
                self.assertTrue(reply["isError"], tool)
                self.assertIn("Workspace changed", str(reply))
                self.assertNotIn(str(self.ws), str(reply))
                self.assertNotIn(str(other), str(reply))
            projs.assert_not_called()

        # Also test TOCTOU workspace switch mid-listing.
        self.root_patch.return_value = self.ws

        def switch_during_list(_folder):
            self.root_patch.return_value = other
            return [{"name": "p", "kind": "part", "status": "Current", "metrics": {}}]

        with patch.object(app_projects, "projects", side_effect=switch_during_list):
            reply = self.server.call("list_projects", {})
        self.assertTrue(reply["isError"])
        self.assertIn("Workspace changed", str(reply))

        # Broken workspace during init/call fails only list_projects; workspace-independent tools succeed.
        with patch.object(
            core, "data_root", side_effect=PermissionError(fake_home_path("locked-ws"))
        ):
            broken_srv = server.Server(studio=True)
            reply = broken_srv.call("list_projects", {})
            self.assertTrue(reply["isError"])
            self.assertIn("Workspace unavailable", str(reply))
            self.assertNotIn("alice", str(reply))

            for tool, args in (
                ("list_skills", {}),
                ("get_skill", {"name": "start"}),
                ("list_templates", {}),
                ("station_profile", {}),
            ):
                ok_reply = broken_srv.call(tool, args)
                self.assertFalse(ok_reply["isError"], (tool, ok_reply))
                self.assertNotIn("alice", str(ok_reply))

        # Once a valid workspace appears after an invalid init, calls require an MCP restart.
        for tool, args in (("list_projects", {}), ("list_skills", {})):
            changed = broken_srv.call(tool, args)
            self.assertTrue(changed["isError"], tool)
            self.assertIn("Workspace changed", str(changed))

    def test_stdio_protocol_outside_checkout(self):
        cfg = server.config(studio=True)["mcpServers"]["cad-workshop"]
        requests = [
            ("tools/list", {}),
            ("initialize", {"protocolVersion": "2025-11-25"}),
            ("notifications/initialized", {}),
            ("tools/list", {}),
            ("tools/call", {"name": "list_skills"}),
            ("tools/call", {"name": "get_skill", "arguments": {"name": "start"}}),
            ("tools/call", {"name": "list_templates", "arguments": {}}),
            ("tools/call", {"name": "list_projects", "arguments": {}}),
            ("tools/call", {"name": "station_profile", "arguments": {}}),
            ("tools/call", {"name": "search_catalog", "arguments": {"query": "M4"}}),
            ("tools/call", {"name": "machine_capabilities", "arguments": {}}),
            ("tools/call", {"name": "list_revisions", "arguments": {}}),
            ("tools/call", {"name": "get_preview", "arguments": {}}),
            ("ping", {}),
        ]
        lines = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": method,
                    "params": params,
                    **({} if method == "notifications/initialized" else {"id": i}),
                }
            )
            for i, (method, params) in enumerate(requests)
        ]
        with TemporaryDirectory(prefix="studio proto ") as cwd:
            proc = subprocess.run(
                [cfg["command"], *cfg["args"]],
                cwd=cwd,
                input="\n".join(lines) + "\n",
                text=True,
                capture_output=True,
                timeout=60,
                check=True,
            )
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        (
            uninit,
            init,
            listed,
            skills_res,
            start_res,
            tpl_res,
            proj_res,
            prof_res,
            cat_res,
            mach_res,
            missing_proj,
            denied_preview,
            pong,
        ) = replies
        self.assertEqual(uninit["error"]["code"], -32002)
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        tool_names = {t["name"] for t in listed["result"]["tools"]}
        self.assertEqual(
            tool_names,
            set(server.STUDIO_TOOLS)
            | set(server.CATALOG_TOOLS)
            | set(server.MACHINE_TOOLS)
            | set(server.STUDIO_REVIEW_TOOLS)
            | set(server.SETTINGS_READ_TOOLS),
        )
        self.assertIn("start", {s["name"] for s in unpack(skills_res["result"])["skills"]})
        self.assertEqual(unpack(start_res["result"])["name"], "start")
        self.assertIn("part", unpack(tpl_res["result"])["kinds"])
        self.assertIn("projects", unpack(proj_res["result"]))
        self.assertIn("workflows", unpack(prof_res["result"]))
        self.assertIn("items", unpack(cat_res["result"]))
        self.assertIn("store", unpack(mach_res["result"]))
        self.assertTrue(missing_proj["result"]["isError"])
        self.assertEqual(denied_preview["error"]["code"], -32602)
        self.assertEqual(pong["result"], {})

        # Verify zero checkout/home paths leaked in the entire stdout wire stream.
        self.assertNotIn(str(core.ROOT), proc.stdout)
        privacy.verify_text(proc.stdout.encode("utf8"))

    def test_studio_review_tools_with_project_parameter_and_guards(self):
        projects_dir = self.ws / "projects"
        projects_dir.mkdir()
        plate = fixtures.copy_built(projects_dir, "part", "mount-plate", part="plate")
        rev1 = next((plate / "out").glob("build-*Z")).name
        core.workflow("part").build(plate, "generic-pla")

        revs = unpack(self.server.call("list_revisions", {"project": "mount-plate"}))
        self.assertEqual(len(revs["revisions"]), 2)
        self.assertEqual(revs["revisions"][0], rev1)
        rev2 = revs["revisions"][1]

        d1 = unpack(
            self.server.call(
                "describe_revision", {"project": "mount-plate", "revision": rev1}
            )
        )
        d2 = unpack(
            self.server.call(
                "describe_revision", {"project": "mount-plate", "revision": rev2}
            )
        )
        reviewed = unpack(
            self.server.call(
                "review_revision",
                {
                    "project": "mount-plate",
                    "revision": rev2,
                    "record_sha256": d2["record_sha256"],
                },
            )
        )
        self.assertEqual(reviewed["kind"], "part")
        self.assertIn("envelope_mm", reviewed["metrics"])

        compared = unpack(
            self.server.call(
                "compare_revisions",
                {
                    "project": "mount-plate",
                    "base": rev1,
                    "base_sha256": d1["record_sha256"],
                    "target": rev2,
                    "target_sha256": d2["record_sha256"],
                },
            )
        )
        self.assertEqual(compared["before"]["revision"], rev1)
        self.assertEqual(compared["after"]["revision"], rev2)

        # Reject invalid project names and stale hashes.
        for bad_proj in ("../mount-plate", "CON", "", "missing-proj"):
            reply = self.server.call("list_revisions", {"project": bad_proj})
            self.assertTrue(reply["isError"], bad_proj)
            self.assertNotIn(str(self.ws), str(reply))

        stale = self.server.call(
            "review_revision",
            {
                "project": "mount-plate",
                "revision": rev2,
                "record_sha256": "0" * 64,
            },
        )
        self.assertTrue(stale["isError"])

        # Workspace switch guard blocks studio review calls.
        other = self.ws / "other-ws"
        other.mkdir()
        self.root_patch.return_value = other
        blocked = self.server.call("list_revisions", {"project": "mount-plate"})
        self.assertTrue(blocked["isError"])
        self.assertIn("Workspace changed", str(blocked))
        self.assertNotIn(str(self.ws), str(blocked))

        wire = json.dumps([revs, d1, d2, reviewed, compared])
        self.assertNotIn(str(self.ws), wire)
        self.assertNotIn(str(core.ROOT), wire)
        privacy.verify_text(wire.encode("utf8"))
