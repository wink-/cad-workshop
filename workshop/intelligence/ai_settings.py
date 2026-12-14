"""Private editor preferences. No prompts, credentials or network discovery."""

from .. import intent, machine
from ..parts.catalog import require
from ..review.records import regular
from . import edit_providers

OFFLINE = "offline"
ERROR = "AI settings are unreadable. Using offline commands. Check .cad/ai.json or reset AI settings."


def _path():
    return machine.SETTINGS.with_name("ai.json")


def _read():
    path = _path()
    require(
        not path.parent.is_symlink()
        and not path.parent.is_junction()
        and not path.is_symlink(),
        ERROR,
    )
    if not path.exists():
        return {"provider": OFFLINE, "models": {}}
    with regular(path).open("rb") as source:
        raw = source.read(4097)
    require(len(raw) <= 4096, ERROR)
    data = intent.decode(raw)
    require(
        data.keys() == {"provider", "models"} and isinstance(data["models"], dict),
        ERROR,
    )
    for provider, model in data["models"].items():
        edit_providers.validate_model(provider, model)
    require(
        isinstance(data["provider"], str)
        and (data["provider"] == OFFLINE or data["provider"] in data["models"]),
        ERROR,
    )
    return data


def inspect(*, demo=False):
    if demo:
        return dict(provider=OFFLINE, providers=[], warning="")
    warning = ""
    try:
        data = _read()
    except (ValueError, OSError):
        data = {"provider": OFFLINE, "models": {}}
        warning = ERROR
    items = edit_providers.options()
    for item in items:
        item["model"] = data["models"].get(item["id"], item["model"])
    return dict(provider=data["provider"], providers=items, warning=warning)


def manage(action, *, provider=None, model=None):
    if action == "get":
        return inspect()
    if action == "reset":
        data = dict(provider=OFFLINE, models={})
    else:
        require(action == "save" and isinstance(provider, str), "Select a provider.")
        if provider == OFFLINE:
            require(model == "", "Offline commands do not use a model.")
        else:
            edit_providers.validate_model(provider, model)
        try:
            data = _read()
        except (OSError, ValueError):
            raise ValueError(ERROR) from None
        data["provider"] = provider
        if provider != OFFLINE:
            data["models"][provider] = model
    path = _path()
    if path.exists():
        regular(path)
    machine.write_local(path, data)
    return inspect()


def register(actions):
    parser = actions.add_parser(
        "settings",
        help="view or set the local enclosure editing defaults",
        allow_abbrev=False,
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--provider", choices=[OFFLINE, *edit_providers.CHOICES])
    group.add_argument(
        "--reset",
        action="store_true",
        help="restore offline commands and clear model preferences",
    )
    parser.add_argument(
        "--model",
        help="model ID from the provider's list or an installed local Ollama name:tag",
    )
    parser.add_argument("--json", action="store_true", help="print JSON (default)")


def run(args):
    if args.provider:
        require(
            args.provider == OFFLINE or args.model is not None,
            "Specify --model for this provider.",
        )
        return manage("save", provider=args.provider, model=args.model or "")
    require(args.model is None, "Specify --provider with --model.")
    return manage("reset" if args.reset else "get")
