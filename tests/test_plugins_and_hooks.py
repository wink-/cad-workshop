"""Validate cross-agent plugin manifests, MCP configs, rules, launcher, and hooks."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from setup import plugin_mcp, privacy

ROOT = Path(__file__).resolve().parents[1]

OWNED_FILES = (
    "assets/logo.svg",
    "setup/plugin_mcp.py",
    "plugin.json",
    ".antigravity-plugin/plugin.json",
    ".claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    ".agents/plugins/marketplace.json",
    "mcp.json",
    "mcp_config.json",
    ".mcp.json",
    "hooks.json",
    "hooks/hooks.json",
    "hooks/session_start.py",
    "hooks/pre_tool_use.py",
    "hooks/post_tool_use.py",
    "agents/cad-reviewer.md",
    "rules/AGENTS.md",
    ".agents/rules/mechanical-design.md",
    ".agents/rules/bim-architecture.md",
    ".agents/rules/electronics-ecad.md",
    ".agents/rules/privacy-and-git.md",
    "docs/plugins.md",
    "tests/test_plugins_and_hooks.py",
)

ANTIGRAVITY_V1_SCHEMA_KEYS = {
    "$schema",
    "name",
    "displayName",
    "version",
    "description",
    "logo",
    "suggestedPrompts",
    "skills",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
}

EXPECTED_PYTHON = sys.executable


def _parse_frontmatter(path: Path) -> tuple[dict[str, str], str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"\A---\n(.*?)\n---\n(.*)\Z", text, re.DOTALL)
    if not match:
        raise AssertionError(f"Missing YAML frontmatter in {path}")
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise AssertionError(f"Malformed frontmatter line in {path}: {line!r}")
        meta[key.strip()] = value.strip()
    return meta, match.group(2)


def _run_hook(script: str, payload: str | dict | None, *, env: dict | None = None):
    if payload is None:
        stdin_text = ""
    elif isinstance(payload, str):
        stdin_text = payload
    else:
        stdin_text = json.dumps(payload)
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    proc = subprocess.run(
        [EXPECTED_PYTHON, "-Es", str(ROOT / script)],
        input=stdin_text,
        text=True,
        cwd=ROOT,
        env=merged_env,
        capture_output=True,
        check=False,
    )
    return proc


class PluginManifestsAndPrivacyTests(TestCase):
    def test_owned_files_exist_and_pass_privacy(self):
        for rel in OWNED_FILES:
            path = ROOT / rel
            self.assertTrue(path.is_file(), f"Missing owned file: {rel}")
            self.assertFalse(path.is_symlink(), f"Symlink disallowed: {rel}")
            raw = path.read_bytes()
            privacy.verify_text(raw)
            for idx, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
                self.assertEqual(
                    line,
                    line.rstrip(" \t\r"),
                    f"Trailing whitespace in {rel}:{idx}",
                )

    def test_logo_svg_is_square_valid_xml_with_brand_palette(self):
        svg_path = ROOT / "assets/logo.svg"
        text = svg_path.read_text(encoding="utf-8")
        root = ET.fromstring(text)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertEqual(root.attrib.get("width"), "128")
        self.assertEqual(root.attrib.get("height"), "128")
        self.assertEqual(root.attrib.get("viewBox"), "0 0 128 128")
        for color in ("#136353", "#8ce4c7", "#102f35"):
            self.assertIn(color, text)

    def test_manifests_and_configs_are_consistent(self):
        py_meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        version = py_meta["project"]["version"]
        self.assertEqual(version, "0.19.0")

        json_files = (
            "plugin.json",
            ".antigravity-plugin/plugin.json",
            ".claude-plugin/plugin.json",
            ".claude-plugin/marketplace.json",
            ".agents/plugins/marketplace.json",
            "mcp.json",
            "mcp_config.json",
            ".mcp.json",
            "hooks.json",
            "hooks/hooks.json",
        )
        docs = {
            rel: json.loads((ROOT / rel).read_text(encoding="utf-8"))
            for rel in json_files
        }

        root_manifest = docs["plugin.json"]
        self.assertEqual(
            root_manifest["$schema"],
            "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
        )
        self.assertEqual(root_manifest["name"], "cad-workshop")
        self.assertEqual(root_manifest["version"], version)
        self.assertEqual(root_manifest["license"], "MIT")
        openai_ext = root_manifest["extensions"]["com.openai"]
        self.assertEqual(openai_ext["interface"]["displayName"], "CAD Workshop")
        self.assertEqual(openai_ext["interface"]["brandColor"], "#136353")
        self.assertEqual(len(openai_ext["interface"]["defaultPrompt"]), 3)
        agy_ext = root_manifest["extensions"]["com.google.antigravity"]
        self.assertEqual(agy_ext["displayName"], "CAD Workshop")
        self.assertEqual(len(agy_ext["suggestedPrompts"]), 3)

        agy = docs[".antigravity-plugin/plugin.json"]
        self.assertEqual(set(agy.keys()), ANTIGRAVITY_V1_SCHEMA_KEYS)
        self.assertEqual(agy["$schema"], "https://antigravity.google/schemas/v1/plugin.json")
        self.assertEqual(agy["name"], "cad-workshop")
        self.assertEqual(agy["displayName"], "CAD Workshop")
        self.assertEqual(agy["version"], version)
        self.assertEqual(agy["license"], "MIT")
        self.assertLessEqual(len(agy["suggestedPrompts"]), 3)
        self.assertEqual(agy["skills"], [".agents/skills"])

        claude = docs[".claude-plugin/plugin.json"]
        self.assertEqual(claude["name"], "cad-workshop")
        self.assertEqual(claude["displayName"], "CAD Workshop")
        self.assertEqual(claude["version"], version)
        self.assertEqual(claude["license"], "MIT")

        claude_mkt = docs[".claude-plugin/marketplace.json"]
        self.assertEqual(claude_mkt["name"], "cad-workshop")
        self.assertEqual(claude_mkt["plugins"][0]["name"], "cad-workshop")
        self.assertEqual(claude_mkt["plugins"][0]["version"], version)
        self.assertEqual(claude_mkt["plugins"][0]["source"], "./")

        codex_mkt = docs[".agents/plugins/marketplace.json"]
        self.assertEqual(codex_mkt["name"], "cad-workshop")
        self.assertEqual(codex_mkt["plugins"][0]["name"], "cad-workshop")
        self.assertEqual(
            codex_mkt["plugins"][0]["source"], {"source": "local", "path": "./"}
        )

        # Verify every file/directory referenced across manifests exists.
        referenced = [
            openai_ext["interface"]["logo"],
            openai_ext["hooks"],
            openai_ext["onboardingSkill"],
            agy_ext["logo"],
            agy["logo"],
            *agy["skills"],
            *claude["skills"],
            *claude["agents"],
            claude["hooks"],
            claude["mcpServers"],
        ]
        for target in referenced:
            clean = target[2:] if target.startswith("./") else target
            self.assertTrue((ROOT / clean).exists(), f"Missing target: {target}")

        # Verify MCP configs all invoke setup/plugin_mcp.py cleanly.
        self.assertEqual(
            docs["mcp.json"]["$schema"],
            "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json",
        )
        self.assertEqual(
            docs["mcp.json"]["mcpServers"]["cad-workshop"]["args"],
            ["${PLUGIN_ROOT}/setup/plugin_mcp.py"],
        )
        self.assertEqual(
            docs["mcp_config.json"]["mcpServers"]["studio"]["args"],
            ["${PLUGIN_ROOT}/setup/plugin_mcp.py"],
        )
        self.assertEqual(
            docs["mcp_config.json"]["mcpServers"]["studio"]["env"],
            {"CAD_PLUGIN_DATA": "${PLUGIN_DATA}"},
        )
        self.assertEqual(
            docs[".mcp.json"]["mcpServers"]["cad-workshop"]["args"],
            ["${CLAUDE_PLUGIN_ROOT}/setup/plugin_mcp.py"],
        )
        for cfg in (docs["mcp.json"], docs["mcp_config.json"], docs[".mcp.json"]):
            server_entry = next(iter(cfg["mcpServers"].values()))
            self.assertEqual(server_entry["command"], "python3")
            self.assertTrue(server_entry["args"][0].endswith("/setup/plugin_mcp.py"))

        # Verify Antigravity hooks.json and Codex/Claude hooks/hooks.json structures.
        agy_hooks = docs["hooks.json"]["cad-workshop"]
        self.assertEqual(
            set(agy_hooks.keys()), {"SessionStart", "PreToolUse", "PostToolUse"}
        )
        self.assertEqual(
            agy_hooks["SessionStart"][0]["command"], "python3 ./hooks/session_start.py"
        )
        self.assertIn("matcher", agy_hooks["PreToolUse"][0])
        for event_name in ("PreToolUse", "PostToolUse"):
            tokens = set(agy_hooks[event_name][0]["matcher"].split("|"))
            for claude_only in ("Edit", "Write", "NotebookEdit"):
                self.assertNotIn(claude_only, tokens)
        self.assertEqual(
            agy_hooks["PreToolUse"][0]["hooks"][0]["command"],
            "python3 ./hooks/pre_tool_use.py",
        )
        self.assertEqual(
            agy_hooks["PostToolUse"][0]["hooks"][0]["command"],
            "python3 ./hooks/post_tool_use.py",
        )

        cc_hooks = docs["hooks/hooks.json"]["hooks"]
        self.assertEqual(
            set(cc_hooks.keys()), {"SessionStart", "PreToolUse", "PostToolUse"}
        )
        for event, script_name in (
            ("SessionStart", "session_start.py"),
            ("PreToolUse", "pre_tool_use.py"),
            ("PostToolUse", "post_tool_use.py"),
        ):
            group = cc_hooks[event][0]
            self.assertIn("matcher", group)
            self.assertEqual(
                group["hooks"][0]["command"],
                f'python3 "${{CLAUDE_PLUGIN_ROOT}}/hooks/{script_name}"',
            )

    def test_subagent_rules_and_docs_metadata(self):
        agent_meta, agent_body = _parse_frontmatter(ROOT / "agents/cad-reviewer.md")
        self.assertEqual(agent_meta["name"], "cad-reviewer")
        self.assertEqual(agent_meta["mainAgent"], "true")
        self.assertEqual(agent_meta["subagent"], "true")
        self.assertEqual(agent_meta["model"], "inherit")
        for blocked in (
            "Edit",
            "Write",
            "NotebookEdit",
            "write_to_file",
            "replace_file_content",
            "multi_replace_file_content",
            "edit_file",
            "write_file",
            "run_command",
        ):
            self.assertIn(blocked, agent_meta["disallowedTools"])
        self.assertIn("zero mutation authority", agent_body.lower())

        always_meta, _ = _parse_frontmatter(ROOT / "rules/AGENTS.md")
        self.assertEqual(always_meta["trigger"], "always_on")

        for rel in (
            ".agents/rules/mechanical-design.md",
            ".agents/rules/bim-architecture.md",
            ".agents/rules/electronics-ecad.md",
            ".agents/rules/privacy-and-git.md",
        ):
            meta, _ = _parse_frontmatter(ROOT / rel)
            self.assertIn(meta["trigger"], ("glob", "model_decision"), rel)
            globs = meta.get("globs", "")
            self.assertTrue(globs.startswith('"') and globs.endswith('"'), rel)
            patterns = [p.strip() for p in globs.strip('"').split(",") if p.strip()]
            self.assertGreaterEqual(len(patterns), 2, rel)

        guide = (ROOT / "docs/plugins.md").read_text(encoding="utf-8")
        for needle in (
            "plugins.json",
            "agy plugin install",
            "codex plugin marketplace add",
            "claude plugin marketplace add",
            "--plugin-dir",
            "./cad mcp --studio --config",
        ):
            self.assertIn(needle, guide)


class PluginMcpLauncherTests(TestCase):
    def test_resolve_root_precedence(self):
        with TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "one"
            p2 = Path(tmp) / "two"
            p1.mkdir()
            p2.mkdir()
            self.assertEqual(
                plugin_mcp.resolve_root({"PLUGIN_ROOT": str(p1), "CLAUDE_PLUGIN_ROOT": str(p2)}),
                p1.resolve(),
            )
            self.assertEqual(
                plugin_mcp.resolve_root({"PLUGIN_ROOT": "${PLUGIN_ROOT}", "CLAUDE_PLUGIN_ROOT": str(p2)}),
                p2.resolve(),
            )
            self.assertEqual(plugin_mcp.resolve_root({}), ROOT.resolve())

    def test_resolve_command_posix_and_windows(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            posix_py = base / ".cad/venv/bin/python"
            posix_py.parent.mkdir(parents=True)
            posix_py.write_text("", encoding="utf-8")

            win_py = base / ".cad/venv/Scripts/python.exe"
            win_py.parent.mkdir(parents=True)
            win_py.write_text("", encoding="utf-8")

            py_posix, argv_posix = plugin_mcp.resolve_command(
                base, extra_args=["--allow-preview"], platform_name="Linux"
            )
            self.assertEqual(py_posix, str(posix_py.resolve()))
            self.assertEqual(
                argv_posix,
                [
                    str(posix_py.resolve()),
                    "-Es",
                    str((base / "setup/review_server.py").resolve()),
                    "mcp",
                    "--studio",
                    "--allow-preview",
                ],
            )

            py_win, argv_win = plugin_mcp.resolve_command(
                base, extra_args=["--allow-catalog"], platform_name="Windows"
            )
            self.assertEqual(py_win, str(win_py.resolve()))
            self.assertEqual(
                argv_win,
                [
                    str(win_py.resolve()),
                    "-Es",
                    str((base / "setup/review_server.py").resolve()),
                    "mcp",
                    "--studio",
                    "--allow-catalog",
                ],
            )

    def test_missing_runtime_exits_one_without_leaking_paths(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            with patch.object(plugin_mcp, "_workshop_importable", return_value=False):
                with self.assertRaises(RuntimeError) as ctx:
                    plugin_mcp.resolve_command(base, platform_name="Linux")
                self.assertEqual(str(ctx.exception), plugin_mcp.MISSING_RUNTIME_MESSAGE)

                with patch.dict(os.environ, {"PLUGIN_ROOT": str(base)}, clear=False):
                    from contextlib import redirect_stderr
                    from io import StringIO

                    err = StringIO()
                    with redirect_stderr(err):
                        rc = plugin_mcp.main([])
                    self.assertEqual(rc, 1)
                    self.assertIn(plugin_mcp.MISSING_RUNTIME_MESSAGE, err.getvalue())
                    self.assertNotIn(str(base), err.getvalue())

            # Exercise subprocess execution using an isolated empty root where workshop is absent.
            env = {
                "PATH": os.environ.get("PATH", ""),
                "PLUGIN_ROOT": str(base),
            }
            if "SystemRoot" in os.environ:
                env["SystemRoot"] = os.environ["SystemRoot"]
            proc = subprocess.run(
                [EXPECTED_PYTHON, "-I", str(ROOT / "setup/plugin_mcp.py")],
                cwd=base,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn(plugin_mcp.MISSING_RUNTIME_MESSAGE, proc.stderr)
            self.assertNotIn(str(base), proc.stderr)
            self.assertNotIn(str(ROOT), proc.stderr)

    def test_main_dispatch_posix_execv_and_windows_subprocess(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "setup").mkdir()
            (base / "setup/review_server.py").write_text("", encoding="utf-8")
            posix_py = base / ".cad/venv/bin/python"
            posix_py.parent.mkdir(parents=True)
            posix_py.write_text("", encoding="utf-8")
            win_py = base / ".cad/venv/Scripts/python.exe"
            win_py.parent.mkdir(parents=True)
            win_py.write_text("", encoding="utf-8")

            with (
                patch.dict(os.environ, {"PLUGIN_ROOT": str(base)}, clear=False),
                patch.object(plugin_mcp, "_is_windows", return_value=False),
                patch.object(plugin_mcp.os, "execv") as execv,
            ):
                rc = plugin_mcp.main(["--allow-catalog"])
                self.assertEqual(rc, 0)
                execv.assert_called_once()
                exe, argv = execv.call_args[0]
                self.assertEqual(exe, str(posix_py.resolve()))
                self.assertEqual(argv[-3:], ["mcp", "--studio", "--allow-catalog"])

            with (
                patch.dict(os.environ, {"PLUGIN_ROOT": str(base)}, clear=False),
                patch.object(plugin_mcp, "_is_windows", side_effect=[True, True]),
                patch.object(plugin_mcp.subprocess, "run") as srun,
            ):
                srun.return_value.returncode = 7
                rc = plugin_mcp.main(["--allow-preview"])
                self.assertEqual(rc, 7)
                srun.assert_called_once()
                cmd = srun.call_args[0][0]
                self.assertEqual(cmd[0], str(win_py.resolve()))
                self.assertEqual(cmd[-3:], ["mcp", "--studio", "--allow-preview"])

    def test_mcp_stdio_initialize_roundtrip(self):
        init_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {}},
            }
        )
        proc = subprocess.run(
            [EXPECTED_PYTHON, "-Es", str(ROOT / "setup/plugin_mcp.py")],
            input=init_req + "\n",
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        reply = json.loads(proc.stdout.strip().splitlines()[0])
        self.assertEqual(reply["result"]["serverInfo"]["name"], "cad-workshop")
        self.assertEqual(reply["result"]["serverInfo"]["version"], "0.19.0")


class CrossAgentHooksTests(TestCase):
    def test_session_start_antigravity_claude_and_uninitialized(self):
        agy = _run_hook(
            "hooks/session_start.py",
            {"conversationId": "conv-1", "hookEventName": "SessionStart"},
        )
        self.assertEqual(agy.returncode, 0)
        agy_out = json.loads(agy.stdout)
        self.assertIn("injectSteps", agy_out)
        msg = agy_out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("CAD Workshop checkout", msg)
        self.assertIn(".\\cad.cmd", msg)
        self.assertIn("./cad status --json", msg)
        self.assertIn("./cad start", msg)
        self.assertIn("./cad mcp --studio", msg)
        self.assertNotIn(str(ROOT), msg)

        cc = _run_hook(
            "hooks/session_start.py",
            {"session_id": "sess-1", "hook_event_name": "SessionStart"},
        )
        self.assertEqual(cc.returncode, 0)
        cc_out = json.loads(cc.stdout)
        ctx = cc_out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(cc_out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("ready", ctx)
        self.assertNotIn(str(ROOT), ctx)

        with TemporaryDirectory() as empty_root:
            no_venv = _run_hook(
                "hooks/session_start.py",
                None,
                env={"PLUGIN_ROOT": empty_root},
            )
            self.assertEqual(no_venv.returncode, 0)
            no_venv_out = json.loads(no_venv.stdout)
            ctx_empty = no_venv_out["hookSpecificOutput"]["additionalContext"]
            self.assertIn("not initialized", ctx_empty)
            self.assertNotIn(empty_root, ctx_empty)

    def test_pre_tool_use_blocks_out_and_catalog_across_hosts(self):
        # Antigravity payload writing to out/ -> decision: deny
        agy_block = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "conversationId": "conv-1",
                "hookEventName": "PreToolUse",
                "toolCall": {
                    "id": "call-1",
                    "name": "write_to_file",
                    "args": {"TargetFile": "projects/box/out/rev-1/model.step"},
                },
            },
        )
        self.assertEqual(agy_block.returncode, 0)
        agy_data = json.loads(agy_block.stdout)
        self.assertEqual(agy_data["decision"], "deny")
        self.assertIn("design.toml", agy_data["reason"])

        # Claude Code payload editing .cad/catalog.sqlite3 -> decision: block + permissionDecision: deny
        cc_block = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "session_id": "sess-1",
                "hook_event_name": "PreToolUse",
                "tool_name": "Edit",
                "tool_input": {"file_path": "/opt/personal/.cad/catalog.sqlite3"},
            },
        )
        self.assertEqual(cc_block.returncode, 0)
        cc_data = json.loads(cc_block.stdout)
        self.assertEqual(cc_data["decision"], "block")
        self.assertEqual(cc_data["hookSpecificOutput"]["permissionDecision"], "deny")

        # Codex apply_patch touching out/ -> blocked
        codex_block = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "session_id": "codex-1",
                "tool_name": "apply_patch",
                "tool_input": {
                    "patch": "*** Begin Patch\n*** Update File: out/preview/check.json\n*** End Patch\n"
                },
            },
        )
        self.assertEqual(codex_block.returncode, 0)
        self.assertEqual(json.loads(codex_block.stdout)["decision"], "block")

        # Allowed write to design.toml and read-only view_file on out/
        allowed_toml = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "session_id": "sess-1",
                "tool_name": "Write",
                "tool_input": {"file_path": "projects/box/design.toml"},
            },
        )
        self.assertEqual(allowed_toml.returncode, 0)
        self.assertEqual(json.loads(allowed_toml.stdout), {})

        allowed_read = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "conversationId": "conv-1",
                "toolCall": {
                    "name": "view_file",
                    "args": {"AbsolutePath": "projects/box/out/rev-1/checks.json"},
                },
            },
        )
        self.assertEqual(allowed_read.returncode, 0)
        self.assertEqual(json.loads(allowed_read.stdout), {"decision": "allow"})

        # Antigravity edit_file / write_file using "Path" arg -> deny on protected, allow on design.toml
        agy_edit_out = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "conversationId": "conv-1",
                "hookEventName": "PreToolUse",
                "toolCall": {
                    "id": "call-2",
                    "name": "edit_file",
                    "args": {"Path": "projects/box/out/rev-1/model.step"},
                },
            },
        )
        self.assertEqual(agy_edit_out.returncode, 0)
        self.assertEqual(json.loads(agy_edit_out.stdout)["decision"], "deny")

        agy_write_ledger = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "conversationId": "conv-1",
                "hookEventName": "PreToolUse",
                "toolCall": {
                    "id": "call-3",
                    "name": "write_file",
                    "args": {"Path": "projects\\box\\.cad\\catalog.sqlite3"},
                },
            },
        )
        self.assertEqual(agy_write_ledger.returncode, 0)
        self.assertEqual(json.loads(agy_write_ledger.stdout)["decision"], "deny")

        agy_allow_toml = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "conversationId": "conv-1",
                "hookEventName": "PreToolUse",
                "toolCall": {
                    "id": "call-4",
                    "name": "edit_file",
                    "args": {"Path": "projects/box/design.toml"},
                },
            },
        )
        self.assertEqual(agy_allow_toml.returncode, 0)
        self.assertEqual(json.loads(agy_allow_toml.stdout), {"decision": "allow"})

        # Malformed and empty stdin fail open with exit 0
        for bad in ("", "{not-json"):
            res = _run_hook("hooks/pre_tool_use.py", bad)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(json.loads(res.stdout), {})

        # Windows backslashes and multi-path `paths` list targeting out/ or ledger -> blocked
        win_block = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "toolName": "edit_file",
                "arguments": {"paths": ["projects\\box\\out\\rev-1\\print.3mf"]},
            },
        )
        self.assertEqual(win_block.returncode, 0)
        self.assertEqual(json.loads(win_block.stdout)["decision"], "block")

        win_ledger = _run_hook(
            "hooks/pre_tool_use.py",
            {
                "toolName": "write_file",
                "arguments": {"filePath": ".cad\\catalog.sqlite3"},
            },
        )
        self.assertEqual(win_ledger.returncode, 0)
        self.assertEqual(json.loads(win_ledger.stdout)["decision"], "block")

    def test_post_tool_use_reminders_and_antigravity_noop(self):
        # Antigravity PostToolUse must return {} (never hookSpecificOutput)
        agy = _run_hook(
            "hooks/post_tool_use.py",
            {
                "conversationId": "conv-1",
                "hookEventName": "PostToolUse",
                "toolCall": {
                    "name": "replace_file_content",
                    "args": {"TargetFile": "projects/box/design.toml"},
                },
            },
        )
        self.assertEqual(agy.returncode, 0)
        self.assertEqual(json.loads(agy.stdout), {})

        # Claude Code editing master design.toml -> build/validate reminder
        toml_res = _run_hook(
            "hooks/post_tool_use.py",
            {
                "session_id": "sess-1",
                "tool_name": "Edit",
                "tool_input": {"file_path": "projects/box/src/assembly.toml"},
            },
        )
        self.assertEqual(toml_res.returncode, 0)
        toml_out = json.loads(toml_res.stdout)
        self.assertEqual(toml_out["hookSpecificOutput"]["hookEventName"], "PostToolUse")
        self.assertIn("./cad build", toml_out["hookSpecificOutput"]["additionalContext"])

        # Codex apply_patch editing workshop/ -> test/privacy reminder
        repo_res = _run_hook(
            "hooks/post_tool_use.py",
            {
                "session_id": "codex-1",
                "tool_name": "apply_patch",
                "tool_input": {
                    "patch": "*** Begin Patch\n*** Update File: workshop/core.py\n*** End Patch\n"
                },
            },
        )
        self.assertEqual(repo_res.returncode, 0)
        repo_out = json.loads(repo_res.stdout)
        self.assertIn("setup/test.py", repo_out["hookSpecificOutput"]["additionalContext"])
        self.assertIn("setup/privacy.py", repo_out["hookSpecificOutput"]["additionalContext"])

        # TOML inside out/ should not trigger master TOML reminder
        out_toml = _run_hook(
            "hooks/post_tool_use.py",
            {
                "session_id": "sess-1",
                "tool_name": "Write",
                "tool_input": {"file_path": "projects/box/out/rev/design.toml"},
            },
        )
        self.assertEqual(out_toml.returncode, 0)
        self.assertEqual(json.loads(out_toml.stdout), {})

        # Non-Antigravity edit_file using uppercase "Path" -> master TOML reminder
        path_key_toml = _run_hook(
            "hooks/post_tool_use.py",
            {
                "session_id": "sess-1",
                "tool_name": "edit_file",
                "tool_input": {"Path": "projects/box/design.toml"},
            },
        )
        self.assertEqual(path_key_toml.returncode, 0)
        path_key_out = json.loads(path_key_toml.stdout)
        self.assertIn("./cad build", path_key_out["hookSpecificOutput"]["additionalContext"])

    def test_hooks_are_stdlib_only_and_do_not_import_subprocess(self):
        for script in (
            "hooks/session_start.py",
            "hooks/pre_tool_use.py",
            "hooks/post_tool_use.py",
        ):
            src = (ROOT / script).read_text(encoding="utf-8")
            self.assertNotIn("import subprocess", src, script)
            self.assertNotIn("from subprocess", src, script)
            self.assertNotIn("import workshop", src, script)
