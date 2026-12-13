"""Experimental gemini-api adapter. Only the public fixture can cross this boundary."""

import base64
import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

from .. import intent
from ..benchmark import drawings
from ..review.records import regular, sha
from . import protocol

VERSION = "0.7.0"
MODEL = "gemini-3.5-flash-lite"
SERVER = "https://generativelanguage.googleapis.com"
MAX_INPUT = 16_384
MAX_OUTPUT = 2_048
MAX_COST_MICRO_USD = 11_000

# Executable lengths and SHA-256s inside the checked v0.7.0 release archives.
PINS = {
    ("Darwin", "arm64"): (
        18285826,
        "ae08bd7071961fc55577e77ae97c4003f6309fe123d2d6758aa842ed75293776",
    ),
    ("Darwin", "x86_64"): (
        19766448,
        "af9126520601959d92acdf9d45201f2eaa5e1f6081820ba592ef2f4f2b1b89fb",
    ),
    ("Linux", "arm64"): (
        18284706,
        "460443418e036a69b4e7ebff881df0a35289d8a5f0434dae71d6cbe1eb009937",
    ),
    ("Linux", "x86_64"): (
        19832994,
        "3e5c5d909387f7de3acee190f0f3cb3d8bfaf1423815a66b1bcd13920b80352d",
    ),
    ("Windows", "arm64"): (
        18170368,
        "52015700456ec85b4feb2d30b457e19545a1a3b6ee7f0f88589cc097e195178c",
    ),
    ("Windows", "x86_64"): (
        20018176,
        "7c66b4cebc3243dcda19202e2a9d0cb90e1ca1b766d6a892aab4137d77616a83",
    ),
}
NAME = "gemini-api.exe" if os.name == "nt" else "gemini-api"


def _binary():
    """Return only verified bytes, never execute a path that could change after checking."""
    candidate = os.environ.get("CAD_GEMINI_API")
    if candidate is None:
        candidate = shutil.which(NAME)
    if not candidate:
        return False, None
    path = Path(candidate)
    if (
        not path.is_absolute()
        or path.name != NAME
        or str(path).startswith(("//", "\\\\"))
    ):
        return False, None
    try:
        regular(path)
    except (OSError, ValueError):
        return False, None
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
    pin = PINS.get((platform.system(), arch))
    if pin:
        size, digest = pin
        try:
            if path.stat().st_size == size:
                with path.open("rb") as src:
                    data = src.read(size + 1)
                if len(data) == size and sha(data) == digest:
                    return True, data
        except OSError:
            pass
    return True, None


def info():
    detected, data = _binary()
    return {"detected": detected, "pinned": data is not None, "model": MODEL}


def expected_cost_micro_usd(input_tokens, output_tokens):
    """Standard list price, rounded up once. Output includes thinking."""
    if any(type(n) is not int or n < 0 for n in (input_tokens, output_tokens)):
        return None
    return (3 * input_tokens + 25 * output_tokens + 9) // 10


def _body(fixture):
    prompt, png = protocol.request(fixture), fixture["image_png"]
    if len(prompt.encode()) > 8192 or len(png) > 128 * 1024:
        raise ValueError("Synthetic fixture exceeds the reviewed request size.")
    fields = {
        "field": {"type": "string", "enum": list(fixture["targets"])},
        "observed_mm": {"type": ["number", "null"]},
        "finding": {"type": "string", "enum": ["match", "conflict", "unknown"]},
        "evidence": {"type": "string"},
    }
    row = {"type": "object", "properties": fields, "required": list(fields)}
    schema = {
        "type": "object",
        "required": ["observations"],
        "properties": {"observations": {"type": "array", "items": row}},
    }
    return {
        "model": MODEL,
        "service_tier": "standard",
        "stream": False,
        "store": False,
        "cache_control": {"mode": "off"},
        "input": [
            {"type": "text", "text": prompt},
            {
                "type": "image",
                "mime_type": "image/png",
                "resolution": "high",
                "data": base64.b64encode(png).decode("ascii"),
            },
        ],
        "generation_config": {
            "max_output_tokens": MAX_OUTPUT,
            "thinking_level": "minimal",
            "thinking_summaries": "none",
        },
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": schema,
        },
    }


def _run(binary, body, dry_run, api_key=None):
    with tempfile.TemporaryDirectory(prefix="cw-gemini-") as folder:
        env = dict.fromkeys(
            (
                "HOME",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
                "XDG_CONFIG_HOME",
                "TEMP",
                "TMP",
                "TMPDIR",
            ),
            folder,
        )
        if os.name == "nt":
            env["SystemRoot"] = os.environ["SystemRoot"]
        if not dry_run:
            key = (
                api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
            )
            if (
                not key
                or not key.isascii()
                or not key.isprintable()
                or key.strip() != key
            ):
                raise ValueError
            env["GEMINI_API_KEY"] = key
        staged = Path(folder) / NAME
        staged.write_bytes(binary)
        staged.chmod(0o700)
        argv = [
            str(staged),
            "generate",
            "--body",
            "@-",
            "--output-format",
            "json",
            "--no-interactive",
            "--no-retries",
            "--no-keyring",
            "--auto-continue=false",
            "--server-url",
            SERVER,
            "--api-version",
            "v1beta",
            "--timeout",
            "30s",
        ]
        if dry_run:
            argv.append("--dry-run")
        with tempfile.TemporaryFile(dir=folder) as output:
            result = subprocess.run(
                argv,
                input=json.dumps(body, allow_nan=False).encode(),
                env=env,
                cwd=folder,
                stdout=output,
                stderr=subprocess.DEVNULL,
                timeout=40,
                check=False,
            )
            if result.returncode:
                raise ValueError
            output.seek(0)
            return intent.decode(output.read(intent.LIMIT + 1))


def _preview(fixture, body, data):
    request = data["request"]
    # v0.7.0 masks inline image data in the preview with the decoded byte count.
    body["input"][1]["data"] = f"<bytes:{len(fixture['image_png'])}>"
    if (
        data.get("dry_run") is not True
        or request["method"] != "POST"
        or request["url"] != SERVER + "/v1beta/interactions"
        or intent.digest(request["body"]) != intent.digest(body)
    ):
        raise ValueError
    return {
        "dry_run": True,
        "model": MODEL,
        "request_sha256": protocol.digest(fixture),
        "max_output_tokens": MAX_OUTPUT,
        "store": False,
        "cache": "off",
        "tools": False,
    }


def _usage(usage):
    inputs = usage["total_input_tokens"]
    visible = usage["total_output_tokens"]
    thought = usage.get("total_thought_tokens", 0)
    total = usage["total_tokens"]
    if (
        any(type(n) is not int for n in (inputs, visible, thought, total))
        or not 0 < inputs <= MAX_INPUT
        or visible <= 0
        or thought < 0
        or visible + thought > MAX_OUTPUT
        or total != inputs + visible + thought
        or usage.get("total_tool_use_tokens")
        or usage.get("total_cached_tokens")
    ):
        raise ValueError
    return inputs, visible + thought


def _answer(fixture, data):
    if (
        data["model"] != MODEL
        or data["status"] != "completed"
        or data.get("errors")
        or data.get("error")
        or data.get("tools")
        or data.get("continuation_token")
    ):
        raise ValueError
    steps = data["steps"]
    if (
        not isinstance(steps, list)
        or steps[-1]["type"] != "model_output"
        or any(step["type"] not in ("user_input", "thought") for step in steps[:-1])
    ):
        raise ValueError
    content = steps[-1]["content"]
    if (
        not isinstance(content, list)
        or len(content) != 1
        or content[0]["type"] != "text"
    ):
        raise ValueError
    response = protocol.validate(fixture, intent.decode(content[0]["text"].encode()))
    inputs, outputs = _usage(data["usage"])
    return {"response": response, "input_tokens": inputs, "output_tokens": outputs}


def invoke(case_dict, *, dry_run, variant="plate-a", api_key=None):
    """Call only after the caller's isolation, consent and budget checks."""
    fixture = drawings.case(variant)
    if type(dry_run) is not bool or case_dict != fixture:
        raise ValueError("Gemini accepts only the built-in synthetic drawing.")
    _, binary = _binary()
    if binary is None:
        raise ValueError("Verified gemini-api v0.7.0 executable required.")
    body = _body(fixture)
    try:
        data = _run(binary, body, dry_run, api_key)
        return _preview(fixture, body, data) if dry_run else _answer(fixture, data)
    except (
        AttributeError,
        IndexError,
        KeyError,
        OSError,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
    ):
        raise ValueError(
            "Gemini request failed or returned unverifiable output."
        ) from None
