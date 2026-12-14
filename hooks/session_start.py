"""Cross-agent SessionStart hook for CAD Workshop (stdlib-only, fast, path-free)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def _read_payload() -> dict:
    try:
        raw = sys.stdin.read()
    except (OSError, UnicodeDecodeError):
        return {}
    if not raw or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _is_antigravity(payload: dict) -> bool:
    if "toolCall" in payload:
        return True
    return (
        "conversationId" in payload
        and "tool_name" not in payload
        and "session_id" not in payload
    )


def _resolve_root(payload: dict) -> Path:
    for key in ("PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT"):
        raw = (os.environ.get(key) or "").strip()
        if raw and not raw.startswith("${"):
            return Path(raw)
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        candidate = Path(cwd.strip())
        if (candidate / "pyproject.toml").is_file() or (candidate / ".cad").is_dir():
            return candidate
    return Path(__file__).resolve().parents[1]


def _venv_ready(root: Path) -> bool:
    return (
        (root / ".cad" / "venv" / "bin" / "python").is_file()
        or (root / ".cad" / "venv" / "Scripts" / "python.exe").is_file()
    )


def main() -> int:
    payload = _read_payload()
    root = _resolve_root(payload)
    runtime_status = (
        "ready (.cad/venv detected)"
        if _venv_ready(root)
        else "not initialized (run bash setup/install.sh or .\\setup\\install.ps1)"
    )
    context = (
        f"CAD Workshop plugin active; runtime {runtime_status}. "
        "Run CLI commands from the CAD Workshop checkout (`./cad` on Linux/macOS, "
        "`.\\cad.cmd` on Windows): `./cad status --json` (capabilities), "
        "`./cad start` (Web Studio), and `./cad mcp --studio` (read-only MCP). "
        "Edit `design.toml` or `src/*.toml`, never `out/` or `.cad/catalog.sqlite3`, "
        "and verify edits with `./cad build <name> --json && ./cad validate <name> --json`."
    )
    if _is_antigravity(payload):
        output = {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": context,
                    }
                }
            ]
        }
    else:
        output = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": context,
            }
        }
    sys.stdout.write(json.dumps(output) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
