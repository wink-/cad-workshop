"""Shared adapter helpers: error sanitization, timing, CLI discovery and execution."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from ..review.records import regular

DEFAULT_MAX_ERROR_LEN = 400
# CLI diagnostics may quote a whole path or leave even spaces unquoted.
# Keep only the diagnostic prefix on such lines, including for UNC and WSL.
_PATH_PATTERN = re.compile(
    r"(?P<home><home>)|[A-Za-z]:[\\/]|\\\\|(?<![\w/])/(?=[^/\s])"
)
SEMVER_RE = re.compile(r"\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.+-]+)?")


def sanitize_error(text: object, *, max_len: int = DEFAULT_MAX_ERROR_LEN) -> str:
    """Redact local paths, drop non-printable characters, and bound error length."""
    cleaned = ("" if text is None else str(text)).strip()
    if not cleaned:
        return ""
    try:
        home_str = str(Path.home())
        if home_str:
            cleaned = cleaned.replace(home_str, "<home>")
    except (OSError, RuntimeError):
        pass
    lines = []
    for line in cleaned.splitlines():
        match = _PATH_PATTERN.search(line)
        if match:
            line = line[: match.start()] + (match["home"] or "<path>")
        lines.append(line)
    cleaned = " ".join(lines)
    cleaned = "".join(ch for ch in cleaned if ch.isprintable())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if max_len > 0 and len(cleaned) > max_len:
        return cleaned[: max_len - 3] + "..." if max_len > 3 else cleaned[:max_len]
    return cleaned


def elapsed_ms(start: float, result: object = None) -> float:
    """Return adapter-reported elapsed_ms if valid, else wall time since start."""
    if isinstance(result, dict):
        measured = result.get("elapsed_ms")
        if (
            isinstance(measured, (int, float))
            and not isinstance(measured, bool)
            and math.isfinite(measured)
            and measured >= 0.0
        ):
            return round(float(measured), 3)
    return round(max(0.0, (time.perf_counter() - start) * 1000.0), 3)


def is_regular_file(path: Path) -> bool:
    """Return True if path is a regular, non-linked, single-link file."""
    try:
        regular(path)
        return True
    except (OSError, ValueError):
        return False


def require_positive_timeout(timeout_s: object) -> float:
    """Validate timeout_s as a positive finite float."""
    if (
        not isinstance(timeout_s, (int, float))
        or isinstance(timeout_s, bool)
        or not math.isfinite(timeout_s)
        or timeout_s <= 0
    ):
        raise ValueError("timeout_s must be a positive finite number.")
    return float(timeout_s)


def find_binary_cli(
    env_var: str,
    binary_name: str,
    extra_paths: Iterable[Path] = (),
) -> Path | None:
    """Passively locate a regular, non-symlink CLI binary via env override, PATH, or extras."""
    env_override = os.environ.get(env_var, "").strip()
    if env_override:
        candidate = Path(env_override)
        return candidate if is_regular_file(candidate) else None

    found = shutil.which(binary_name)
    if found:
        candidate = Path(found)
        if is_regular_file(candidate):
            return candidate

    for candidate in extra_paths:
        if is_regular_file(candidate):
            return candidate
    return None


def run_cli(
    cmd: Sequence[str],
    *,
    timeout_s: float,
    label: str,
    tool_name: str = "CLI",
    run_fn: Any = None,
) -> subprocess.CompletedProcess[str]:
    """Run a CLI command with bounded timeout and sanitized error reporting."""
    runner = subprocess.run if run_fn is None else run_fn
    try:
        proc = runner(
            list(cmd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=float(timeout_s),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"{tool_name} {label} timed out after {timeout_s}s."
        ) from exc
    except OSError as exc:
        raise RuntimeError(
            f"{tool_name} {label} could not start: {sanitize_error(str(exc))}"
        ) from exc
    return proc
