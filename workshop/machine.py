"""Per-checkout choices. Never write to the tracked application or printer catalogs."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import apps
from .parts import catalog

SETTINGS = apps.ROOT / ".cad" / "machine.json"


def defaults():
    return dict(units="in", printer=catalog.DEFAULT_PROFILE, required=[], paths={})


def validate(config):
    if not isinstance(config, dict) or config.keys() != defaults().keys():
        raise ValueError(
            "Unexpected machine settings. Check .cad/machine.json or use cad machine reset."
        )
    required = config["required"]
    paths = config["paths"]
    if (
        config["units"] not in ("mm", "in")
        or not isinstance(config["printer"], str)
        or not isinstance(required, list)
        or not all(isinstance(k, str) and k in apps.PROFILES for k in required)
        or not isinstance(paths, dict)
        or not all(
            k in apps.APPS and isinstance(v, str) and Path(v).is_absolute()
            for k, v in paths.items()
        )
    ):
        raise ValueError(
            "Invalid machine settings. Check .cad/machine.json or use cad machine reset."
        )
    return config


def load():
    if SETTINGS.is_symlink() or SETTINGS.parent.is_symlink():
        raise ValueError("Refusing linked machine settings")
    if not SETTINGS.exists():
        return defaults()
    return validate(json.loads(SETTINGS.read_text(encoding="utf8")))


def apply(config):
    for key, path in config["paths"].items():
        os.environ.setdefault("CAD_" + key.upper(), path)


def save(config):
    validate(config)
    write_local(SETTINGS, config)


def write_local(path, config):
    if path.parent.is_symlink() or path.parent.is_junction() or path.is_symlink():
        raise ValueError("Refusing linked machine settings")
    path.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf8", delete=False
    ) as stream:
        json.dump(config, stream, indent=2)
        stream.write("\n")
    Path(stream.name).replace(path)


def render_settings():
    # Optional companion file keeps machine.json readable by previous releases.
    return SETTINGS.with_name("render.json")


def register(sub):
    from .capabilities import cli

    machine = sub.add_parser(
        "machine", help="inspect station capabilities and set local preferences"
    )
    actions = machine.add_subparsers(dest="action", required=True)
    cli.register(actions)
    actions.add_parser("show", help="show local settings, including private paths")
    actions.add_parser(
        "reset", help="restore core defaults without deleting calibration files"
    )
    configure = actions.add_parser(
        "configure", help="change only the settings supplied"
    )
    configure.add_argument("--units", choices=("mm", "in"))
    configure.add_argument("--printer", metavar="PROFILE")
    configure.add_argument(
        "--renderer",
        choices=("CPU", "auto"),
        help="use CPU or the fastest currently verified Cycles device",
    )
    group = configure.add_mutually_exclusive_group()
    group.add_argument(
        "--require",
        action="append",
        choices=apps.PROFILES,
        help="replace required desktop profiles, repeat to combine",
    )
    group.add_argument(
        "--core-only", action="store_true", help="make all desktop tools optional again"
    )
    configure.add_argument("--app", metavar="TOOL=PATH", action="append", default=[])
    configure.add_argument(
        "--clear-app", choices=apps.APPS, action="append", default=[]
    )


def run(args):
    config = defaults() if args.action == "reset" else load()
    if args.action not in ("show", "configure", "reset"):
        from .capabilities import cli

        return cli.run(args, config)
    if args.action == "configure":
        if args.units:
            config["units"] = args.units
        if args.printer is not None:
            catalog.profile(args.printer)
            config["printer"] = args.printer
        if args.require or args.core_only:
            config["required"] = list(dict.fromkeys(args.require or []))
        for name in args.clear_app:
            config["paths"].pop(name, None)
        for item in args.app:
            key, _, raw = item.partition("=")
            path = Path(raw).expanduser()
            if (
                key not in apps.APPS
                or not path.is_absolute()
                or not path.is_file()
                or not os.access(path, os.X_OK)
            ):
                raise ValueError(
                    f"Use TOOL=absolute executable path. Tools include {', '.join(apps.APPS)}"
                )
            config["paths"][key] = str(path)
    if args.action != "show":
        save(config)
    if args.action == "reset" or getattr(args, "renderer", None):
        from .lab.hardware import preference

        preference("CPU" if args.action == "reset" else args.renderer)
    if render_settings().exists():
        from .lab.hardware import settings

        record = settings()
        config["render"] = {
            "mode": record.get("mode", "CPU"),
            "last_check": record.get("verified_at"),
        }
    print(json.dumps(config, indent=2))
