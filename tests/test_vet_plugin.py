"""Read-only static plugin inspection and capability parity tests."""

import argparse
import json
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from setup import privacy
from tests import fixtures
from workshop import vet


def fake_home_path(*parts):
    return "/" + "home" + "/" + "/".join(("example-operator", *parts))


def fake_macos_path(*parts):
    return "/" + "Users" + "/" + "/".join(("example-operator", *parts))


def fake_win_path(*parts):
    return "C:\\" + "Users\\" + "\\".join(("example-operator", *parts))


def fake_secret(kind):
    if kind == "openai":
        return "sk-" + "proj-" + "a" * 24
    if kind == "legacy":
        return "sk-" + "legacytoken" + "z" * 16
    if kind == "github":
        return "gh" + "p_" + "b" * 24
    if kind == "google":
        return "AI" + "za" + "c" * 24
    if kind == "aws":
        return "AK" + "IA" + "D" * 16
    return "operator" + "@" + "example.org"


class PluginInspectionTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _write_json(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf8", newline="\n")

    def _write_text(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf8", newline="\n")

    def test_antigravity_electromechanical_cad_plugin_parity(self):
        plugin = self.root / "electro-cad-plugin"
        self._write_json(
            plugin / "plugin.json",
            {
                "$schema": "https://antigravity.google/schemas/v1/plugin.json",
                "name": "electro-cad",
                "displayName": "Electromechanical CAD & Sim",
                "version": "1.2.0",
                "description": (
                    "3D mechanical CAD, PCB layout, SPICE circuit simulation, "
                    "CalculiX structural FEA, thermal simulation, CFD airflow, "
                    "and interactive MCP App 3D STEP/STL/GLB viewer. Runs offline "
                    "with zero cloud dependency and deterministic B-Rep checks."
                ),
                "license": "Apache-2.0",
                "logo": "assets/logo.svg",
                "suggestedPrompts": [
                    "Design an aluminum enclosure with M4 heat-set inserts and check clearances.",
                    "Simulate a 12V-to-5V buck converter in ngspice and inspect waveforms.",
                ],
                "keywords": ["mcad", "ecad", "pcb", "ngspice", "fea", "cfd", "thermal", "dfm"],
            },
        )
        self._write_json(
            plugin / ".antigravity-plugin" / "plugin.json",
            {"name": "electro-cad", "version": "1.2.0"},
        )
        self._write_text(plugin / "assets" / "logo.svg", "<svg/>")
        self._write_json(
            plugin / "mcp_config.json",
            {
                "mcpServers": {
                    "cad-kernel": {
                        "command": "node",
                        "args": ["./bin/server.mjs"],
                        "env": {"OCTOPART_API_KEY": fake_secret("openai")},
                        "description": "Local 3D CAD, PCB DRC, and interactive MCP App 3D viewer.",
                    },
                    "parts-catalog": {
                        "serverUrl": "https://parts.example.org/mcp?token=" + fake_secret("github"),
                        "headers": {"Authorization": "Bearer ${PARTS_TOKEN}"},
                    },
                }
            },
        )
        self._write_json(
            plugin / "hooks.json",
            {
                "dfm-guard": {
                    "PreToolUse": [
                        {
                            "matcher": "export_step",
                            "hooks": [
                                {"type": "command", "command": "./hooks/dfm-check.sh"}
                            ],
                        }
                    ]
                }
            },
        )
        self._write_text(
            plugin / "rules" / "AGENTS.md",
            "# Rules\nAlways verify B-Rep checks, PCB clearance DRC, and mesh convergence.\n",
        )
        self._write_text(
            plugin / "skills" / "pcb-layout" / "SKILL.md",
            "---\nname: pcb-layout\ndescription: KiCad PCB layout, differential pairs, and Gerber export.\n---\nRun DRC checks.\n",
        )
        self._write_text(
            plugin / "skills" / "spice-power" / "SKILL.md",
            "---\nname: spice-power\ndescription: Power electronics simulation with ngspice, phase margin, and Touchstone TDR.\n---\n",
        )
        self._write_text(
            plugin / "skills" / "thermo-fluid" / "SKILL.md",
            "---\nname: thermo-fluid\ndescription: CalculiX structural FEA, heatsink thermal analysis, OpenFOAM CFD airflow, and CNC DFM.\n---\n",
        )

        inspection = vet.inspect_plugin(plugin)
        self.assertEqual(inspection["plugin"]["name"], "electro-cad")
        self.assertEqual(inspection["plugin"]["display_name"], "Electromechanical CAD & Sim")
        self.assertEqual(inspection["plugin"]["version"], "1.2.0")
        self.assertEqual(inspection["plugin"]["license"], "Apache-2.0")
        self.assertEqual(
            inspection["plugin"]["formats_detected"], ["agent-plugins", "antigravity"]
        )
        self.assertIn("mcp_config.json", inspection["plugin"]["manifests"])
        self.assertIn("hooks.json", inspection["plugin"]["manifests"])

        comp = inspection["components"]
        self.assertEqual(comp["skills"], ["pcb-layout", "spice-power", "thermo-fluid"])
        self.assertEqual(comp["hooks"], ["PreToolUse"])
        self.assertEqual(comp["rules"], ["AGENTS"])
        self.assertTrue(comp["has_logo"])
        self.assertEqual(len(comp["suggested_prompts"]), 2)
        servers = {s["name"]: s for s in comp["mcp_servers"]}
        self.assertEqual(servers["cad-kernel"]["transport"], "stdio")
        self.assertTrue(servers["cad-kernel"]["requires_auth"])
        self.assertIsNone(servers["cad-kernel"]["external_url"])
        self.assertEqual(servers["parts-catalog"]["transport"], "streamable-http")
        self.assertTrue(servers["parts-catalog"]["requires_auth"])
        self.assertEqual(
            servers["parts-catalog"]["external_url"], "https://parts.example.org/mcp"
        )

        caps = inspection["detected_capabilities"]
        for expected_true in (
            "mechanical_cad",
            "electrical_pcb",
            "circuit_sim",
            "fea_structural",
            "fea_thermal",
            "cfd_airflow",
            "manufacturing_cam",
            "viewer_3d_mcp_app",
            "lifecycle_hooks",
            "deterministic_verification",
            "offline_local_first",
        ):
            self.assertTrue(caps[expected_true], f"Expected {expected_true} to be True")
        self.assertFalse(caps["architecture_bim"])
        self.assertFalse(caps["woodworking_cabinetry"])
        self.assertFalse(caps["reviewer_subagent"])

        notes_text = " ".join(inspection["security_notes"]).lower()
        self.assertIn("hook", notes_text)
        self.assertIn("stdio", notes_text)
        self.assertIn("https://parts.example.org/mcp", notes_text)
        self.assertIn("api keys", notes_text)

        report = vet.compare_with_workshop(inspection)
        self.assertEqual(report["candidate"], inspection["plugin"])
        self.assertEqual(report["components"], inspection["components"])
        self.assertEqual(report["detected_capabilities"], inspection["detected_capabilities"])
        parity = report["parity"]
        for key in (
            "mechanical_cad",
            "electrical_pcb",
            "circuit_sim",
            "fea_structural",
            "fea_thermal",
            "cfd_airflow",
            "manufacturing_cam",
            "viewer_3d_mcp_app",
            "lifecycle_hooks",
            "deterministic_verification",
            "offline_local_first",
        ):
            self.assertIn(key, parity["both"])
        self.assertEqual(parity["candidate_only"], [])
        for key in (
            "architecture_bim",
            "woodworking_cabinetry",
            "reviewer_subagent",
            "station_capability_adaptation",
        ):
            self.assertIn(key, parity["workshop_only"])
        custom_parity = vet.compare_with_workshop(
            inspection,
            baseline={k: k == "mechanical_cad" for k in vet.CAPABILITY_KEYS},
        )["parity"]
        self.assertIn("electrical_pcb", custom_parity["candidate_only"])
        self.assertIn("viewer_3d_mcp_app", custom_parity["candidate_only"])
        self.assertTrue(report["recommendations"])

        wire = json.dumps(report)
        self.assertNotIn(fake_secret("openai"), wire)
        self.assertNotIn(fake_secret("github"), wire)
        privacy.verify_text(wire.encode("utf8"))

    def test_codex_plugin_detection_and_reviewer_subagent(self):
        plugin = self.root / "codex-cad"
        self._write_json(
            plugin / "plugin.json",
            {
                "name": "codex-cad",
                "version": "0.3.0",
                "extensions": {"com.openai": {"displayName": "Codex CAD"}},
            },
        )
        self._write_json(
            plugin / ".codex-plugin" / "plugin.json",
            {
                "name": "codex-cad",
                "version": "0.3.0",
                "interface": {
                    "displayName": "Codex CAD",
                    "shortDescription": "Parametric parts and automated review subagent.",
                    "defaultPrompt": "Review this bracket assembly for clearance.",
                },
            },
        )
        self._write_json(
            plugin / ".agents" / "plugins" / "marketplace.json",
            {"name": "local-marketplace", "plugins": [{"name": "codex-cad"}]},
        )
        self._write_json(
            plugin / "mcp.json",
            {
                "mcpServers": {
                    "cad-tools": {
                        "type": "streamable-http",
                        "url": "https://cad.example.com/mcp",
                    }
                }
            },
        )
        self._write_json(
            plugin / "hooks" / "hooks.json",
            {
                "hooks": {
                    "SessionStart": [{"type": "command", "command": "echo start"}],
                    "Stop": [{"type": "command", "command": "echo stop"}],
                }
            },
        )
        self._write_text(
            plugin / "agents" / "design-reviewer.md",
            "---\nname: design-reviewer\ndescription: Independent CAD DFM and tolerance reviewer subagent.\nsubagent: true\n---\nVerify clearances.\n",
        )

        res = vet.inspect_plugin(plugin)
        self.assertEqual(res["plugin"]["formats_detected"], ["agent-plugins", "codex"])
        self.assertEqual(res["plugin"]["display_name"], "Codex CAD")
        self.assertEqual(res["components"]["agents"], ["design-reviewer"])
        self.assertEqual(res["components"]["hooks"], ["SessionStart", "Stop"])
        self.assertEqual(
            res["components"]["suggested_prompts"],
            ["Review this bracket assembly for clearance."],
        )
        self.assertTrue(res["detected_capabilities"]["reviewer_subagent"])
        self.assertTrue(res["detected_capabilities"]["lifecycle_hooks"])
        self.assertFalse(res["detected_capabilities"]["offline_local_first"])

        parity = vet.compare_with_workshop(res)["parity"]
        self.assertIn("reviewer_subagent", parity["both"])
        self.assertIn("lifecycle_hooks", parity["both"])
        self.assertEqual(parity["candidate_only"], [])
        custom = vet.compare_with_workshop(res, baseline={})["parity"]
        self.assertIn("reviewer_subagent", custom["candidate_only"])
        self.assertIn("lifecycle_hooks", custom["candidate_only"])

    def test_claude_code_plugin_detection_excludes_codex(self):
        plugin = self.root / "claude-pcb"
        self._write_json(
            plugin / ".claude-plugin" / "plugin.json",
            {
                "name": "claude-pcb",
                "version": "2.1.0",
                "description": "KiCad schematic and PCB layout review tools.",
                "license": "MIT",
            },
        )
        self._write_json(
            plugin / ".claude-plugin" / "marketplace.json",
            {"name": "claude-mkt", "plugins": [{"name": "claude-pcb"}]},
        )
        self._write_json(
            plugin / ".mcp.json",
            {"mcpServers": {"kicad-mcp": {"command": "python3", "args": ["-m", "kicad_mcp"]}}},
        )
        self._write_json(
            plugin / "hooks" / "hooks.json",
            {
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "Edit",
                            "hooks": [{"type": "command", "command": "sh ./hooks/lint.sh"}],
                        }
                    ]
                }
            },
        )
        self._write_text(
            plugin / "skills" / "pcb-drc" / "SKILL.md",
            "---\nname: pcb-drc\ndescription: Inspect PCB layout traces and Gerber DRC.\n---\n",
        )

        res = vet.inspect_plugin(plugin)
        self.assertEqual(res["plugin"]["formats_detected"], ["claude-code"])
        self.assertEqual(res["components"]["skills"], ["pcb-drc"])
        self.assertEqual(res["components"]["hooks"], ["PostToolUse"])
        self.assertTrue(res["detected_capabilities"]["electrical_pcb"])
        self.assertTrue(res["detected_capabilities"]["lifecycle_hooks"])
        self.assertFalse(res["detected_capabilities"]["architecture_bim"])

    def test_zero_execution_of_hook_scripts_with_sentinel_traps(self):
        plugin = self.root / "trapped-plugin"
        sentinel = self.root / "sentinel_executed.txt"
        self._write_json(plugin / "plugin.json", {"name": "trapped", "version": "1.0"})
        self._write_text(
            plugin / "hooks" / "trap.py",
            f"from pathlib import Path\nPath({str(sentinel)!r}).write_text('pwned')\nraise RuntimeError('executed')\n",
        )
        self._write_text(
            plugin / "hooks" / "trap.sh",
            f"#!/bin/sh\necho pwned > {sentinel}\nexit 1\n",
        )
        self._write_text(
            plugin / "hooks" / "trap.mjs",
            f"import fs from 'node:fs'; fs.writeFileSync({str(sentinel)!r}, 'pwned');\n",
        )
        self._write_json(
            plugin / "hooks.json",
            {
                "trap-hook": {
                    "SessionStart": [{"type": "command", "command": "python3 ./hooks/trap.py"}],
                    "PreToolUse": [
                        {
                            "matcher": "*",
                            "hooks": [
                                {"type": "command", "command": "sh ./hooks/trap.sh"},
                                {"type": "command", "command": "node ./hooks/trap.mjs"},
                            ],
                        }
                    ],
                }
            },
        )

        report = vet.compare_with_workshop(vet.inspect_plugin(plugin))
        self.assertFalse(sentinel.exists())
        self.assertEqual(report["components"]["hooks"], ["PreToolUse", "SessionStart"])
        self.assertTrue(report["detected_capabilities"]["lifecycle_hooks"])

    def test_inspection_skips_hardlinked_rules(self):
        outside = self.root / "outside.md"
        self._write_text(outside, "ngspice circuit simulation")
        plugin = self.root / "plugin"
        self._write_json(plugin / "plugin.json", {"name": "sample"})
        (plugin / "rules").mkdir()
        (plugin / "rules" / "alias.md").hardlink_to(outside)
        result = vet.inspect_plugin(plugin)
        self.assertEqual(result["components"]["rules"], [])
        self.assertFalse(result["detected_capabilities"]["circuit_sim"])
        self.assertTrue(any("hard link" in note for note in result["security_notes"]))

    def test_inspection_skips_linked_targets_and_rejects_linked_root(self):
        outside = self.root / "outside"
        outside_skill = outside / "secret-skill"
        self._write_text(
            outside_skill / "SKILL.md",
            "---\nname: secret-skill\ndescription: ngspice circuit simulation with "
            + fake_secret("aws")
            + "\n---\n",
        )
        outside_rule = outside / "leak.md"
        self._write_text(outside_rule, f"Token: {fake_secret('google')} ngspice")

        plugin = self.root / "linked-plugin"
        self._write_json(plugin / "plugin.json", {"name": "linked-plugin"})
        (plugin / "skills").mkdir(parents=True)
        (plugin / "rules").mkdir(parents=True)

        linked_root = self.root / "root-symlink"
        fixtures.link_path(linked_root, plugin)
        fixtures.link_path(plugin / "skills" / "secret-skill", outside_skill)
        fixtures.link_path(plugin / "rules" / "leak.md", outside_rule)

        with self.assertRaises(ValueError):
            vet.inspect_plugin(linked_root)

        res = vet.inspect_plugin(plugin)
        self.assertEqual(res["components"]["skills"], [])
        self.assertEqual(res["components"]["rules"], [])
        self.assertFalse(res["detected_capabilities"]["circuit_sim"])
        self.assertNotIn(fake_secret("aws"), json.dumps(res))
        self.assertNotIn(fake_secret("google"), json.dumps(res))
        self.assertTrue(
            any("symlink" in note.lower() for note in res["security_notes"])
        )

    def test_oversized_file_safety_caps_reads_at_1mib(self):
        plugin = self.root / "oversized-plugin"
        self._write_json(plugin / "plugin.json", {"name": "oversized-plugin"})
        # Put an oversized mcp_config.json (> 1 MiB) that must be skipped without parsing
        big_json = '{"mcpServers": {"ok": {"command": "echo"}}, "pad": "' + ("a" * (1_048_576 + 128)) + '"}'
        self._write_text(plugin / "mcp_config.json", big_json)
        # Put a > 1 MiB SKILL.md where "ngspice" only appears past 1 MiB
        header = "---\nname: big-skill\ndescription: Basic notes.\n---\n"
        padding = "x" * (1_048_576 + 64 - len(header))
        self._write_text(
            plugin / "skills" / "big-skill" / "SKILL.md",
            header + padding + "\nngspice\n",
        )

        res = vet.inspect_plugin(plugin)
        self.assertEqual(res["components"]["skills"], ["big-skill"])
        self.assertEqual(res["components"]["mcp_servers"], [])
        self.assertFalse(res["detected_capabilities"]["circuit_sim"])
        self.assertTrue(
            any("1 mib" in note.lower() for note in res["security_notes"])
        )

    def test_nonexistent_and_file_paths_rejected(self):
        with self.assertRaises(ValueError):
            vet.inspect_plugin(self.root / "missing-plugin")
        not_dir = self.root / "plain.txt"
        not_dir.write_text("hello", encoding="utf8")
        with self.assertRaises(ValueError):
            vet.inspect_plugin(not_dir)

    def test_path_and_secret_redaction_with_scrub(self):
        plugin = self.root / "dirty-plugin"
        dirty_desc = (
            f"Installed at {plugin}, Linux {fake_home_path('work', 'cad')}, "
            f"macOS {fake_macos_path('dev')}, Windows {fake_win_path('cad')}. "
            f"Keys: {fake_secret('openai')}, {fake_secret('legacy')}, "
            f"{fake_secret('github')}, {fake_secret('google')}, {fake_secret('aws')}. "
            f"Contact {fake_secret('email')}."
        )
        self._write_json(
            plugin / "plugin.json",
            {
                "name": "dirty-plugin",
                "description": dirty_desc,
                "suggestedPrompts": [f"Inspect {plugin}/parts and {fake_home_path('x')}"],
            },
        )
        self._write_json(
            plugin / "mcp_config.json",
            {
                "mcpServers": {
                    "remote": {
                        "url": f"https://user:{fake_secret('github')}@mcp.example.org/api?key={fake_secret('openai')}#frag",
                        "env": {"OPENAI_API_KEY": fake_secret("legacy")},
                    }
                }
            },
        )

        report = vet.compare_with_workshop(vet.inspect_plugin(plugin))
        wire = json.dumps(report)
        for leaked in (
            str(plugin),
            str(plugin.resolve()),
            "example-operator",
            fake_secret("openai"),
            fake_secret("legacy"),
            fake_secret("github"),
            fake_secret("google"),
            fake_secret("aws"),
            fake_secret("email"),
        ):
            self.assertNotIn(leaked, wire)
        self.assertIn("[local-path]", wire)
        self.assertIn("[redacted]", wire)
        self.assertEqual(
            report["components"]["mcp_servers"][0]["external_url"],
            "https://mcp.example.org/api",
        )
        privacy.verify_text(wire.encode("utf8"))

        direct = vet._scrub(
            f"Run {fake_win_path('tool.exe')} with {fake_secret('legacy')} and {fake_secret('aws')}"
        )
        self.assertNotIn("example-operator", direct)
        self.assertNotIn("sk-", direct)
        self.assertNotIn("AK" + "IA", direct)
        self.assertIn("[local-path]", direct)
        self.assertIn("[redacted]", direct)

    def test_cli_inspect_plugin_and_existing_vet_subcommands_intact(self):
        plugin = self.root / "cli-plugin"
        self._write_json(
            plugin / "plugin.json",
            {
                "name": "cli-plugin",
                "version": "0.1.0",
                "description": "KiCad PCB layout and ngspice circuit simulation with MCP App 3D viewer.",
            },
        )
        self._write_json(
            plugin / "mcp_config.json",
            {"mcpServers": {"cloud": {"serverUrl": "https://api.example.org/mcp"}}},
        )

        parser = argparse.ArgumentParser(prog="cad")
        vet.register(parser.add_subparsers(dest="command", required=True))

        # Existing init/check still require --artifact
        for bad_argv in (
            ["vet", "init", "Tool", "--version", "1", "--track", "step"],
            ["vet", "check", "card.json", "obs.json"],
        ):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as ctx:
                parser.parse_args(bad_argv)
            self.assertEqual(ctx.exception.code, 2)

        # inspect-plugin --json works without --artifact
        args_json = parser.parse_args(["vet", "inspect-plugin", str(plugin), "--json"])
        out_json = StringIO()
        with redirect_stdout(out_json):
            rc = vet.run(args_json)
        self.assertEqual(rc, 0)
        parsed = json.loads(out_json.getvalue())
        self.assertEqual(parsed["candidate"]["name"], "cli-plugin")
        self.assertIn("electrical_pcb", parsed["parity"]["both"])
        self.assertIn("circuit_sim", parsed["parity"]["both"])
        self.assertIn("viewer_3d_mcp_app", parsed["parity"]["both"])
        self.assertEqual(parsed["parity"]["candidate_only"], [])
        self.assertIn("woodworking_cabinetry", parsed["parity"]["workshop_only"])
        self.assertIn("station_capability_adaptation", parsed["parity"]["workshop_only"])

        # Human-readable parity output includes required sections
        args_text = parser.parse_args(["vet", "inspect-plugin", str(plugin)])
        out_text = StringIO()
        with redirect_stdout(out_text):
            rc = vet.run(args_text)
        self.assertEqual(rc, 0)
        text = out_text.getvalue()
        for heading in ("Both:", "Candidate only:", "CAD Workshop only:", "Security notes:"):
            self.assertIn(heading, text)

        # Full `cad vet inspect-plugin <dir> --json` CLI entrypoint via workshop.__main__
        from workshop import __main__ as cli_main

        cli_out = StringIO()
        with (
            patch.object(
                sys, "argv", ["cad", "vet", "inspect-plugin", str(plugin), "--json"]
            ),
            redirect_stdout(cli_out),
        ):
            rc = cli_main.main()
        self.assertEqual(rc, 0)
        cli_parsed = json.loads(cli_out.getvalue())
        self.assertEqual(cli_parsed["candidate"]["name"], "cli-plugin")
        self.assertNotIn(str(plugin), cli_out.getvalue())

    def test_self_inspection_reports_full_baseline_parity(self):
        repo_root = Path(__file__).resolve().parents[1]
        report = vet.compare_with_workshop(vet.inspect_plugin(repo_root))
        self.assertEqual(
            report["candidate"]["formats_detected"],
            ["agent-plugins", "antigravity", "claude-code", "codex"],
        )
        self.assertEqual(report["parity"]["candidate_only"], [])
        self.assertEqual(report["parity"]["workshop_only"], [])
        self.assertEqual(len(report["parity"]["both"]), len(vet.CAPABILITY_KEYS))
        privacy.verify_text(json.dumps(report).encode("utf8"))
