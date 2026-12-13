"""Explicit, local management of provider API keys. Never serialize a secret."""

import http.client
import json
import os
from contextlib import closing

from ..parts.catalog import require
from . import vault

# These are the only destinations for key checks. No configurable URLs,
# redirects, inference calls, project data or provider diagnostics.
ENDPOINTS = {
    "openai": ("OpenAI", "api.openai.com", "/v1/models"),
    "gemini": (
        "Google Gemini",
        "generativelanguage.googleapis.com",
        "/v1beta/models?pageSize=1",
    ),
    "openrouter": ("OpenRouter", "openrouter.ai", "/api/v1/key"),
    "anthropic": ("Anthropic", "api.anthropic.com", "/v1/models?limit=1"),
}
LIMIT = 1_048_576
ADVICE = {
    "accepted": "The provider accepted this key for the access check.",
    "rejected": "The provider rejected the key. Check the value and expiration.",
    "denied": "Access denied. Check key restrictions and permissions for this endpoint.",
    "limited": "Rate or quota limit reached. Try again later.",
    "balance": "The provider reported a billing restriction. Check your account.",
    "network": "Connection failed. Check your network and system certificates.",
    "service": "The provider is temporarily unavailable. Try again later.",
    "unverified": "Unexpected response. Access could not be verified.",
}


def _validate(provider, key):
    require(
        isinstance(key, str)
        and 0 < len(key) <= 1024
        and key.isascii()
        and key.isprintable()
        and " " not in key,
        "Enter just the API key, without spaces, line breaks or an authorization header.",
    )
    # Catch common paste mistakes before a secret can reach the wrong host.
    # Unknown key formats may still be valid as providers rotate prefixes.
    for prefix, owner in (
        ("sk-or-", "openrouter"),
        ("sk-ant-", "anthropic"),
        ("sk-proj-", "openai"),
        ("sk-svcacct-", "openai"),
        ("AIza", "gemini"),
        ("AQ.", "gemini"),
    ):
        if key.startswith(prefix):
            require(
                owner == provider, "This key appears to belong to a different provider."
            )
            break


def gemini_key(environ):
    """Existing launch environments take precedence for authorized CLI trials."""
    key = environ.get("GEMINI_API_KEY") or vault.get("gemini")
    require(key, "Save a Gemini key in API keys or set GEMINI_API_KEY.")
    _validate("gemini", key)
    return key


def _accepted(provider, data):
    if not isinstance(data, dict) or "error" in data:
        return False
    if provider == "openrouter":
        item = data.get("data")
        return isinstance(item, dict) and isinstance(item.get("label"), str)
    models = data.get("models" if provider == "gemini" else "data")
    if provider == "openai" and data.get("object") != "list":
        return False
    field = "name" if provider == "gemini" else "id"
    return isinstance(models, list) and all(
        isinstance(model, dict) and isinstance(model.get(field), str)
        for model in models
    )


def _check(provider, key):
    _, host, path = ENDPOINTS[provider]
    headers = {"Accept": "application/json"}
    if provider == "gemini":
        headers["x-goog-api-key"] = key
    else:
        headers["Authorization"] = "Bearer " + key
    if provider == "anthropic":
        headers["anthropic-version"] = "2026-10-21"
    try:
        with closing(http.client.HTTPSConnection(host, timeout=8)) as conn:
            conn.request("GET", path, headers=headers)
            with conn.getresponse() as reply:
                if reply.status != 200:
                    if 500 <= reply.status < 600:
                        return "service"
                    return {
                        400: "rejected" if provider == "gemini" else "unverified",
                        401: "rejected",
                        402: "balance",
                        403: "denied",
                        429: "limited",
                    }.get(reply.status, "unverified")
                raw = reply.read(LIMIT + 1)
                if len(raw) <= LIMIT and _accepted(provider, json.loads(raw)):
                    return "accepted"
    except (OSError, http.client.HTTPException):
        return "network"
    except (ValueError, RecursionError):
        pass
    return "unverified"


def manage(action, *, provider=None, key=None):
    """Only return fixed metadata and sanitized results to the app and CLI."""
    if action == "list":
        return {
            "store": vault.name(),
            "gemini_override": bool(os.environ.get("GEMINI_API_KEY")),
            "providers": [
                {
                    "provider": p,
                    "name": name,
                    "host": host,
                    "saved": vault.get(p) is not None,
                }
                for p, (name, host, _) in ENDPOINTS.items()
            ],
        }
    require(
        isinstance(provider, str) and provider in ENDPOINTS, "Unknown API provider."
    )
    if action == "set":
        _validate(provider, key)
        vault.put(provider, key)
        return {"provider": provider, "saved": True}
    if action == "remove":
        vault.remove(provider)
        return {"provider": provider, "saved": False}
    require(action == "test", "Choose a key action.")
    saved = vault.get(provider)
    require(saved is not None, "Save a key for this provider first.")
    _validate(provider, saved)
    state = _check(provider, saved)
    return {
        "provider": provider,
        "state": state,
        "passed": state == "accepted",
        "message": ADVICE[state],
    }


def register(actions):
    group = actions.add_parser(
        "keys", help="manage API keys in the system credential store"
    )
    commands = group.add_subparsers(dest="key_action", required=True)
    for action, help_text in (
        ("list", "show which providers have saved keys offline"),
        ("set", "save or replace a key using a hidden terminal prompt"),
        ("test", "check the saved key online without generating a response"),
        ("remove", "delete the local copy of a key"),
    ):
        cmd = commands.add_parser(action, help=help_text, allow_abbrev=False)
        cmd.add_argument("--json", action="store_true", help="print JSON (default)")
        if action != "list":
            cmd.add_argument("provider", choices=ENDPOINTS)


def run(args):
    import getpass
    import sys
    import warnings

    if args.key_action == "list":
        return manage("list")
    key = None
    if args.key_action == "set":
        require(
            sys.stdin.isatty(),
            "Use an interactive terminal or the local API keys page.",
        )
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                key = getpass.getpass(
                    f"New {ENDPOINTS[args.provider][0]} key (hidden): "
                )
            except (getpass.GetPassWarning, EOFError, OSError):
                raise ValueError(
                    "Hidden input unavailable. Use the local API keys page."
                ) from None
    return manage(args.key_action, provider=args.provider, key=key)
