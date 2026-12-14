"""Cross-agent PostToolUse hook surfacing build/validation and repo-check reminders."""

from __future__ import annotations

import json
import re
import sys

WRITE_TOOLS = {
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
    "edit",
    "write",
    "notebookedit",
    "apply_patch",
    "edit_file",
    "write_file",
}

_PATH_KEYS = (
    "TargetFile",
    "Path",
    "file_path",
    "path",
    "filePath",
    "notebook_path",
    "target_file",
    "filename",
)

_PATCH_HEADER_RE = re.compile(
    r"^\*{3}\s+(?:Update|Add|Delete)\s+File:\s*(.+?)\s*$",
    re.MULTILINE,
)
_DIFF_HEADER_RE = re.compile(
    r"^(?:---|\+\+\+)\s+(?:[ab]/)?([^\t\n]+)",
    re.MULTILINE,
)

TOML_CONTEXT = (
    "Master TOML updated: rebuild and validate with "
    "`./cad build <name> --json && ./cad validate <name> --json`."
)
REPO_CONTEXT = (
    "Repository code updated: verify with "
    "`.cad/venv/bin/python -Es setup/test.py` and "
    "`.cad/venv/bin/python -I setup/privacy.py`."
)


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


def _tool_name(payload: dict) -> str:
    for key in ("tool_name", "toolName"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        value = tool_call.get("name")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _tool_args(payload: dict):
    for key in ("tool_input", "arguments", "toolInput"):
        if key in payload and payload[key] is not None:
            return payload[key]
    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict) and tool_call.get("args") is not None:
        return tool_call.get("args")
    return {}


def _paths_from_patch(text: str) -> list[str]:
    paths: list[str] = []
    for match in _PATCH_HEADER_RE.finditer(text):
        paths.append(match.group(1).strip())
    for match in _DIFF_HEADER_RE.finditer(text):
        candidate = match.group(1).strip()
        if candidate != "/dev/null":
            paths.append(candidate)
    return paths


def extract_paths(args) -> list[str]:
    paths: list[str] = []
    if isinstance(args, str):
        stripped = args.strip()
        if stripped.startswith("{"):
            try:
                parsed = json.loads(stripped)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                return extract_paths(parsed)
        return _paths_from_patch(args)
    if not isinstance(args, dict):
        return paths
    for key in _PATH_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            paths.append(val.strip())
    multi = args.get("paths")
    if isinstance(multi, list):
        for item in multi:
            if isinstance(item, str) and item.strip():
                paths.append(item.strip())
            elif isinstance(item, dict):
                paths.extend(extract_paths(item))
    for patch_key in ("patch", "input"):
        raw = args.get(patch_key)
        if isinstance(raw, str) and raw.strip():
            paths.extend(_paths_from_patch(raw))
    return paths


def _normalize_path(raw: str) -> str:
    norm = raw.strip().strip("\"'").replace("\\", "/")
    while "//" in norm:
        norm = norm.replace("//", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _is_in_out(norm: str) -> bool:
    return norm == "out" or norm.startswith("out/") or "/out/" in norm


def _is_master_toml(norm: str) -> bool:
    if not norm or _is_in_out(norm):
        return False
    if norm == "design.toml" or norm.endswith("/design.toml"):
        return True
    if norm.endswith(".toml") and (norm.startswith("src/") or "/src/" in norm):
        return True
    return False


def _is_repo_code(norm: str) -> bool:
    if not norm:
        return False
    if norm == "plugin.json" or norm.endswith("/plugin.json"):
        return True
    prefixes = ("workshop/", "setup/", "tests/", ".agents/", "hooks/")
    for prefix in prefixes:
        if norm.startswith(prefix) or f"/{prefix}" in norm:
            return True
    return False


def main() -> int:
    payload = _read_payload()
    if _is_antigravity(payload):
        sys.stdout.write("{}\n")
        return 0

    name = _tool_name(payload)
    if name and name.lower() not in WRITE_TOOLS:
        sys.stdout.write("{}\n")
        return 0

    paths = [_normalize_path(p) for p in extract_paths(_tool_args(payload))]
    context = None
    if any(_is_master_toml(p) for p in paths):
        context = TOML_CONTEXT
    elif any(_is_repo_code(p) for p in paths):
        context = REPO_CONTEXT

    if context:
        output = {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": context,
            }
        }
    else:
        output = {}
    sys.stdout.write(json.dumps(output) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
