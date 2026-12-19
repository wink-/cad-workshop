"""Local review commands, independent of any agent."""

import json
from datetime import UTC, datetime
from pathlib import Path

from .delta import compare
from .records import describe, history, project, read


def register(sub):
    for command, help_text in (
        ("revisions", "list build IDs in chronological order"),
        ("review", "check room access and review a completed revision"),
        ("compare", "compare two checked revisions and highlight changes"),
    ):
        p = sub.add_parser(command, help=help_text)
        p.add_argument("name")
        p.add_argument("--json", action="store_true")
        if command != "revisions":
            p.add_argument(
                "--strict", action="store_true", help="also fail on warnings"
            )
        if command == "review":
            p.add_argument("--revision")
            p.add_argument(
                "--allow-sealed",
                action="append",
                default=[],
                metavar="ROOM",
                help="acknowledge an intentionally disconnected space",
            )
        if command == "compare":
            p.add_argument(
                "--base", help="baseline build ID, defaults to the preceding revision"
            )
            p.add_argument("--target", help="new build ID, defaults to latest")
            p.add_argument(
                "--lock",
                action="append",
                default=[],
                help="protect a baseline metric or feature, repeatable",
            )
            p.add_argument(
                "--html",
                action="store_true",
                help="also write the review sheet in JSON mode",
            )


def pair(folder, base=None, target=None, locks=()):
    after = read(folder, target)
    if base is None:
        ids = history(folder)
        index = ids.index(after.directory.name)
        if index == 0:
            raise ValueError(
                "No preceding revision. Build a second revision or select --base."
            )
        base = ids[index - 1]
    before = read(folder, base)
    return before, after, compare(before, after, locks)


def run(args):
    folder = project(args.name)
    if args.command == "revisions":
        names = history(folder)
        print(json.dumps(names, indent=2) if args.json else "\n".join(names))
        return 0
    if args.command == "compare":
        a, b, result = pair(folder, args.base, args.target, args.lock)
        if args.html or not args.json:
            from .sheet import render

            path = (
                folder
                / "out"
                / datetime.now(UTC).strftime("review-%Y%m%d-%H%M%S-%fZ.html")
            )
            page = render(a, b, result)
            with path.open("x", encoding="utf8") as stream:
                stream.write(page)
            result["sheet"] = str(path)
    else:
        result = describe(read(folder, args.revision))
        if args.allow_sealed:
            spaces = result.get("access", {}).get("unreachable", [])
            if not all(name in spaces for name in args.allow_sealed):
                raise ValueError(
                    "Acknowledge only an unreachable room reported by cad review"
                )
            for f in result["findings"]:
                if f["code"] == "NO_DOOR_ROUTE" and f["location"] in args.allow_sealed:
                    f.update(
                        severity="info",
                        action="Intentional separation acknowledged for this review.",
                    )
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for key in (
            "metrics",
            "features",
            "material",
            "access",
            "routes",
            "cuts",
            "takeoff",
            "assumptions",
        ):
            if result.get(key):
                print(key, json.dumps(result[key], ensure_ascii=True))
        for row in result["findings"]:
            print(
                row["severity"],
                row["code"],
                row["location"],
                row["evidence"],
                row["action"],
            )
        if result.get("sheet"):
            print(result["sheet"])
    return int(
        any(
            f["severity"] == "error" or (args.strict and f["severity"] == "warning")
            for f in result["findings"]
        )
    )


def register_models(sub):
    components = sub.add_parser(
        "components", help="purchased part envelopes and fastener IDs"
    )
    components.add_argument("id", nargs="?")
    components.add_argument("--json", action="store_true")
    for command, desc in (
        ("assembly", "inspect native SolidCraft assemblies or TOML component layouts"),
        ("inspect", "write an offline 3D inspection of a solid model"),
        ("live", "refresh the local FreeCAD and Blender handoff"),
    ):
        p = sub.add_parser(command, help=desc)
        p.add_argument("name")
        p.add_argument("--json", action="store_true")
        if command == "assembly":
            p.add_argument("--engine", choices=("solidcraft", "build123d"),
                           help="select src/assembly.sc or src/assembly.toml when both exist")
            scope = p.add_mutually_exclusive_group()
            scope.add_argument("--study", help="check one saved SolidCraft motion study")
            scope.add_argument("--all-studies", action="store_true", help="check every saved motion study")
            p.add_argument("--samples", type=int, help="2 to 1000 samples per study, including endpoints")
        if command == "inspect":
            p.add_argument(
                "--glb",
                action="store_true",
                help="also export a glTF 2.0 binary model.glb beside the inspection output",
            )
        if command == "live":
            mode = p.add_mutually_exclusive_group()
            mode.add_argument("--assembly", action="store_true")
            mode.add_argument("--framing", action="store_true")


def models(args):
    from . import assembly, model

    if args.command == "components":
        data = assembly.catalog()
        if args.id:
            if args.id not in data:
                raise ValueError("Unknown component. Run cad components.")
            data = {args.id: data[args.id]}
        print(
            json.dumps(data, indent=2)
            if args.json
            else "\n".join(f"{k}  {v}" for k, v in data.items())
        )
        return 0
    folder = project(args.name)
    if args.command == "assembly":
        from . import native_assembly

        if native_assembly.selected(folder, args):
            result = native_assembly.inspect(folder, args.study, args.all_studies, args.samples)
            print(json.dumps(result, indent=2) if args.json else native_assembly.describe(result))
            return int(not result["ok"])
    if args.command == "live":
        result = model.publish_live(folder, args.assembly, args.framing)
    else:
        result = model.inspection(folder, args.command == "assembly")
        if args.command == "inspect" and getattr(args, "glb", False):
            glb_path = model.export_glb(
                read(folder),
                Path(result["viewer"]).parent / "model.glb",
            )
            result["glb"] = str(glb_path)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for f in result.get("findings", []):
            print(f["severity"], f["code"], f["location"], f["evidence"], f["action"])
        print(result.get("viewer") or result["snapshot"])
        if result.get("glb"):
            print(result["glb"])
    return int(not result.get("ok", True))
