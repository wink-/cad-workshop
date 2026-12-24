# CAD Workshop Cross-Agent Plugin Guide

CAD Workshop ships portable plugin manifests, a read-only stdio MCP launcher, lifecycle guard hooks, domain rules, and a read-only design reviewer subagent for **Antigravity**, **OpenAI Codex**, **Claude Code**, and standalone MCP clients.

## Prerequisite: Initialize the Runtime

Before enabling the plugin in any client, initialize the locked Python CAD environment from the repository root:

- **Linux / macOS**: `bash setup/install.sh`
- **Windows PowerShell**: `.\setup\install.ps1`

Verify the station cleanly offline:

```sh
./cad status --json
./cad doctor
./cad setup --json
```

For fresh-machine onboarding, run `./cad setup --apply` to initialize a separate personal workspace and preview station-appropriate optional tools with a 30-second auto-continue countdown to cancel (`n` or `Ctrl+C`; pass `--skip-apps` to skip desktop installs or `--yes` to skip waiting).

If `.cad/venv` is missing, `setup/plugin_mcp.py` exits with code `1` and instructs the operator to run the setup installer without leaking host paths.

## Packaged Components

| Artifact | Purpose |
| --- | --- |
| `plugin.json` | Cross-agent root manifest (`agent-plugins.org` 1.0 + `com.openai` & `com.google.antigravity` extensions) |
| `.antigravity-plugin/plugin.json` | Strict Antigravity v1 plugin manifest |
| `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` | Claude Code plugin & local marketplace metadata |
| `.agents/plugins/marketplace.json` | OpenAI Codex repository marketplace entry |
| `mcp.json`, `mcp_config.json`, `.mcp.json` | Portable stdio MCP configs invoking `setup/plugin_mcp.py` |
| `hooks.json`, `hooks/hooks.json`, `hooks/*.py` | Cross-agent `SessionStart`, `PreToolUse`, and `PostToolUse` lifecycle hooks |
| `agents/cad-reviewer.md` | Read-only design reviewer subagent (`disallowedTools` blocks edits and shell execution) |
| `rules/AGENTS.md`, `.agents/rules/*.md` | Core workflow, mechanical, BIM/architecture, ECAD, and privacy rules |
| `.agents/skills/` | Domain skills routed from `workshop-start` |
| `assets/logo.svg` | 128×128 emerald/slate isometric CAD icon |

## Installing & Verifying by Client

### 1. Antigravity

Register the initialized checkout directly in `~/.gemini/config/plugins.json` (replace `/path/to/parent` with the directory containing `cad-workshop`):

```json
{
  "entries": [
    {
      "path": "/path/to/parent",
      "include_only": ["cad-workshop"]
    }
  ]
}
```

Avoid running `agy plugin install .` on an initialized checkout: it copies the entire directory into `~/.gemini/config/plugins/`, which fails on the `.cad/venv/bin/python` symlink (and would duplicate extracted desktop apps under `.cad/apps/`). You can validate the plugin manifest offline with `agy plugin validate .`.

Antigravity loads:
- `.antigravity-plugin/plugin.json` (or `plugin.json`) for plugin metadata, skills (`.agents/skills`), and `assets/logo.svg`.
- `mcp_config.json` registering the read-only `studio` MCP server via `python3 ${PLUGIN_ROOT}/setup/plugin_mcp.py`.
- `hooks.json` executing `./hooks/session_start.py`, `./hooks/pre_tool_use.py`, and `./hooks/post_tool_use.py` with the plugin root as working directory.
- `rules/AGENTS.md` and workspace `.agents/rules/*.md`.

### 2. OpenAI Codex

Codex discovers repository plugins automatically from `.agents/plugins/marketplace.json` and `plugin.json` (`extensions.com.openai`), or you can add the local marketplace explicitly:

```sh
codex plugin marketplace add .
```

Codex uses:
- `.agents/plugins/marketplace.json` and `plugin.json` (`onboardingSkill`, interface metadata, and prompts).
- `mcp.json` launching `${PLUGIN_ROOT}/setup/plugin_mcp.py`.
- `hooks/hooks.json` with `${CLAUDE_PLUGIN_ROOT}/hooks/*.py`.

### 3. Claude Code

Load directly during a session or register the marketplace from the public repository:

```sh
claude --plugin-dir .
# or register the marketplace and install:
claude plugin marketplace add https://github.com/wink-/cad-workshop.git
claude plugin install cad-workshop@cad-workshop -y
```

Avoid running `claude plugin marketplace add .` on an initialized checkout: it copies the entire directory into the plugin cache, including `.cad/venv` and extracted `.cad/` build artifacts (multi-GB), which fails with ENOSPC — the same pitfall documented for Antigravity above. Pass `-y` to `claude plugin install` whenever stdin or stdout is not a TTY; otherwise the install hangs on the command-confirmation prompt it cannot display.

Claude Code loads:
- `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json`.
- `.mcp.json` launching `${CLAUDE_PLUGIN_ROOT}/setup/plugin_mcp.py`.
- `hooks/hooks.json` with `${CLAUDE_PLUGIN_ROOT}/hooks/*.py`.
- `agents/cad-reviewer.md` as a read-only reviewer subagent.

### 4. Standalone MCP Configuration

To connect any standard MCP client directly without a plugin wrapper, generate the host-specific JSON config:

```sh
./cad mcp --studio --config
```

On Windows PowerShell use `.\cad.cmd mcp --studio --config`. In `--studio` mode, read-only project review (`list_revisions`, `describe_revision`, `review_revision`, `compare_revisions`) and interactive MCP Apps 3D preview (`get_3d_preview`) are available for any active workspace project via a validated `project` parameter, while `get_preview`, `list_jobs`, `ai_review_summary`, and write actions remain excluded unless configured explicitly for a single project (`./cad mcp NAME --config`).

For [wood code mode](wood-program.md), call `get_skill` with `{"name":"fabrication"}` and dry-run the proposed boards, panels and drawers with `check_wood_program`. Pass `program`, optional `material`, `appearance`, `board_trim_mm` and `include_parts`. Inspect the dimensions, cuts, unconnected ends and named layout issues. This read-only tool needs no provider or project access.

For one named project, `cad mcp NAME --allow-skills --allow-preview --config` also exposes `preview_wood_program`. It builds and checks an isolated copy with the project's stock settings and saved requirements. `include_mesh` requests 3D bodies. To enable explicit creation or replacement of this one wood master, add `--allow-wood-write`. The resulting `save_wood_program` tool requires the same `document` and `preview_sha256`. The flag excludes workspace mode and is independent of `--allow-actions`. Keep client configuration private.

### Optional Designer session

Use `./cad mcp --studio --allow-designer --config` or `.\cad.cmd mcp --studio --allow-designer --config` to generate a separate configuration for [Designer drafts and motion studies](zen-motion.md). This grants access to workspace drafts, evidence summaries, offline edits, motion controls and staged builds. Keep the generated configuration local. It grants no master save or provider access. Existing configurations stay unchanged.

## Lifecycle Hooks & Privacy Guarantees

- **`SessionStart`** (`hooks/session_start.py`): Emits concise entrypoint reminders (`./cad status --json`, `./cad start`, `./cad mcp --studio`) and cached `.cad/venv` readiness without spawning subprocesses or exposing machine paths.
- **`PreToolUse`** (`hooks/pre_tool_use.py`): Blocks direct file edits to generated artifacts inside `out/` or personal `.cad/catalog.sqlite3` ledgers, directing changes back to `design.toml` or `src/*.toml`.
- **`PostToolUse`** (`hooks/post_tool_use.py`): Reminds the agent to run `./cad build <name> --json && ./cad validate <name> --json` after TOML master edits, or `setup/test.py` and `setup/privacy.py` after workshop code updates.
- **Privacy & Verification**: All packaged manifests, scripts, rules, and tests avoid personal emails, secrets, symlinks, and machine paths. Validate locally with:

```sh
.cad/venv/bin/python -Es -m unittest tests/test_plugins_and_hooks.py -v
.cad/venv/bin/python -I setup/privacy.py --staged
```
