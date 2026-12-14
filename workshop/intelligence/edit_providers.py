"""One confirmed planning turn. The caller must validate the untrusted edit."""

import http.client
import json
import os
import shutil
import subprocess
from contextlib import closing

from .. import intent
from ..parts.catalog import require
from . import codex_trial, keys, ollama, vault

PROMPT_LIMIT = 16_384
ANSWER_LIMIT = 8_192
MAX_OUTPUT = 1_024
MODELS = {
    "openai": "gpt-5-mini",
    "gemini": "gemini-3.5-flash-lite",
    "anthropic": "claude-haiku-4-5-20251001",
    "openrouter": "openai/gpt-5-mini",
    "ollama": "qwen3:4b",
    "codex": codex_trial.MODEL,
}


def options():
    """Passive discovery. Availability of a transport does not verify access."""
    items = []
    for provider, model in MODELS.items():
        ready = True
        if provider == "ollama":
            name = "Local Ollama"
            ready = bool(shutil.which("ollama"))
            detail = "Requires an installed model:tag and a trusted local-only server."
        elif provider == "codex":
            name = "Codex CLI"
            ready = bool(shutil.which("codex.exe" if os.name == "nt" else "codex"))
            detail = (
                f"Requires Codex CLI {codex_trial.CLIENT}, a ChatGPT login and no global "
                "AGENTS.md or AGENTS.override.md in the Codex home. "
                "The CLI uses subscription limits and adds system context, "
                "which may include the temporary folder path."
            )
        else:
            name = keys.ENDPOINTS[provider][0]
            detail = "Requires a saved key. One API request may incur charges."
            if provider == "openrouter":
                detail += " OpenRouter forwards the request to OpenAI."
        items.append(
            dict(
                id=provider,
                name=name,
                model=model,
                remote=provider != "ollama",
                ready=ready,
                detail=detail,
            )
        )
    return items


def _request(provider, model, prompt):
    message = {"role": "user", "content": prompt}
    if provider == "openai":
        return "/v1/responses", dict(
            model=model,
            input=prompt,
            store=False,
            stream=False,
            max_output_tokens=MAX_OUTPUT,
            reasoning={"effort": "minimal"},
            text={"format": {"type": "json_object"}},
        )
    if provider == "gemini":
        # Direct text-only Interactions API. The separate Gemini CLI remains
        # restricted to the built-in synthetic drawing cases.
        return "/v1beta/interactions", dict(
            model=model,
            input=prompt,
            store=False,
            stream=False,
            cache_control={"mode": "off"},
            generation_config={
                "max_output_tokens": MAX_OUTPUT,
                "thinking_level": "minimal",
            },
            response_format={"type": "text", "mime_type": "application/json"},
        )
    if provider == "anthropic":
        return "/v1/messages", dict(
            model=model,
            messages=[message],
            max_tokens=MAX_OUTPUT,
            stream=False,
        )
    require(provider == "openrouter", "Unknown API provider.")
    return "/api/v1/chat/completions", dict(
        model=model,
        messages=[message],
        stream=False,
        max_completion_tokens=MAX_OUTPUT,
        provider={
            "only": ["openai"],
            "allow_fallbacks": False,
            "data_collection": "deny",
        },
        response_format={"type": "json_object"},
    )


def _single(items):
    require(isinstance(items, list) and len(items) == 1, "Expected a single reply.")
    return items[0]


def _answer(provider, data):
    require(data.get("error") is None and not data.get("errors"), "Provider error.")
    expected = {MODELS[provider]}
    if provider in ("openai", "openrouter"):
        # The gpt-5-mini alias may resolve to the documented snapshot.
        expected.add(MODELS[provider] + "-2025-08-07")
    require(data["model"] in expected, "Unexpected model.")
    if provider == "openrouter":
        if "provider" in data:
            require(data["provider"].casefold() == "openai", "Unexpected route.")
        choice = _single(data["choices"])
        msg = choice["message"]
        require(
            choice["finish_reason"] == "stop"
            and msg["role"] == "assistant"
            and not msg.get("tool_calls")
            and not msg.get("function_call")
            and not msg.get("refusal"),
            "Expected a completed chat reply.",
        )
        return msg["content"]
    if provider == "anthropic":
        require(
            data["stop_reason"] == "end_turn" and data["role"] == "assistant",
            "Expected a completed message.",
        )
        block = _single(data["content"])
    else:
        require(
            data["status"] == "completed"
            and not data.get("tools")
            and not data.get("continuation_token"),
            "Incomplete response.",
        )
        if provider == "openai":
            items = data["output"]
            require(
                all(x["type"] == "reasoning" for x in items[:-1])
                and items[-1]["type"] == "message"
                and items[-1]["role"] == "assistant"
                and items[-1]["status"] == "completed",
                "Unexpected OpenAI output.",
            )
            block = _single(items[-1]["content"])
            require(block["type"] == "output_text", "Expected OpenAI text.")
            return block["text"]
        items = data["steps"]
        require(
            all(x["type"] in ("user_input", "thought") for x in items[:-1])
            and items[-1]["type"] == "model_output",
            "Unexpected Gemini step.",
        )
        block = _single(items[-1]["content"])
    require(block["type"] == "text", "Expected text.")
    return block["text"]


def _remote(provider, model, prompt, key):
    path, body = _request(provider, model, prompt)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if provider == "gemini":
        headers["x-goog-api-key"] = key
    else:
        headers["Authorization"] = "Bearer " + key
    if provider == "anthropic":
        headers["anthropic-version"] = "2026-10-21"
    host = keys.ENDPOINTS[provider][1]
    with closing(http.client.HTTPSConnection(host, timeout=60)) as conn:
        conn.request("POST", path, body=json.dumps(body).encode(), headers=headers)
        with conn.getresponse() as response:
            require(response.status == 200, "Provider refused the request.")
            return _answer(provider, intent.decode(response.read(intent.LIMIT + 1)))


def _local(model, prompt):
    # Require local weights and match the server's manifest before sending text.
    digest = ollama.manifest(model)
    tags = ollama._call("/api/tags")["models"]
    tag = _single([item for item in tags if item["name"] == model])
    require(tag["digest"] == digest, "Unexpected model digest.")
    info = ollama._call("/api/show", {"model": model})
    require(
        all(
            not item.get(k)
            for k in ("remote_model", "remote_host", "cloud")
            for item in (info, tag)
        )
        and isinstance(info["capabilities"], list)
        and "completion" in info["capabilities"]
        and ollama.manifest(model) == digest,
        "Expected local completion weights.",
    )
    result = ollama._call(
        "/api/chat",
        dict(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            format="json",
            stream=False,
            think=False,
            options={"temperature": 0, "num_predict": MAX_OUTPUT},
        ),
    )
    msg = result["message"]
    require(
        result["model"] == model
        and result["done"] is True
        and result["done_reason"] == "stop"
        and msg["role"] == "assistant"
        and not msg.get("tool_calls")
        and ollama.manifest(model) == digest,
        "Local response not verified.",
    )
    return msg["content"]


def generate(provider, model, prompt):
    """Called only after exact-payload approval, without retries or substitution."""
    require(
        isinstance(provider, str)
        and provider in MODELS
        and isinstance(model, str)
        and (provider == "ollama" or model == MODELS[provider]),
        "Choose a supported provider and model.",
    )
    require(
        isinstance(prompt, str)
        and prompt.strip()
        and len(prompt.encode("utf8", "surrogatepass")) <= PROMPT_LIMIT
        and not any(0xD800 <= ord(c) <= 0xDFFF for c in prompt),
        "Enter a nonempty edit request within the planner's input limit.",
    )
    key = None
    if provider in keys.ENDPOINTS:
        try:
            key = vault.get(provider)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ValueError("Check access to the local credential store.") from None
        require(key, "Save a key for this provider in API keys first.")
        keys._validate(provider, key)
    try:
        if provider == "ollama":
            answer = _local(model, prompt)
        elif provider == "codex":
            answer = codex_trial.plan(prompt)
        else:
            answer = _remote(provider, model, prompt, key)
        require(
            isinstance(answer, str)
            and answer.strip()
            and len(answer.encode()) <= ANSWER_LIMIT
            and not (key and key in answer),
            "Missing or unexpected reply.",
        )
        return answer
    except (
        AttributeError,
        KeyError,
        IndexError,
        ValueError,
        TypeError,
        OSError,
        http.client.HTTPException,
        subprocess.SubprocessError,
        RecursionError,
    ):
        # Neither provider errors nor subprocess diagnostics should reach the UI.
        pass
    raise ValueError(
        "The selected planner failed or returned an incomplete reply. Check access and settings before trying again."
    )
