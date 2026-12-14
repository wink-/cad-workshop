"""Single-shot review against an explicitly confirmed, already running local service."""

import base64
import hashlib
import json
import os
import re
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from .. import intent
from ..parts.catalog import require
from ..review.records import regular
from . import protocol


def validate_model(model):
    require(
        isinstance(model, str)
        and re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,46}:[a-z0-9][a-z0-9._-]{0,46}", model)
        and "cloud" not in model,
        "Choose a local library model with an explicit tag.",
    )


def manifest(model):
    validate_model(model)
    root = Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama/models")
    require(
        root.is_absolute() and not str(root).startswith(("//", "\\\\")),
        "Use local Ollama storage.",
    )
    name, tag = model.split(":")
    parent = regular(root, True)
    for directory in ("manifests", "registry.ollama.ai", "library", name):
        parent = regular(parent / directory, True)
    with regular(parent / tag).open("rb") as stream:
        raw = stream.read(intent.LIMIT + 1)
    data = intent.decode(raw)
    require(
        isinstance(data.get("layers"), list)
        and any(
            isinstance(layer, dict)
            and layer.get("mediaType") == "application/vnd.ollama.image.model"
            and type(layer.get("size")) is int
            and layer["size"] > 0
            for layer in data["layers"]
        ),
        "Expected a locally installed model with weights.",
    )
    return hashlib.sha256(raw).hexdigest()


def _call(path, data=None):
    client = HTTPConnection("127.0.0.1", 11434, timeout=90)
    try:
        client.request(
            "GET" if data is None else "POST",
            path,
            json.dumps(data) if data is not None else None,
            {"Content-Type": "application/json"},
        )
        response = client.getresponse()
        require(response.status == 200, "Local model request failed.")
        return intent.decode(response.read(intent.LIMIT + 1))
    except (HTTPException, OSError, ValueError) as exc:
        raise ValueError("Check the local-only Ollama server and model.") from exc
    finally:
        client.close()


def invoke(case, model, expected):
    require(manifest(model) == expected, "Local model changed after planning.")
    tags = _call("/api/tags").get("models")
    require(isinstance(tags, list), "Missing local model list.")
    matches = [
        item for item in tags if isinstance(item, dict) and item.get("name") == model
    ]
    require(
        len(matches) == 1 and matches[0].get("digest") == expected,
        "The running service does not match the installed model.",
    )
    info = _call("/api/show", {"model": model})
    for item in (info, matches[0]):
        require(
            not any(item.get(k) for k in ("remote_model", "remote_host", "cloud")),
            "Remote model refused.",
        )
    capabilities = info.get("capabilities")
    require(
        isinstance(capabilities, list) and "completion" in capabilities,
        "Choose a local completion model.",
    )
    message = {"role": "user", "content": protocol.request(case)}
    if case["image_png"]:
        require("vision" in capabilities, "The drawing requires a vision model.")
        message["images"] = [base64.b64encode(case["image_png"]).decode("ascii")]
    data = _call(
        "/api/chat",
        {
            "model": model,
            "stream": False,
            "format": "json",
            "messages": [message],
            "options": {"temperature": 0, "num_predict": 2048},
        },
    )
    response = data.get("message")
    require(
        data.get("done") is True
        and data.get("model") == model
        and data.get("done_reason") == "stop"
        and isinstance(response, dict)
        and response.get("role") == "assistant"
        and not response.get("tool_calls")
        and isinstance(response.get("content"), str)
        and manifest(model) == expected,
        "Incomplete or mismatched local response.",
    )
    return {
        "response": intent.decode(response["content"].encode()),
        "input_tokens": data.get("prompt_eval_count"),
        "output_tokens": data.get("eval_count"),
    }
