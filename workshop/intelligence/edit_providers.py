"""One confirmed planning turn. The caller must validate the untrusted edit."""

import base64
import http.client
import json
import os
import shutil
import subprocess
from contextlib import closing

from .. import intent
from ..parts.catalog import require
from . import _providers, codex_trial, keys, ollama, vault

PROMPT_LIMIT = 16_384
ANSWER_LIMIT = 8_192
MAX_OUTPUT = 1_024
# The first entry is the existing default. Listing choices requires no account
# access. These IDs are specific to the editor, separate from trial baselines.
CHOICES = {
    "openai": (
        "gpt-5-mini",
        "gpt-5-nano",
        "gpt-6.2-sol",
        "gpt-6.2-astra",
        "gpt-6.3-astra",
    ),
    "gemini": (
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "gemini-3.8-flash",
        "gemini-4-carbon",
        "gemini-4-neon",
    ),
    "anthropic": (
        "claude-haiku-4-5-20251001",
        "claude-sonnet-4-6",
        "claude-haiku-5-5",
        "claude-sonnet-5-5",
        "claude-opus-5-5",
    ),
    "openrouter": (
        "openai/gpt-5-mini",
        "openai/gpt-5-nano",
        "openai/gpt-6.3-astra",
        "anthropic/claude-sonnet-4.6",
    ),
    "ollama": ("qwen3:4b", "qwen3:8b", "qwen3:14b"),
    "codex": (codex_trial.MODEL, "gpt-6.2-astra", "gpt-6.2-sol"),
}
MODELS = {provider: choices[0] for provider, choices in CHOICES.items()}


def validate_model(provider, model):
    require(
        isinstance(provider, str) and provider in CHOICES and isinstance(model, str),
        "Choose a supported provider and model.",
    )
    if provider == "ollama":
        ollama.validate_model(model)
    else:
        require(
            model in CHOICES[provider], "Choose a supported model for this provider."
        )


def route(model):
    return {"openai": "OpenAI", "anthropic": "Anthropic"}[model.split("/")[0]]


def catalog():
    """Editor request formats only. No discovery, key lookup or model calls."""
    names = {"ollama": "Local Ollama", "codex": "Codex CLI"}
    return [
        dict(
            id=provider,
            name=names.get(provider) or keys.ENDPOINTS[provider][0],
            model=model,
            models=list(CHOICES[provider]),
            routes={m: route(m) for m in CHOICES[provider]}
            if provider == "openrouter" else {},
        )
        for provider, model in MODELS.items()
    ]


def options():
    """Passive discovery. Availability of a transport does not verify access."""
    items = catalog()
    for item in items:
        provider = item["id"]
        ready = True
        if provider == "ollama":
            ready = bool(shutil.which("ollama"))
            detail = "Requires an installed model:tag and a trusted local-only server."
        elif provider == "codex":
            ready = bool(shutil.which("codex.exe" if os.name == "nt" else "codex"))
            detail = (
                f"Requires Codex CLI {codex_trial.CLIENT}, a ChatGPT login and no global "
                "AGENTS.md or AGENTS.override.md in the Codex home. "
                "The CLI uses subscription limits and adds system context, "
                "which may include the temporary folder path."
            )
        else:
            detail = "Requires a saved key. One API request may incur charges."
        item.update(remote=provider != "ollama", ready=ready, detail=detail)
    return items


def _request(provider, model, prompt, *, max_output=MAX_OUTPUT, images=None):
    b64_images = [base64.b64encode(img).decode("ascii") for img in (images or ())]
    message = {"role": "user", "content": prompt}
    if provider == "openai":
        if b64_images:
            content = [{"type": "input_text", "text": prompt}]
            content.extend(
                {
                    "type": "input_image",
                    "image_url": f"data:image/png;base64,{b64}",
                    "detail": "high",
                }
                for b64 in b64_images
            )
            payload_input = [{"role": "user", "content": content}]
        else:
            payload_input = prompt
        return "/v1/responses", dict(
            model=model,
            input=payload_input,
            store=False,
            stream=False,
            max_output_tokens=max_output,
            reasoning={"effort": "minimal" if model.startswith("gpt-5-") else "low"},
            text={"format": {"type": "json_object"}},
        )
    if provider == "gemini":
        # Direct Interactions API (text or multimodal PNG sheets). The separate Gemini CLI remains
        # restricted to the built-in synthetic drawing cases.
        if b64_images:
            gem_input = [{"type": "text", "text": prompt}]
            gem_input.extend(
                {
                    "type": "image",
                    "mime_type": "image/png",
                    "resolution": "high",
                    "data": b64,
                }
                for b64 in b64_images
            )
        else:
            gem_input = prompt
        return "/v1beta/interactions", dict(
            model=model,
            input=gem_input,
            store=False,
            stream=False,
            cache_control={"mode": "off"},
            generation_config={
                "max_output_tokens": max_output,
                "thinking_level": "minimal"
                if model in ("gemini-3.5-flash-lite", "gemini-3.6-flash")
                else "low",
            },
            response_format={"type": "text", "mime_type": "application/json"},
        )
    if provider == "anthropic":
        if b64_images:
            ant_content = [{"type": "text", "text": prompt}]
            ant_content.extend(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": b64,
                    },
                }
                for b64 in b64_images
            )
            message = {"role": "user", "content": ant_content}
        return "/v1/messages", dict(
            model=model,
            messages=[message],
            max_tokens=max_output,
            stream=False,
        )
    require(provider == "openrouter", "Unknown API provider.")
    if b64_images:
        or_content = [{"type": "text", "text": prompt}]
        or_content.extend(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64}"},
            }
            for b64 in b64_images
        )
        message = {"role": "user", "content": or_content}
    body = dict(
        model=model,
        messages=[message],
        stream=False,
        max_completion_tokens=max_output,
        provider={
            "only": [route(model).lower()],
            "allow_fallbacks": False,
            "data_collection": "deny",
        },
    )
    if route(model) == "OpenAI":
        body["response_format"] = {"type": "json_object"}
    return "/api/v1/chat/completions", body


def _single(items):
    require(isinstance(items, list) and len(items) == 1, "Expected a single reply.")
    return items[0]


def _answer(provider, model, data):
    require(data.get("error") is None and not data.get("errors"), "Provider error.")
    expected = {model}
    if provider in ("openai", "openrouter") and model.split("/")[-1] in (
        "gpt-5-mini",
        "gpt-5-nano",
    ):
        expected.add(model + "-2025-08-07")
    require(data["model"] in expected, "Unexpected model.")
    if provider == "openrouter":
        require(
            data["provider"].casefold() == route(model).casefold(), "Unexpected route."
        )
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


def _remote(provider, model, prompt, key, *, max_output=MAX_OUTPUT, images=None):
    path, body = _request(provider, model, prompt, max_output=max_output, images=images)
    headers = _providers.provider_headers(provider, key)
    host = keys.ENDPOINTS[provider][1]
    with closing(http.client.HTTPSConnection(host, timeout=60)) as conn:
        conn.request("POST", path, body=json.dumps(body).encode(), headers=headers)
        with conn.getresponse() as response:
            require(response.status == 200, "Provider refused the request.")
            return _answer(
                provider, model, intent.decode(response.read(intent.LIMIT + 1))
            )


def _local(model, prompt, *, max_output=MAX_OUTPUT, images=None):
    # Require local weights and match the server's manifest before sending text.
    digest = _providers.verify_local_ollama(model, ollama_mod=ollama)
    msg_in = {"role": "user", "content": prompt}
    if images:
        info = ollama._call("/api/show", {"model": model})
        caps = info.get("capabilities")
        require(
            isinstance(caps, list) and "vision" in caps,
            "Visual sheets require a local vision-capable Ollama model.",
        )
        msg_in["images"] = [base64.b64encode(img).decode("ascii") for img in images]
    result = ollama._call(
        "/api/chat",
        dict(
            model=model,
            messages=[msg_in],
            format="json",
            stream=False,
            think=False,
            options={"temperature": 0, "num_predict": max_output},
        ),
    )
    msg = result["message"]
    require(
        result["model"] == model
        and result["done"] is True
        and result["done_reason"] == "stop"
        and msg["role"] == "assistant"
        and not msg.get("tool_calls"),
        "Local response not verified.",
    )
    _providers.verify_ollama_post_call(model, digest, ollama_mod=ollama)
    return msg["content"]


def generate(provider, model, prompt):
    """Called only after exact-payload approval, without retries or substitution."""
    validate_model(provider, model)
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
            answer = codex_trial.plan(prompt, model)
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
