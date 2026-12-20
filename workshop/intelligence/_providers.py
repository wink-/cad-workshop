"""Shared HTTPS provider transport, Ollama verification, data-URL, and unit/dimension helpers."""

from __future__ import annotations

import base64
import http.client
import json
import re
from contextlib import closing
from typing import Any, Callable, Sequence

from ..parts.catalog import require
from . import ollama
from ._sanitize import clean_text

ANTHROPIC_VERSION = "2026-10-21"
GEMINI_API_REVISION = "2026-05-20"

DATA_URL_RE = re.compile(
    r"^data:([a-zA-Z0-9.+/-]+)(?:;[a-zA-Z0-9_.=+-]+)*;base64,([A-Za-z0-9+/=\s]+)$"
)
IMAGE_DATA_URL_RE = re.compile(
    r"^data:(image/(?:png|jpeg|jpg|webp));base64,([A-Za-z0-9+/=]+)$"
)

FASTENER_RE = re.compile(
    r"\b(M(?:2\.5|2|3|4|5|6|8|10|12)|1/4-20|5/16-18|3/8-16|#[68]-32|#10-24)\b",
    re.IGNORECASE,
)

UNIT_FACTORS: dict[str, float] = {
    "mm": 1.0,
    "millimeter": 1.0,
    "millimeters": 1.0,
    "millimetre": 1.0,
    "millimetres": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": 25.4,
    "in.": 25.4,
    "inch": 25.4,
    "inches": 25.4,
    '"': 25.4,
    "″": 25.4,
    "ft": 304.8,
    "foot": 304.8,
    "feet": 304.8,
    "'": 304.8,
    "′": 304.8,
}

_WXDXH_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(mm|in|\"|inches)?\s*[x×]\s*(\d+(?:\.\d+)?)\s*(mm|in|\"|inches)?"
    r"(?:\s*[x×]\s*(\d+(?:\.\d+)?)\s*(mm|in|\"|inches)?)?",
    re.IGNORECASE,
)
_WXDXH_PLAN_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(ft|foot|feet|m|mm|in)?\s*[x×by]+\s*(\d+(?:\.\d+)?)\s*(ft|foot|feet|m|mm|in)?",
    re.IGNORECASE,
)

_AUTH_SECRET_RE = re.compile(r"\b(?:sk-[A-Za-z0-9._-]{8,}|Bearer\s+[A-Za-z0-9._-]{8,})")


def sniff_image_mime(raw_bytes: bytes, fallback: str = "image/png") -> str:
    """Detect PNG, JPEG, or WebP MIME type from magic bytes."""
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw_bytes.startswith(b"RIFF") and len(raw_bytes) >= 12 and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    return fallback


def decode_data_url(
    data_url: str,
    *,
    max_url_bytes: int = 12 * 1024 * 1024,
    max_bytes: int = 8 * 1024 * 1024,
    expected_mime: str | None = None,
    allowed_mimes: Sequence[str] | None = ("image/png", "image/jpeg", "image/webp"),
    strip_ws: bool = False,
    sniff: bool = True,
) -> tuple[str, bytes]:
    """Decode and validate a base64 data URL into (mime, raw_bytes)."""
    require(
        isinstance(data_url, str) and bool(data_url.strip()) and len(data_url) <= max_url_bytes,
        "Data URL is missing or exceeds size limit.",
    )
    pattern = DATA_URL_RE if strip_ws else IMAGE_DATA_URL_RE
    m = pattern.fullmatch(data_url.strip())
    require(
        m is not None,
        "Expected a base64 data URL." if strip_ws else "Expected a base64 PNG, JPEG, or WebP data URL.",
    )
    mime = m.group(1).lower()
    if mime == "image/jpg":
        mime = "image/jpeg"
    if expected_mime is not None:
        require(
            mime == expected_mime or mime == "application/octet-stream",
            f"Data URL MIME {mime!r} does not match {expected_mime!r}.",
        )
        mime = expected_mime
    elif allowed_mimes is not None:
        require(mime in allowed_mimes, f"Unsupported data URL MIME {mime!r}.")
    payload = re.sub(r"\s+", "", m.group(2)) if strip_ws else m.group(2)
    try:
        raw = base64.b64decode(payload, validate=True)
    except ValueError as exc:
        raise ValueError("Invalid base64 payload.") from exc
    require(0 < len(raw) <= max_bytes, f"Decoded payload exceeds {max_bytes // (1024 * 1024)} MiB limit.")
    if sniff and mime.startswith("image/"):
        mime = sniff_image_mime(raw, mime)
    return mime, raw


def parse_wxdxh(
    texts: Sequence[str],
    default_units: str = "mm",
    *,
    allow_by: bool = False,
) -> tuple[float, float, float | None, str] | None:
    """Parse first W x D [x H] dimension pattern from candidate strings, returning mm values."""
    pattern = _WXDXH_PLAN_RE if allow_by else _WXDXH_RE
    fallback_unit = default_units.lower()
    for text in texts:
        m = pattern.search(text)
        if not m:
            continue
        u2 = (m.group(4) or m.group(2) or fallback_unit).lower()
        u1 = (m.group(2) or u2).lower()
        v1 = float(m.group(1)) * UNIT_FACTORS.get(u1, UNIT_FACTORS.get(fallback_unit, 1.0))
        v2 = float(m.group(3)) * UNIT_FACTORS.get(u2, UNIT_FACTORS.get(fallback_unit, 1.0))
        v3: float | None = None
        if not allow_by and m.group(5):
            u3 = (m.group(6) or u2).lower()
            v3 = float(m.group(5)) * UNIT_FACTORS.get(u3, UNIT_FACTORS.get(fallback_unit, 1.0))
        return v1, v2, v3, m.group(0).strip()
    return None


def provider_headers(
    provider: str,
    api_key: str,
    *,
    content_type: str = "application/json",
    gemini_revision: str | None = None,
    anthropic_version: str = ANTHROPIC_VERSION,
) -> dict[str, str]:
    """Build HTTPS request headers for supported cloud AI providers."""
    headers = {"Content-Type": content_type, "Accept": "application/json"}
    if provider == "gemini":
        headers["x-goog-api-key"] = api_key
        if gemini_revision:
            headers["Api-Revision"] = gemini_revision
    else:
        headers["Authorization"] = "Bearer " + api_key
    if provider == "anthropic":
        headers["anthropic-version"] = anthropic_version
    return headers


def extract_api_error(raw: bytes) -> str:
    """Extract a sanitized, bounded error message from a JSON API error body."""
    if not raw:
        return ""
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return ""
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    if not isinstance(data, dict):
        return ""
    err = data.get("error")
    if isinstance(err, dict):
        msg = err.get("message")
    elif isinstance(err, str):
        msg = err
    else:
        msg = data.get("message")
    if not isinstance(msg, str) or not msg.strip():
        return ""
    collapsed = " ".join(msg.split())
    scrubbed = _AUTH_SECRET_RE.sub("[redacted]", collapsed)
    return clean_text(scrubbed, limit=220).strip()


def extract_designer_json(raw_text: str) -> dict[str, Any] | None:
    """Extract the first JSON object from a raw or markdown-fenced model response."""
    stripped = raw_text.strip()
    if not stripped:
        return None
    candidates = [stripped]
    fence_match = re.search(
        r"```(?:json)?\s*\n?(.*?)\n?```", stripped, re.DOTALL | re.IGNORECASE
    )
    if fence_match:
        candidates.insert(0, fence_match.group(1).strip())
    for cand in candidates:
        if cand.startswith("{"):
            try:
                obj = json.loads(cand)
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                pass
    brace_idx = stripped.find("{")
    if brace_idx >= 0:
        try:
            obj, _ = json.JSONDecoder().raw_decode(stripped, idx=brace_idx)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
    return None


def post_https_json(
    host: str,
    path: str,
    body: dict[str, Any] | bytes,
    headers: dict[str, str],
    *,
    timeout: float = 60.0,
    read_limit: int = 2 * 1024 * 1024,
    error_prefix: str = "Provider request",
    size_error: str | None = None,
    connect_error: str | None = None,
    check_status: bool = True,
    read_only_ok: bool = False,
    extract_error: Callable[[bytes], str] | None = None,
) -> tuple[int, bytes]:
    """POST bytes or JSON over HTTPS with bounded read and sanitized errors.

    Uses ``http.client.HTTPSConnection`` directly so unit tests patching that
    symbol intercept every call.
    """
    payload = (
        body
        if isinstance(body, (bytes, bytearray))
        else json.dumps(body, allow_nan=False).encode("utf-8")
    )
    try:
        with closing(http.client.HTTPSConnection(host, timeout=timeout)) as conn:
            conn.request("POST", path, body=bytes(payload), headers=headers)
            with conn.getresponse() as reply:
                status = reply.status
                if read_only_ok and status != 200:
                    raise ValueError(f"{error_prefix} failed (HTTP {status}).")
                raw = reply.read(read_limit + 1)
                require(
                    len(raw) <= read_limit,
                    size_error or f"{error_prefix} response exceeded size limit.",
                )
    except ValueError:
        raise
    except (OSError, http.client.HTTPException):
        raise ValueError(
            connect_error or f"Connection to {error_prefix} service failed."
        ) from None

    if check_status and status != 200:
        detail = (extract_error or extract_api_error)(raw)
        raise ValueError(
            f"{error_prefix} failed (HTTP {status}): {detail}"
            if detail
            else f"{error_prefix} failed (HTTP {status})."
        )
    return status, raw


def _single(items: Any) -> Any:
    require(isinstance(items, list) and len(items) == 1, "Expected a single reply.")
    return items[0]


def _model_matches(expected: str, actual: Any) -> bool:
    if not isinstance(actual, str) or not actual:
        return False
    clean = actual.removeprefix("models/")
    if clean == expected:
        return True
    return bool(
        re.fullmatch(re.escape(expected) + r"-(?:\d{4}-\d{2}-\d{2}|\d{8})", clean)
    )


def extract_provider_text(
    provider: str,
    data: dict[str, Any],
    *,
    strict: bool = False,
    model: str | None = None,
) -> str:
    """Extract assistant text from Gemini, OpenAI, Anthropic, or OpenRouter JSON."""
    if strict:
        require(
            isinstance(data, dict)
            and data.get("error") is None
            and not data.get("errors"),
            "Provider error.",
        )
        if model is not None:
            require(_model_matches(model, data.get("model")), "Unexpected model.")
        if provider == "openrouter":
            if "provider" in data and model is not None:
                vendor = model.split("/")[0].casefold()
                route = data["provider"]
                require(
                    isinstance(route, str) and route.casefold().startswith(vendor),
                    "Unexpected route.",
                )
            choice = _single(data["choices"])
            msg = choice["message"]
            require(
                choice.get("finish_reason") == "stop"
                and msg.get("role") == "assistant"
                and not msg.get("tool_calls")
                and not msg.get("function_call")
                and not msg.get("refusal"),
                "Expected a completed chat reply.",
            )
            return msg["content"]
        if provider == "anthropic":
            require(
                data.get("stop_reason") == "end_turn"
                and data.get("role") == "assistant",
                "Expected a completed message.",
            )
            block = _single(data["content"])
            require(block.get("type") == "text", "Expected text.")
            return block["text"]
        require(
            data.get("status") == "completed"
            and not data.get("tools")
            and not data.get("continuation_token"),
            "Incomplete response.",
        )
        if provider == "openai":
            items = data["output"]
            require(
                isinstance(items, list)
                and len(items) >= 1
                and all(x.get("type") == "reasoning" for x in items[:-1])
                and items[-1].get("type") == "message"
                and items[-1].get("role") == "assistant"
                and items[-1].get("status") == "completed",
                "Unexpected OpenAI output.",
            )
            block = _single(items[-1]["content"])
            require(block.get("type") == "output_text", "Expected OpenAI text.")
            return block["text"]
        steps = data["steps"]
        require(
            isinstance(steps, list)
            and len(steps) >= 1
            and all(x.get("type") in ("user_input", "thought") for x in steps[:-1])
            and steps[-1].get("type") == "model_output",
            "Unexpected Gemini step.",
        )
        block = _single(steps[-1]["content"])
        require(block.get("type") == "text", "Expected text.")
        return block["text"]

    # Lenient extraction (vision / intake)
    if provider == "gemini":
        steps = data.get("steps") or []
        model_steps = [
            s for s in steps if isinstance(s, dict) and s.get("type") == "model_output"
        ]
        if model_steps:
            content = model_steps[-1].get("content") or []
            return next(
                (
                    c.get("text", "")
                    for c in content
                    if isinstance(c, dict) and c.get("type") == "text"
                ),
                "",
            )
        return ""
    if provider == "openai":
        output = data.get("output")
        if isinstance(output, list) and output:
            msg_item = next(
                (
                    o
                    for o in reversed(output)
                    if isinstance(o, dict) and o.get("type") == "message"
                ),
                None,
            )
            if msg_item and isinstance(msg_item.get("content"), list):
                return next(
                    (
                        c.get("text", "")
                        for c in msg_item["content"]
                        if isinstance(c, dict) and c.get("type") in ("output_text", "text")
                    ),
                    "",
                )
        elif isinstance(data.get("choices"), list) and data["choices"]:
            return str(data["choices"][0].get("message", {}).get("content") or "")
        return ""
    content = data.get("content")
    if isinstance(content, list):
        return next(
            (
                c.get("text", "")
                for c in content
                if isinstance(c, dict) and c.get("type") == "text"
            ),
            "",
        )
    return ""


def verify_local_ollama(
    model: str,
    *,
    required_caps: Sequence[str] = ("completion",),
    any_cap: bool = False,
    ollama_mod: Any = None,
) -> str:
    """Verify an Ollama model is local-only, matches its manifest digest, and returns digest."""
    client = ollama if ollama_mod is None else ollama_mod
    digest = client.manifest(model)
    tags_data = client._call("/api/tags")
    models = tags_data["models"]
    matches = [
        item for item in models if isinstance(item, dict) and item.get("name") == model
    ]
    tag = _single(matches)
    require(tag.get("digest") == digest, "Unexpected model digest.")
    info = client._call("/api/show", {"model": model})
    require(
        all(
            not item.get(k)
            for k in ("remote_model", "remote_host", "cloud")
            for item in (info, tag)
        ),
        "Cloud Ollama models are refused.",
    )
    caps = info.get("capabilities")
    require(isinstance(caps, list), "Expected local model capabilities.")
    cap_ok = (
        any(c in caps for c in required_caps)
        if any_cap
        else all(c in caps for c in required_caps)
    )
    require(cap_ok and client.manifest(model) == digest, "Expected local completion weights.")
    return digest


def verify_ollama_post_call(model: str, digest: str, *, ollama_mod: Any = None) -> None:
    """Recheck the Ollama model manifest digest after /api/chat returns."""
    client = ollama if ollama_mod is None else ollama_mod
    require(client.manifest(model) == digest, "Local response not verified.")
