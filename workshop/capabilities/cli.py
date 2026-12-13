"""Additional cad machine commands. Only the CLI can import or persist results."""

import json
import sqlite3
import sys
from pathlib import Path

from .. import core, machine
from ..review.records import regular
from . import TASKS, _snapshot, history, portable, read, refresh, station, store


def register(actions):
    for name, help_text in (
        ("refresh", "check the CAD reference and update the local station store"),
        ("inventory", "discover hardware and tools and update a changed snapshot"),
        ("capabilities", "inspect verified capabilities and active preferences"),
        ("resources", "sample current CPU, RAM, GPU and storage availability"),
        ("benchmarks", "show recent synthetic measurements and failures"),
        ("limitations", "explain local restrictions and unverified capabilities"),
        ("recommend", "plan a task with optional per-job resource estimates"),
        ("record", "replay an external stock device campaign into local history"),
        ("report", "prepare a portable summary without device identities"),
    ):
        parser = actions.add_parser(name, help=help_text, allow_abbrev=False)
        parser.add_argument("--json", action="store_true", help="print JSON (default)")
        if name == "recommend":
            parser.add_argument("task", choices=TASKS)
            for key in ("ram", "vram", "disk"):
                parser.add_argument(f"--{key}-mib", type=int, metavar="MIB")
        if name == "record":
            parser.add_argument("folder", type=Path)
        if name == "inventory":
            parser.add_argument(
                "--models",
                action="store_true",
                help="also list private local model tags and declared weights",
            )
        if name == "report":
            parser.add_argument(
                "--save",
                action="store_true",
                help="write a new JSON file under .cad/reports",
            )


def save_report(data):
    parent = machine.SETTINGS.parent
    parent.mkdir(mode=0o700, exist_ok=True)
    folder = regular(parent, True) / "reports"
    folder.mkdir(mode=0o700, exist_ok=True)
    name = "capabilities-" + store.now().split("+")[0].replace(":", "") + "Z.json"
    with (regular(folder, True) / name).open("x", encoding="utf8") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    print(f"Saved .cad/reports/{name}", file=sys.stderr)


def run(args, config):
    machine.apply(config)
    code = 0
    if args.action == "refresh":
        report = core.doctor(config["required"], config["printer"])
        data = refresh(report)
        if not report["ok"]:
            print("Some station checks failed. Inspect cad doctor.", file=sys.stderr)
            code = 1
    elif args.action == "record":
        try:
            data = history.campaign(args.folder)
        except sqlite3.Error as exc:
            raise ValueError("Cannot update the local capability store.") from exc
        code = int(not data["ok"])
    elif args.action == "report":
        data = portable()
        if args.save:
            save_report(data)
    elif args.action == "inventory":
        data = _snapshot(write=True)["inventory"]
        if args.models:
            data["local_models"] = station.local_models(names=True)
    elif args.action == "recommend":
        data = read(
            "recommend",
            task=args.task,
            ram_mib=args.ram_mib,
            vram_mib=args.vram_mib,
            disk_mib=args.disk_mib,
        )
    else:
        data = read(args.action)
    print(json.dumps(data, indent=2, allow_nan=False))
    return code
