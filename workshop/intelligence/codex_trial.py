"""Single ephemeral Codex turns using the operator's existing ChatGPT login."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from ..benchmark import drawings
from ..parts.catalog import require
from . import protocol

CLIENT = "0.177.4"
MODEL = "gpt-6.3-astra"


def _events(raw):
    answer, usage = None, None
    started = False
    for line in raw.splitlines():
        event = json.loads(line)
        if event["type"] == "turn.started":
            require(not started, "Unexpected extra turn.")
            started = True
        if event["type"] in ("turn.failed", "error"):
            raise ValueError("Codex did not complete the requested turn.")
        if event["type"].startswith("item."):
            item = event["item"]
            # 0.177.4 emits this startup warning as an error item before the turn.
            if (
                not started
                and item["type"] == "error"
                and item.get("message", "").startswith(
                    "Under-development features enabled: skip_host_skill_discovery."
                )
            ):
                continue
            require(started, "Unexpected startup activity.")
            require(
                item["type"] in ("agent_message", "reasoning"),
                "Unexpected Codex tool activity. Discard this reading.",
            )
            if item["type"] == "agent_message" and event["type"] == "item.completed":
                require(answer is None, "Expected one final answer.")
                answer = item["text"]
        if event["type"] == "turn.completed":
            require(usage is None, "Unexpected extra turn.")
            usage = event.get("usage", {})
    require(
        isinstance(answer, str) and answer.strip() and isinstance(usage, dict),
        "Incomplete Codex reading.",
    )
    return {
        "raw": answer,
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
    }


def invoke(variant, confirmation):
    case = drawings.case(variant)
    require(confirmation == protocol.digest(case), "Confirm the exact drawing digest.")
    return _turn(protocol.request(case), case["image_png"])


def plan(prompt, model=MODEL, image=None):
    """A separately authorized turn. Optionally accepts one PNG drawing sheet."""
    return _turn(prompt, image, model, isolate=True)["raw"]


def _text_home():
    # The pinned CLI also looks for *global* instructions independent of
    # per-project docs and config.toml. Leave login material entirely to it.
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
        raise ValueError("Global Codex instructions prevent a text-only turn.")
    return str(home)


def _turn(prompt, image, model=MODEL, *, isolate=False):
    client = shutil.which("codex.exe" if os.name == "nt" else "codex")
    require(client and Path(client).is_absolute(), "Codex executable unavailable.")
    with TemporaryDirectory(prefix="cw-turn-") as tmp:
        cwd = Path(tmp)
        # Keep the existing login but exclude API keys, provider overrides,
        # inherited project variables and host plugin configuration.
        env = {
            key: os.environ[key]
            for key in (
                "HOME",
                "USERPROFILE",
                "CODEX_HOME",
                "SystemRoot",
                "LOCALAPPDATA",
                "APPDATA",
                "LANG",
                "PATH",
                "XDG_RUNTIME_DIR",
                "DBUS_SESSION_BUS_ADDRESS",
            )
            if key in os.environ
        }
        env.update(TEMP=tmp, TMP=tmp, TMPDIR=tmp)
        if image is None or isolate:
            env["CODEX_HOME"] = _text_home()
        version = subprocess.run(
            [client, "--version"],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=False,
        )
        require(
            not version.returncode
            and version.stdout.decode().strip() == "codex-cli " + CLIENT,
            "Requalify this Codex client version first.",
        )
        login = subprocess.run(
            [client, "login", "status"],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=False,
        )
        require(
            login.returncode == 0
            and b"Logged in using ChatGPT" in login.stdout + login.stderr,
            "The baseline requires an existing Codex ChatGPT login.",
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
        if image is not None:
            (cwd / "drawing.png").write_bytes(image)
            args.extend(["--image", "drawing.png"])
        if image is None or isolate:
            args.extend(
                [
                    "-c",
                    "project_doc_max_bytes=0",
                    "-c",
                    "memories.use_memories=false",
                    "-c",
                    "memories.generate_memories=false",
                ]
            )
        args.append("-")
        start = perf_counter()
        process = subprocess.run(
            args,
            cwd=cwd,
            env=env,
            input=prompt.encode(),
            capture_output=True,
            check=False,
            timeout=300 if image is not None else 90,
        )
        seconds = perf_counter() - start
        require(
            not process.returncode and len(process.stdout) <= 1_048_576,
            "Codex CLI failed. Check login and model availability.",
        )
        return _events(process.stdout) | {"seconds": seconds}
