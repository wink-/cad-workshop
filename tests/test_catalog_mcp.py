"""Public catalog tools share the review protocol, never the project's data."""

import argparse
import json
import subprocess
import sys
from contextlib import redirect_stdout
from io import StringIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from workshop.review import server


def unpack(reply):
    if reply["isError"]:
        raise AssertionError(reply)
    return json.loads(reply["content"][0]["text"])


def item(i):
    return {
        "id": f"ref-{i}",
        "name": f"Sample {i}",
        "category": "sheet",
        "dimensions": {"width_mm": i + 10},
        "properties": {"density_kg_m3": 690},
        "tags": ["example"],
        "grain": True,
        "notes": "Verify actual size.",
        "source": "Reference data",
        "price": "private",
        "path": "/private/catalog",
        "inventory": "private",
    }


class CatalogProtocol(TestCase):
    def test_flags_are_independent_and_off_by_default(self):
        base = {
            "list_revisions",
            "review_revision",
            "describe_revision",
            "compare_revisions",
        }
        parser = argparse.ArgumentParser()
        server.register(parser.add_subparsers())
        for preview in (False, True):
            for catalog in (False, True):
                flags = []
                allowed = base.copy()
                if preview:
                    flags.append("--allow-preview")
                    allowed.add("get_preview")
                if catalog:
                    flags.append("--allow-catalog")
                    allowed.update(("get_catalog_item", "search_catalog"))
                argv = ["mcp", "probe", *flags]
                with redirect_stdout(StringIO()) as stream:
                    server.run(parser.parse_args([*argv, "--config"]))
                cfg = json.loads(stream.getvalue())["mcpServers"]["cad-probe"]
                self.assertEqual(cfg["args"][2:], argv)
                s = server.Server("probe", preview, catalog)
                self.assertEqual(set(s.tools), allowed)
                for tool in s.tools.values():
                    self.assertTrue(tool["annotations"]["readOnlyHint"])
                    self.assertFalse(tool["annotations"]["openWorldHint"])
                    self.assertFalse(tool["inputSchema"]["additionalProperties"])
                if not catalog:
                    s.ready = True
                    for name in server.CATALOG_TOOLS:
                        self.assertTrue(s.call(name, {})["isError"])
                        reply = s.process(
                            {
                                "jsonrpc": "2.0",
                                "id": 3,
                                "method": "tools/call",
                                "params": {"name": name},
                            }
                        )
                        self.assertEqual(reply["error"]["code"], -32602)

    def test_registered_server_outside_checkout(self):
        cfg = server.config("probe", catalog=True)["mcpServers"]["cad-probe"]
        requests = [
            ("initialize", {"protocolVersion": "2025-06-18"}),
            ("notifications/initialized", {}),
            ("tools/list", {}),
            (
                "tools/call",
                {
                    "name": "search_catalog",
                    "arguments": {
                        "query": "bearing",
                        "category": "bearing",
                        "filter": "bore_mm=8",
                    },
                },
            ),
            ("tools/call", {"name": "get_catalog_item", "arguments": {"id": "M4"}}),
            ("tools/call", {"name": "get_preview"}),
            ("ping", {}),
        ]
        lines = [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": method,
                    "params": params,
                    **({} if i == 1 else {"id": i}),
                }
            )
            for i, (method, params) in enumerate(requests)
        ]
        with TemporaryDirectory(prefix="catalog protocol ") as root:
            proc = subprocess.run(
                [cfg["command"], *cfg["args"]],
                cwd=root,
                input="\n".join(lines) + "\n",
                text=True,
                capture_output=True,
                timeout=30,
                check=True,
            )
        init, tools, search, show, denied, pong = map(
            json.loads, proc.stdout.splitlines()
        )
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(len(tools["result"]["tools"]), 6)
        found = unpack(search["result"])["items"]
        self.assertIn("bearing-608", {r["id"] for r in found})
        record = unpack(show["result"])
        self.assertEqual(record["id"], "M4")
        self.assertEqual(record["dimensions"]["normal_mm"], 4.5)
        self.assertEqual(denied["error"]["code"], -32602)
        self.assertEqual(pong["result"], {})

    def test_shop_fixture_catalog_search_and_lookup(self):
        srv = server.Server(studio=True)
        for query, expected_id in (
            ("folding bracket", "folding-bracket-16"),
            ("caster", "caster-swivel-lock-4in"),
            ("paddle switch", "paddle-switch-15a-dual"),
        ):
            res = unpack(srv.call("search_catalog", {"query": query}))
            ids = {row["id"] for row in res["items"]}
            self.assertIn(expected_id, ids)
            item_res = unpack(srv.call("get_catalog_item", {"id": expected_id}))
            self.assertIn("hole pattern", item_res["notes"].lower())

    def test_imperial_board_and_sheet_catalog_filters_via_mcp(self):
        srv = server.Server(studio=True)
        res = unpack(
            srv.call(
                "search_catalog",
                {
                    "query": "pine",
                    "category": "lumber",
                    "filter": "width_in=7-1/4",
                },
            )
        )
        ids = {row["id"] for row in res["items"]}
        self.assertIn("pine-1x8-6ft", ids)
        sheets = unpack(
            srv.call(
                "search_catalog",
                {
                    "query": "birch-ply",
                    "category": "sheet",
                    "filter": "thickness_in=23/32",
                },
            )
        )
        self.assertIn("birch-ply-23-32in-4x8", {row["id"] for row in sheets["items"]})


class BuiltinOnly(TestCase):
    def setUp(self):
        self.catalog = Mock(spec=["builtin", "search"])
        self.items = {r["id"]: r for r in map(item, range(server.PAGE_SIZE + 2))}
        self.catalog.builtin.return_value = self.items
        self.catalog.search.return_value = list(self.items.values())
        package = SimpleNamespace(records=self.catalog)
        self.enterContext(patch.dict(sys.modules, {"workshop.catalog": package}))
        self.project = self.enterContext(patch.object(server.records, "project"))
        self.s = server.Server("probe", catalog=True)

    def tearDown(self):
        self.project.assert_not_called()

    def test_paged_filter_and_record_projection(self):
        criteria = {"query": "Sample", "category": "sheet", "filter": "width_mm>=10"}
        first = unpack(self.s.call("search_catalog", criteria))
        self.catalog.search.assert_called_once_with(
            self.items, query="Sample", category="sheet", limits=("width_mm>=10",)
        )
        self.assertEqual(len(first["items"]), server.PAGE_SIZE)
        self.assertEqual(first["total"], len(self.items))
        self.assertEqual(set(first["items"][0]), {"name", "id", "category"})
        second = unpack(
            self.s.call("search_catalog", {**criteria, "offset": first["next_offset"]})
        )
        self.assertEqual(
            [row["id"] for row in first["items"] + second["items"]], list(self.items)
        )
        self.assertIsNone(second["next_offset"])
        value = unpack(self.s.call("get_catalog_item", {"id": "ref-0"}))
        self.assertEqual(value["dimensions"], {"width_mm": 10})
        self.assertTrue(value["grain"])
        self.assertNotIn("private", str(value))
        self.assertTrue(self.s.call("get_catalog_item", {"id": "REF-0"})["isError"])

    def test_reject_unlisted_fields_and_bad_types_before_read(self):
        for payload in (
            [],
            None,
            {"query": "\x00"},
            {"query": "x" * 129},
            {"category": " "},
            {"filter": ["width_mm>3"]},
            {"offset": True},
            {"offset": 1.5},
            {"offset": -1},
            {"offset": 50001},
            {"project": "other"},
            {"inventory": True},
            {"local": True},
            {"path": "../records"},
        ):
            with self.subTest(payload=payload):
                self.assertTrue(self.s.call("search_catalog", payload)["isError"])
        for payload in (
            {},
            {"id": "ref-0", "price": True},
            {"id": False},
            {"id": "\nref-0"},
        ):
            self.assertTrue(self.s.call("get_catalog_item", payload)["isError"])
        self.catalog.builtin.assert_not_called()

    def test_generic_errors_and_size_caps(self):
        self.catalog.search.side_effect = ValueError("private parser data")
        reply = self.s.call("search_catalog", {"filter": "nonsense"})
        self.assertTrue(reply["isError"])
        self.assertNotIn("private", str(reply))
        self.items["ref-0"]["notes"] = "private" * server.MAX_CATALOG_BYTES
        for key in ("ref-0", "/private/unknown"):
            reply = self.s.call("get_catalog_item", {"id": key})
            self.assertTrue(reply["isError"])
            self.assertNotIn("private", str(reply))
            self.assertLess(len(json.dumps(reply)), 300)
