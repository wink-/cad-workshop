"""Machine lookups are opt-in, read-only and independent of project contents."""

import argparse
import json
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from itertools import product
from unittest import TestCase
from unittest.mock import patch

from workshop import machine
from workshop.review import server

ACTIONS = {"inventory", "capabilities", "resources", "benchmarks", "limitations"}
TASKS = {"render", "preview", "build", "simulation", "manufacturing", "inference"}


def cli(*flags):
    parser = argparse.ArgumentParser()
    server.register(parser.add_subparsers())
    return server.run(parser.parse_args(["mcp", "probe", *flags]))


class MachineProtocol(TestCase):
    def test_independent_flags_do_not_touch_settings_for_config(self):
        names = {"machine_" + action for action in ACTIONS | {"recommend"}}
        self.assertEqual(set(server.MACHINE_TOOLS), names)
        options = ["--allow-preview", "--allow-catalog", "--allow-machine"]
        with patch.object(machine, "load") as load:
            for flags in product((False, True), repeat=3):
                expected = [opt for opt, enabled in zip(options, flags) if enabled]
                with redirect_stdout(StringIO()) as out:
                    self.assertEqual(cli(*expected, "--config"), 0)
                cfg = json.loads(out.getvalue())["mcpServers"]["cad-probe"]
                self.assertEqual(cfg["args"][2:], ["mcp", "probe", *expected])
                s = server.Server("probe", *flags)
                allowed = set(server.tools_for(*flags[:2]))
                if flags[2]:
                    allowed.update(names)
                self.assertEqual(set(s.tools), allowed)
                if not flags[2]:
                    s.ready = True
                    for name in names:
                        reply = s.process(
                            {
                                "jsonrpc": "2.0",
                                "id": 1,
                                "method": "tools/call",
                                "params": {"name": name},
                            }
                        )
                        self.assertEqual(reply["error"]["code"], -32602)
            load.assert_not_called()

    def test_apply_overrides_only_on_opt_in_with_safe_failure(self):
        with (
            patch.object(machine, "load") as load,
            patch.object(machine, "apply") as apply,
            patch.object(server, "_serve", return_value=0) as serve,
        ):
            self.assertEqual(cli("--allow-catalog"), 0)
            load.assert_not_called()
            apply.assert_not_called()
            self.assertEqual(cli("--allow-machine"), 0)
            apply.assert_called_once_with(load.return_value)
            load.side_effect = ValueError("private/settings")
            with redirect_stderr(StringIO()) as err:
                self.assertEqual(cli("--allow-machine"), 1)
            self.assertNotIn("private", err.getvalue())
            self.assertEqual(serve.call_count, 2)

    def test_machine_schemas_and_dispatch(self):
        s = server.Server("probe", machine=True)
        with (
            patch("workshop.capabilities.read", return_value={"ok": True}) as read,
            patch.object(server.records, "project") as project,
        ):
            for name in server.MACHINE_TOOLS:
                tool = s.tools[name]
                self.assertTrue(tool["annotations"]["readOnlyHint"])
                self.assertFalse(tool["annotations"]["openWorldHint"])
                schema = tool["inputSchema"]
                self.assertFalse(schema["additionalProperties"])
                if name == "machine_recommend":
                    self.assertEqual(schema["required"], ["task"])
                    self.assertEqual(set(schema["properties"]["task"]["enum"]), TASKS)
                    continue
                self.assertEqual(schema["properties"], {})
                self.assertEqual(schema["required"], [])
                reply = s.call(name, {})
                self.assertFalse(reply["isError"])
                self.assertEqual(json.loads(reply["content"][0]["text"]), {"ok": True})
                read.assert_called_with(name.removeprefix("machine_"))
            for task in TASKS:
                args = {
                    "task": task,
                    "ram_mib": 1,
                    "vram_mib": 512,
                    "disk_mib": 2**31 - 1,
                }
                self.assertFalse(s.call("machine_recommend", args)["isError"])
                read.assert_called_with("recommend", **args)
            project.assert_not_called()

    def test_recommendation_requires_initialized_connection(self):
        s = server.Server("probe", machine=True)
        request = {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "machine_recommend", "arguments": {"task": "build"}},
        }
        with patch("workshop.capabilities.read", return_value={}) as read:
            self.assertEqual(s.process(request)["error"]["code"], -32002)
            read.assert_not_called()
            s.process(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-11-25"},
                }
            )
            s.process({"jsonrpc": "2.0", "method": "notifications/initialized"})
            self.assertFalse(s.process(request)["result"]["isError"])
            read.assert_called_once_with("recommend", task="build")

    def test_reject_bad_inputs_before_any_read(self):
        s = server.Server("probe", machine=True)
        with patch("workshop.capabilities.read") as read:
            for name in server.MACHINE_TOOLS:
                for args in (None, [], {"path": "private"}, {"project": "other"}):
                    self.assertTrue(s.call(name, args)["isError"])
                if name != "machine_recommend":
                    self.assertTrue(s.call(name, {"task": "render"})["isError"])
            for task in (None, "other", "RENDER", ["build"], True):
                self.assertTrue(s.call("machine_recommend", {"task": task})["isError"])
            self.assertTrue(s.call("machine_recommend", {})["isError"])
            for key in ("ram_mib", "vram_mib", "disk_mib"):
                for value in (True, 1.5, "1", 0, -1, 2**31, None):
                    args = {"task": "render", key: value}
                    self.assertTrue(s.call("machine_recommend", args)["isError"])
            reply = s.call("machine_recommend", {"task": "render", "save": True})
            self.assertTrue(reply["isError"])
            read.assert_not_called()

    def test_station_failures_and_oversized_results_are_private(self):
        s = server.Server("probe", machine=True)
        with patch("workshop.capabilities.read") as read:
            read.side_effect = [
                OSError("private/path"),
                {"value": "private" * server.MAX_MACHINE_BYTES},
                {"private": float("nan")},
                "private",
            ]
            for _ in range(4):
                reply = s.call("machine_inventory", {})
                self.assertTrue(reply["isError"])
                self.assertNotIn("private", str(reply))
                self.assertLess(len(str(reply)), 300)
