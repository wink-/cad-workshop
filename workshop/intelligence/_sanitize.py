"""Shared text sanitization helpers to prevent leaking paths, secrets, or emails."""

from __future__ import annotations

import re
from typing import Any

_HOME_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]+Users[\\/]+|/(?:Users|home|workspace)/)[^\s\"',;)}\]]+",
    re.IGNORECASE,
)
_TEMP_PATH_RE = re.compile(
    r"(?:/tmp/|/var/folders/|/private/var/)[^\s\"',;)}\]]+",
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9.+_%-])[a-z0-9.+_%-]+@[a-z0-9.-]+\.[a-z]{2,}",
    re.IGNORECASE,
)
_STRIP_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\ud800-\udfff]")
_SECRET_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_|github_pat_|sk-proj-|sk-ant-|sk-or-|AIza)[\w-]{10,}"
    r"|\bAKIA[A-Z0-9]{16}\b"
)


def _scrub_email(match: re.Match[str]) -> str:
    addr = match[0]
    if addr == "git@github.com" or addr.lower().endswith("@users.noreply.github.com"):
        return addr
    return "[email]"


def clean_text(value: Any, limit: int = 4000) -> str:
    """Sanitize diagnostics and engine messages so private paths/secrets never leak."""
    if not isinstance(value, str):
        value = str(value)
    text = _STRIP_CTRL_RE.sub("", value)
    if "/" in text or "\\" in text:
        text = _HOME_PATH_RE.sub("[path]", text)
    if "/" in text:
        text = _TEMP_PATH_RE.sub("[temp-path]", text)
    if "-" in text or "_" in text or "AIza" in text or "AKIA" in text:
        text = _SECRET_RE.sub("[redacted]", text)
    if "@" in text:
        text = _EMAIL_RE.sub(_scrub_email, text)
    return text[:limit]
