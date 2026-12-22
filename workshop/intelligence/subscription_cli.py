"""Isolated single-turn subscription CLI adapters for `cad ai board`.

Supports the operator's existing CLI logins without API keys or workshop skills:
- `codex` (OpenAI ChatGPT / Codex CLI via `codex exec`)
- `claude` (Claude Code CLI via `claude --print --safe-mode`)
- `agy` (Antigravity CLI via `agy --print --no-server`)

The separate pinned `codex_trial.py` baseline remains untouched for formal
qualification trials.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ..parts.catalog import require

SUBSCRIPTION_PROVIDERS = ("codex", "claude", "agy")
DEFAULT_MODELS: dict[str, tuple[str, ...]] = {
    "codex": ("gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol"),
    "claude": ("sonnet", "opus", "haiku", "claude-sonnet-4-6", "claude-opus-5-5"),
    "agy": (
        "gemini-4-neon-medium",
        "gemini-4-carbon-high",
        "gemini-4-hydrogen-medium",
        "claude-sonnet-5-5-medium",
        "claude-opus-5-5-high",
    ),
}
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SAFE_ENV_KEYS = (
    "HOME",
    "USERPROFILE",
    "CODEX_HOME",
    "CLAUDE_CONFIG_DIR",
    "SystemRoot",
    "LOCALAPPDATA",
    "APPDATA",
    "LANG",
    "PATH",
    "XDG_RUNTIME_DIR",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
    "DBUS_SESSION_BUS_ADDRESS",
)
_STDOUT_LIMIT = 2_097_152


def validate_model(provider: str, model: str) -> None:
    require(
        provider in SUBSCRIPTION_PROVIDERS
        and isinstance(model, str)
        and bool(_MODEL_RE.match(model)),
        f"Choose a valid model ID for subscription provider {provider}.",
    )


def _find_cli(name: str) -> str:
    exe = f"{name}.exe" if os.name == "nt" else name
    path = shutil.which(exe) or shutil.which(name)
    require(path and Path(path).is_absolute(), f"{name} CLI is not installed on PATH.")
    return path


def _clean_env(tmp: str, *, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Preserve existing CLI login state while dropping API keys and overrides."""
    env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    env.update(TEMP=tmp, TMP=tmp, TMPDIR=tmp)
    if extra:
        env.update(extra)
    return env


def _codex_home() -> str:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    require(
        home.is_absolute() and not str(home).startswith(("//", "\\\\")),
        "Use a local Codex home.",
    )
    for name in ("AGENTS.md", "AGENTS.override.md"):
        try:
            (home / name).lstat()
        except FileNotFoundError:
            continue
        raise ValueError(
            f"Global Codex instructions ({name}) prevent an isolated review-board turn."
        )
    return str(home)


def _parse_codex_events(raw: str) -> str:
    answer = None
    started = False
    completed = False
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        event = json.loads(line)
        etype = event.get("type")
        if etype == "turn.started":
            require(not started, "Unexpected extra Codex turn.")
            started = True
        elif etype in ("turn.failed", "error"):
            raise ValueError("Codex did not complete the review turn.")
        elif isinstance(etype, str) and etype.startswith("item."):
            item = event.get("item") or {}
            itype = item.get("type")
            if (
                not started
                and itype == "error"
                and str(item.get("message", "")).startswith(
                    "Under-development features enabled: skip_host_skill_discovery."
                )
            ):
                continue
            require(started, "Unexpected Codex startup activity.")
            require(
                itype in ("agent_message", "reasoning"),
                "Unexpected Codex tool activity. Discard this reading.",
            )
            if itype == "agent_message" and etype == "item.completed":
                require(answer is None, "Expected one final Codex reply.")
                answer = item.get("text")
        elif etype == "turn.completed":
            require(not completed, "Unexpected extra Codex turn.")
            completed = True
    require(
        completed and isinstance(answer, str) and answer.strip(),
        "Incomplete Codex reply.",
    )
    return answer


def _run_codex(prompt: str, model: str, images: list[bytes] | None) -> str:
    client = _find_cli("codex")
    with TemporaryDirectory(prefix="cw-board-codex-") as tmp:
        cwd = Path(tmp)
        env = _clean_env(tmp, extra={"CODEX_HOME": _codex_home()})
        login = subprocess.run(
            [client, "login", "status"],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
            check=False,
        )
        require(
            login.returncode == 0
            and b"Logged in" in (login.stdout + login.stderr),
            "Sign in with `codex login` before running a Codex reviewer.",
        )
        args = [
            client,
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--json",
            "--color",
            "never",
            "--model",
            model,
            "--enable",
            "skip_host_skill_discovery",
            "-c",
            'web_search="disabled"',
            "-c",
            "project_doc_max_bytes=0",
            "-c",
            "memories.use_memories=false",
            "-c",
            "memories.generate_memories=false",
        ]
        for name in (
            "apps",
            "plugins",
            "hooks",
            "shell_tool",
            "unified_exec",
            "multi_agent",
            "shell_snapshot",
        ):
            args.extend(["--disable", name])
        for idx, png in enumerate(images or ()):
            fname = f"sheet-{idx + 1}.png"
            (cwd / fname).write_bytes(png)
            args.extend(["--image", fname])
        args.append("-")
        proc = subprocess.run(
            args,
            cwd=cwd,
            env=env,
            input=prompt.encode("utf8"),
            capture_output=True,
            timeout=300 if images else 120,
            check=False,
        )
        require(
            proc.returncode == 0 and len(proc.stdout) <= _STDOUT_LIMIT,
            "Codex CLI failed. Check login and model availability.",
        )
        return _parse_codex_events(proc.stdout.decode("utf8", errors="replace"))


def _parse_claude_output(raw: str, *, stream: bool) -> str:
    if not stream:
        data = json.loads(raw)
        require(
            isinstance(data, dict)
            and not data.get("is_error")
            and data.get("subtype") in (None, "success")
            and isinstance(data.get("result"), str)
            and data["result"].strip(),
            "Claude CLI failed or returned an incomplete reply.",
        )
        return data["result"]
    result_text = None
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        event = json.loads(line)
        if event.get("type") == "result":
            require(
                not event.get("is_error")
                and event.get("subtype") in (None, "success")
                and isinstance(event.get("result"), str)
                and event["result"].strip(),
                "Claude CLI failed or returned an incomplete reply.",
            )
            result_text = event["result"]
    require(isinstance(result_text, str) and result_text.strip(), "Incomplete Claude reply.")
    return result_text


def _run_claude(prompt: str, model: str, images: list[bytes] | None) -> str:
    client = _find_cli("claude")
    with TemporaryDirectory(prefix="cw-board-claude-") as tmp:
        cwd = Path(tmp)
        env = _clean_env(tmp)
        use_stream = bool(images)
        args = [
            client,
            "--print",
            "--safe-mode",
            "--tools",
            "",
            "--disable-slash-commands",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--model",
            model,
        ]
        if use_stream:
            args.extend(
                ["--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
            )
            content: list[dict] = [{"type": "text", "text": prompt}]
            for png in images or ():
                content.append(
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/png",
                            "data": base64.b64encode(png).decode("ascii"),
                        },
                    }
                )
            stdin_bytes = (
                json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"
            ).encode("utf8")
        else:
            args.extend(["--output-format", "json"])
            stdin_bytes = prompt.encode("utf8")
        proc = subprocess.run(
            args,
            cwd=cwd,
            env=env,
            input=stdin_bytes,
            capture_output=True,
            timeout=300 if use_stream else 120,
            check=False,
        )
        require(
            proc.returncode == 0 and len(proc.stdout) <= _STDOUT_LIMIT,
            "Claude CLI failed. Check `claude` login and model availability.",
        )
        return _parse_claude_output(proc.stdout.decode("utf8", errors="replace"), stream=use_stream)


def _parse_agy_output(raw: str) -> str:
    text = raw.strip()
    require(text, "Incomplete agy reply.")
    try:
        data = json.loads(text)
    except ValueError:
        return text
    if isinstance(data, dict):
        if data.get("is_error") or data.get("error"):
            raise ValueError("agy CLI returned an error.")
        nested = data.get("result")
        if isinstance(nested, dict):
            if nested.get("error") or str(nested.get("status") or "").upper() == "ERROR":
                raise ValueError("agy CLI returned an error.")
            resp = nested.get("response") or nested.get("text")
            if isinstance(resp, str) and resp.strip():
                return resp
        for key in ("result", "response", "text", "output"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val
    return text


def _run_agy(prompt: str, model: str, images: list[bytes] | None) -> str:
    client = _find_cli("agy")
    with TemporaryDirectory(prefix="cw-board-agy-") as tmp:
        cwd = Path(tmp)
        env = _clean_env(tmp)
        effective_prompt = prompt
        args = [
            client,
            "--no-server",
            "--disable-slash-commands",
            "--sandbox",
            "--output-format",
            "json",
            "--model",
            model,
            "--print-timeout",
            "180s",
        ]
        if images:
            vis_dir = cwd / "visuals"
            vis_dir.mkdir()
            names = []
            for idx, png in enumerate(images):
                fname = f"sheet-{idx + 1}.png"
                (vis_dir / fname).write_bytes(png)
                names.append(f"visuals/{fname}")
            args.extend(["--add-dir", str(cwd)])
            effective_prompt = (
                f"{prompt}\n\n"
                f"NOTE: Attached visual PNG sheets are available in the isolated working directory: "
                f"{', '.join(names)}. Inspect them with view_file if available; otherwise review the JSON packet."
            )
        # On POSIX, keep prompt inline unless unusually large; on Windows (or huge prompts), stage in cwd.
        max_inline = 24_000 if os.name == "nt" else 110_000
        if len(effective_prompt.encode("utf8")) <= max_inline:
            args.append(f"--print={effective_prompt}")
        else:
            (cwd / "packet_prompt.txt").write_text(effective_prompt, encoding="utf8")
            args.extend(["--add-dir", str(cwd)])
            args.append(
                "--print=Read packet_prompt.txt in the working directory and return ONLY the requested review JSON object."
            )
        proc = subprocess.run(
            args,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=240 if images else 120,
            check=False,
        )
        require(
            proc.returncode == 0 and len(proc.stdout) <= _STDOUT_LIMIT,
            "agy CLI failed. Check `agy login` and model availability.",
        )
        return _parse_agy_output(proc.stdout.decode("utf8", errors="replace"))


def call(provider: str, model: str, prompt: str, *, images: list[bytes] | None = None) -> str:
    """Execute one isolated, non-retried subscription CLI turn."""
    validate_model(provider, model)
    if provider == "codex":
        return _run_codex(prompt, model, images)
    if provider == "claude":
        return _run_claude(prompt, model, images)
    if provider == "agy":
        return _run_agy(prompt, model, images)
    raise ValueError(f"Unsupported subscription provider: {provider}")
