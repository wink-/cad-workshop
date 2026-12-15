"""Tests for MCP Apps UI negotiation, 3D preview, custom file viewer, and opt-in --allow-actions."""

import argparse
import json
import re
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from setup import privacy
from tests import fixtures
from workshop import core
from workshop.review import mcp_ui, records, server


def _init_and_ready(srv, extensions=None):
    caps = {}
    if extensions is not None:
        caps["extensions"] = extensions
    init = srv.process(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": caps,
            },
        }
    )
    srv.process({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return init["result"]


def _unpack(reply):
    if reply.get("isError"):
        raise AssertionError(reply)
    return json.loads(reply["content"][0]["text"])


def _fake_home(*parts):
    return "/" + "home" + "/" + "/".join(("alice", *parts))


class MCPAppsViewerHTMLTests(TestCase):
    def test_viewer_html_is_self_contained_csp_safe_and_under_budget(self):
        html = mcp_ui.viewer_html()
        encoded = html.encode("utf-8")
        self.assertLess(len(encoded), 100 * 1024)
        self.assertIn("<!doctype html>", html.lower())
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("<script src", html.lower())
        self.assertNotIn('<link rel="stylesheet"', html.lower())

        # Embedded viewer.js orthographic renderer + MCP Apps bridge + file parsers.
        self.assertIn("function view(canvas, bodies, kind", html)
        self.assertIn("ui/initialize", html)
        self.assertIn("ui/notifications/initialized", html)
        self.assertIn("ui/notifications/size-changed", html)
        self.assertIn("ui/notifications/tool-input", html)
        self.assertIn("ui/notifications/tool-result", html)
        self.assertIn("resources/read", html)
        self.assertIn('DecompressionStream("deflate-raw")', html)
        self.assertIn("0x46546C67", html)
        self.assertIn("cad_workshop_units", html)
        self.assertIn("open_3d_viewer", html)
        self.assertIn("proj-select", html)

        privacy.verify_text(encoded)


class MCPAppsProtocolTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="mcp-apps-")
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name).resolve()
        self.projects_dir = self.ws / "projects"
        self.projects_dir.mkdir()
        self.root_patch = self.enterContext(
            patch.object(core, "data_root", return_value=self.ws)
        )

    def test_backwards_compatible_initialize_without_ui_extension(self):
        s = server.Server("mount-plate")
        before_tools = dict(s.tools)
        init = _init_and_ready(s, extensions=None)
        self.assertEqual(init["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(s.tools, before_tools)

        listed = s.process({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = listed["result"]["tools"]
        self.assertEqual(
            {t["name"] for t in tools},
            {"list_revisions", "describe_revision", "review_revision", "compare_revisions"},
        )
        for t in tools:
            self.assertNotIn("_meta", t)

        # Resources methods stay unavailable without UI negotiation.
        res_list = s.process({"jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {}})
        res_read = s.process(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "resources/read",
                "params": {"uri": server.UI_RESOURCE_URI},
            }
        )
        self.assertEqual(res_list["error"]["code"], -32601)
        self.assertEqual(res_read["error"]["code"], -32601)

    def test_ui_extension_negotiation_resources_and_3d_preview(self):
        plate = fixtures.copy_built(self.projects_dir, "part", "mount-plate", part="plate")
        rec = records.read(plate)

        s = server.Server("mount-plate")
        init = _init_and_ready(
            s,
            extensions={
                "io.modelcontextprotocol/ui": {"mimeTypes": [server.UI_MIME_TYPE]}
            },
        )
        self.assertEqual(
            init["capabilities"],
            {
                "tools": {"listChanged": False},
                "resources": {"listChanged": False},
                "extensions": {"io.modelcontextprotocol/ui": {}},
            },
        )

        # resources/list & resources/read
        rlist = s.process({"jsonrpc": "2.0", "id": 2, "method": "resources/list", "params": {}})
        resources = rlist["result"]["resources"]
        self.assertEqual(len(resources), 1)
        self.assertEqual(resources[0]["uri"], server.UI_RESOURCE_URI)
        self.assertEqual(resources[0]["mimeType"], server.UI_MIME_TYPE)
        self.assertEqual(
            resources[0]["_meta"],
            {"ui": {"csp": {"connectDomains": [], "resourceDomains": []}}},
        )

        rread = s.process(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "resources/read",
                "params": {"uri": server.UI_RESOURCE_URI},
            }
        )
        content = rread["result"]["contents"][0]
        self.assertEqual(content["mimeType"], server.UI_MIME_TYPE)
        self.assertEqual(content["text"], mcp_ui.viewer_html())

        bad_uri = s.process(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "resources/read",
                "params": {"uri": "ui://unknown/viewer.html"},
            }
        )
        self.assertEqual(bad_uri["error"]["code"], -32602)

        # tools/list exposes get_3d_preview and _meta on review_revision & get_3d_preview
        tools = {
            t["name"]: t
            for t in s.process({"jsonrpc": "2.0", "id": 5, "method": "tools/list", "params": {}})["result"]["tools"]
        }
        self.assertIn("get_3d_preview", tools)
        self.assertNotIn("view_cad_file", tools)
        expected_meta = {"ui": {"resourceUri": server.UI_RESOURCE_URI}}
        self.assertEqual(tools["review_revision"]["_meta"], expected_meta)
        self.assertEqual(tools["get_3d_preview"]["_meta"], expected_meta)

        # Call get_3d_preview and verify scrubbed structuredContent & payload budget.
        call_res = s.process(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "get_3d_preview",
                    "arguments": {
                        "revision": rec.directory.name,
                        "record_sha256": rec.digest,
                    },
                },
            }
        )["result"]
        self.assertFalse(call_res["isError"])
        self.assertLess(len(call_res["content"][0]["text"]), server.MAX_3D_PREVIEW_BYTES)
        sc = call_res["structuredContent"]
        self.assertEqual(sc, json.loads(call_res["content"][0]["text"]))
        self.assertEqual(sc["kind"], "part")
        self.assertEqual(sc["revision"], rec.directory.name)
        self.assertTrue(sc["bodies"])
        self.assertIn("envelope_mm", sc["metrics"])
        wire = json.dumps(call_res)
        self.assertNotIn(str(self.ws), wire)
        self.assertNotIn(str(core.ROOT), wire)
        privacy.verify_text(wire.encode("utf-8"))

        # Stale hash rejected cleanly.
        stale = s.call(
            "get_3d_preview",
            {"revision": rec.directory.name, "record_sha256": "0" * 64},
        )
        self.assertTrue(stale["isError"])

    def test_get_3d_preview_decimates_oversized_meshes_under_900kib(self):
        self.assertEqual(server.MAX_3D_PREVIEW_BYTES, 900_000)
        plate = fixtures.copy_built(self.projects_dir, "part", "mount-plate", part="plate")
        rec = records.read(plate)
        s = server.Server("mount-plate")
        _init_and_ready(s, extensions={"io.modelcontextprotocol/ui": {}})

        real_describe = records.describe

        def leaking_describe(r):
            d = real_describe(r)
            d["metrics"]["private_note"] = f"leaked {_fake_home('secret')}"
            return d

        huge_pts = [[1.1234, 2.4567, 3.7891]] * 3_000
        huge_faces = [[0, 1, 2]] * 3_000
        with (
            patch.object(server, "MAX_3D_PREVIEW_BYTES", 40_000),
            patch.object(records, "describe", side_effect=leaking_describe),
            patch(
                "workshop.review.model.mesh",
                return_value={
                    "id": "huge",
                    "detail": f"huge at {_fake_home('secret')}",
                    "points": huge_pts,
                    "faces": huge_faces,
                    "role": "part",
                },
            ),
            patch("workshop.exchange.tessellate_shape", return_value=(huge_pts, huge_faces)),
        ):
            res = s.call(
                "get_3d_preview",
                {"revision": rec.directory.name, "record_sha256": rec.digest},
            )
        self.assertFalse(res["isError"])
        self.assertLessEqual(len(res["content"][0]["text"]), 40_000)
        self.assertNotIn("alice", res["content"][0]["text"])
        self.assertIn("[local-path]", res["content"][0]["text"])
        # Fell back to compact bounding-box faces (12 triangles).
        self.assertEqual(len(res["structuredContent"]["bodies"][0]["faces"]), 12)

    def test_antigravity_ui_extension_and_file_viewer_tool(self):
        # Test both project mode and studio-only mode.
        for srv, expect_project_arg in (
            (server.Server("mount-plate"), False),
            (server.Server(studio=True), True),
        ):
            init = _init_and_ready(
                srv,
                extensions={
                    "io.modelcontextprotocol/ui": {},
                    "com.google.antigravity/ui": {},
                },
            )
            self.assertEqual(
                init["capabilities"]["extensions"]["com.google.antigravity/ui"],
                {"entrypoints": ["aux_pane", "file"]},
            )
            tools = {
                t["name"]: t
                for t in srv.process(
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
                )["result"]["tools"]
            }
            self.assertIn("get_3d_preview", tools)
            self.assertEqual(
                "project" in tools["get_3d_preview"]["inputSchema"]["required"],
                expect_project_arg,
            )
            self.assertIn("view_cad_file", tools)
            vcf = tools["view_cad_file"]
            self.assertEqual(
                vcf["_meta"],
                {
                    "ui": {
                        "resourceUri": server.UI_RESOURCE_URI,
                        "visibility": ["app"],
                    },
                    "com.google.antigravity/ui": {
                        "entrypoints": [
                            {
                                "type": "file",
                                "title": "CAD Workshop 3D Viewer",
                                "extensions": [".stl", ".3mf", ".glb"],
                            }
                        ]
                    },
                },
            )
            for ui_tool in ("review_revision", "get_3d_preview", "open_3d_viewer"):
                self.assertEqual(
                    tools[ui_tool]["_meta"]["com.google.antigravity/ui"],
                    {
                        "entrypoints": [
                            {"type": "aux_pane", "title": "CAD Workshop 3D Viewer"}
                        ]
                    },
                )
            self.assertEqual(tools["open_3d_viewer"]["inputSchema"]["required"], [])
            # Calling view_cad_file never leaks local path from uri/name.
            res = srv.call(
                "view_cad_file",
                {"file": {"uri": "antigravity-file://" + _fake_home("model.glb"), "name": _fake_home("model.glb")}},
            )
            self.assertFalse(res["isError"])
            self.assertNotIn("alice", res["content"][0]["text"])
            self.assertEqual(_unpack(res)["name"], "model.glb")

    def test_studio_mode_get_3d_preview_and_review_structured_content(self):
        plate = fixtures.copy_built(self.projects_dir, "part", "mount-plate", part="plate")
        rec = records.read(plate)
        srv = server.Server(studio=True)
        _init_and_ready(srv, extensions={"io.modelcontextprotocol/ui": {}})

        rev_res = srv.call(
            "review_revision",
            {
                "project": "mount-plate",
                "revision": rec.directory.name,
                "record_sha256": rec.digest,
            },
        )
        self.assertFalse(rev_res["isError"])
        self.assertIn("structuredContent", rev_res)
        self.assertEqual(rev_res["structuredContent"]["project"], "mount-plate")

        preview = srv.call(
            "get_3d_preview",
            {
                "project": "mount-plate",
                "revision": rec.directory.name,
                "record_sha256": rec.digest,
            },
        )
        self.assertFalse(preview["isError"])
        sc = preview["structuredContent"]
        self.assertEqual(sc["kind"], "part")
        self.assertTrue(sc["bodies"])
        self.assertLess(len(preview["content"][0]["text"]), server.MAX_3D_PREVIEW_BYTES)

        for bad_args in (
            {"revision": rec.directory.name, "record_sha256": rec.digest},
            {"project": "../mount-plate", "revision": rec.directory.name, "record_sha256": rec.digest},
            {"project": "mount-plate", "revision": rec.directory.name, "record_sha256": "0" * 64},
        ):
            self.assertTrue(srv.call("get_3d_preview", bad_args)["isError"])

        other = self.ws / "other-ws"
        other.mkdir()
        self.root_patch.return_value = other
        blocked = srv.call(
            "get_3d_preview",
            {
                "project": "mount-plate",
                "revision": rec.directory.name,
                "record_sha256": rec.digest,
            },
        )
        self.assertTrue(blocked["isError"])
        self.assertIn("Workspace changed", blocked["content"][0]["text"])
        wire = json.dumps([rev_res, preview, blocked])
        self.assertNotIn(str(self.ws), wire)
        self.assertNotIn(str(core.ROOT), wire)
        privacy.verify_text(wire.encode("utf-8"))

    def test_open_3d_viewer_empty_and_default_latest_project(self):
        # Empty workspace: open_3d_viewer({}) and get_3d_preview({}) return a clean non-error empty state.
        empty_srv = server.Server(studio=True)
        self.assertNotIn("open_3d_viewer", empty_srv.tools)
        _init_and_ready(
            empty_srv,
            extensions={"io.modelcontextprotocol/ui": {}, "com.google.antigravity/ui": {}},
        )
        self.assertIn("open_3d_viewer", empty_srv.tools)
        for tool in ("open_3d_viewer", "get_3d_preview"):
            res = empty_srv.call(tool, {})
            self.assertFalse(res["isError"])
            self.assertEqual(res["structuredContent"]["bodies"], [])
            self.assertEqual(res["structuredContent"]["available_projects"], [])
            self.assertIn("No built projects", res["structuredContent"]["status"])

        # Populated workspace: defaults to built project and supports explicit selection.
        fixtures.copy_built(self.projects_dir, "part", "mount-plate", part="plate")
        srv = server.Server(studio=True)
        _init_and_ready(srv, extensions={"io.modelcontextprotocol/ui": {}})
        default_res = srv.call("open_3d_viewer", {})
        self.assertFalse(default_res["isError"])
        sc = default_res["structuredContent"]
        self.assertEqual(sc["project"], "mount-plate")
        self.assertEqual(sc["available_projects"], ["mount-plate"])
        self.assertTrue(sc["bodies"])

        explicit_res = srv.call("open_3d_viewer", {"project": "mount-plate"})
        self.assertFalse(explicit_res["isError"])
        self.assertEqual(explicit_res["structuredContent"]["project"], "mount-plate")

        self.assertTrue(srv.call("open_3d_viewer", {"project": "../bad"})["isError"])
        wire = json.dumps([default_res, explicit_res])
        self.assertNotIn(str(self.ws), wire)
        self.assertNotIn(str(core.ROOT), wire)
        privacy.verify_text(wire.encode("utf-8"))

    def test_allow_actions_config_opt_in_and_execution(self):
        # Config omits --allow-actions by default and when studio-only.
        default_cfg = server.config("mount-plate")["mcpServers"]["cad-mount-plate"]
        self.assertNotIn("--allow-actions", default_cfg["args"])
        studio_cfg = server.config(studio=True, actions=True)["mcpServers"]["cad-workshop"]
        self.assertNotIn("--allow-actions", studio_cfg["args"])

        parser = argparse.ArgumentParser(prog="cad")
        server.register(parser.add_subparsers(dest="command", required=True))
        with redirect_stdout(StringIO()) as out:
            rc = server.run(
                parser.parse_args(["mcp", "mount-plate", "--allow-actions", "--config"])
            )
        self.assertEqual(rc, 0)
        action_cfg = json.loads(out.getvalue())["mcpServers"]["cad-mount-plate"]
        self.assertIn("--allow-actions", action_cfg["args"])

        # Disabled unless both actions=True and project name is set.
        self.assertNotIn("validate_project", server.Server("mount-plate").tools)
        self.assertNotIn("build_project", server.Server(studio=True, actions=True).tools)

        fixtures.copy_built(self.projects_dir, "part", "mount-plate", part="plate")
        s = server.Server("mount-plate", actions=True)
        for name in ("validate_project", "build_project"):
            tool = s.tools[name]
            self.assertFalse(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])
            self.assertFalse(tool["annotations"]["openWorldHint"])

        val_res = _unpack(s.call("validate_project", {}))
        self.assertTrue(val_res["ok"])
        self.assertEqual(val_res["action"], "validate")
        self.assertEqual(val_res["project"], "mount-plate")
        self.assertNotIn(str(self.ws), json.dumps(val_res))

        # Reject unexpected arguments and traversal profile names before running.
        self.assertTrue(s.call("validate_project", {"extra": 1})["isError"])
        self.assertTrue(s.call("build_project", {"profile": "../bad"})["isError"])

        bld_res = _unpack(s.call("build_project", {"profile": "generic-pla"}))
        self.assertTrue(bld_res["ok"])
        self.assertEqual(bld_res["action"], "build")
        self.assertNotEqual(bld_res["revision"], val_res["revision"])
        privacy.verify_text(json.dumps(bld_res).encode("utf-8"))

        # Tampering with design.toml causes validate_project to fail cleanly without path leaks.
        design_path = self.projects_dir / "mount-plate" / "design.toml"
        original_design = design_path.read_bytes()
        try:
            design_path.write_bytes(original_design + b"\n# edited\n")
            tampered = s.call("validate_project", {})
            self.assertTrue(tampered["isError"])
            self.assertNotIn(str(self.ws), str(tampered))
        finally:
            design_path.write_bytes(original_design)

        # Workspace-switch guard blocks actions cleanly.
        other = self.ws / "other"
        other.mkdir()
        self.root_patch.return_value = other
        blocked = s.call("validate_project", {})
        self.assertTrue(blocked["isError"])
        self.assertIn("Workspace changed", blocked["content"][0]["text"])
        self.assertNotIn(str(self.ws), str(blocked))

    def test_owned_files_pass_privacy_checks(self):
        for rel in (
            "workshop/review/mcp_ui.py",
            "workshop/review/server.py",
            "tests/test_mcp_apps.py",
        ):
            privacy.verify_text((core.ROOT / rel).read_bytes())
