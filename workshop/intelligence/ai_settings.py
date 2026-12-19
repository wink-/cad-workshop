"""Workspace-backed preferences for the prepared enclosure editor."""

from .. import settings
from ..parts.catalog import require
from . import edit_providers

OFFLINE = "offline"


def inspect(root=None, *, demo=False):
    if demo:
        return dict(provider=OFFLINE, providers=[], warning="")
    try:
        role = settings.load(root)[settings.ENCLOSURE_ROLE]
    except (ValueError, OSError):
        return dict(
            provider=OFFLINE,
            providers=[],
            warning="Check workspace settings. Only offline commands are available.",
        )
    items = edit_providers.options()
    for item in items:
        item["model"] = role["models"].get(item["id"], item["model"])
    return dict(provider=role["engine"], providers=items, warning="")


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
            args.provider == OFFLINE or args.model,
            "Specify --model for this provider.",
        )
        settings.update({
            settings.ENCLOSURE_ROLE: {"engine": args.provider, "model": args.model}
        })
    else:
        require(args.model is None, "Specify --provider with --model.")
        if args.reset:
            settings.reset(keys=[settings.ENCLOSURE_ROLE])
    return inspect()
