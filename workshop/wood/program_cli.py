"""Local pipe for agents that cannot import the Python builder."""

import json
import sys
import tomllib
from pathlib import Path

from ..parts.catalog import require
from . import parse
from .program import check
from .workflow import MAX_DOCUMENT, document


def register(sub):
    wood = sub.add_parser("wood", help="check, compile, preview or explicitly save a wood program")
    actions = wood.add_subparsers(dest="wood_action", required=True)
    for name, desc in (("check", "report sizes, contacts, cuts and layout issues"),
                       ("compile", "emit editable design.toml on stdout after checking the layout"),
                       ("preview", "verify solids, requirements and purchases without saving the project"),
                       ("save", "publish the exact preview and a checked cut plan for one named project")):
        cmd = actions.add_parser(name, help=desc)
        if name != "check":
            cmd.add_argument("name", help="portable project name")
        if name == "preview":
            cmd.add_argument("--write", type=Path, help="write a standalone preview packet to an unused folder")
        if name == "save":
            cmd.add_argument("--preview", required=True, help="preview_sha256 returned by cad wood preview")
        cmd.add_argument("--input", type=Path, help="local wood program JSON file (default stdin)")
        cmd.add_argument("--material", help="default material name (defaults to the document or wood)")
        if name in ("check", "compile"):
            cmd.add_argument("--parts", action="store_true", help="include IDs and actual face coordinates in the report")
            cmd.add_argument("--board-trim-mm", type=float, help="raw end trim per end for the stock check, in mm")
        cmd.add_argument("--json", action="store_true", help="emit machine-readable result")


def run(args):
    limit = MAX_DOCUMENT
    if args.input:
        with args.input.open("rb") as stream:
            raw = stream.read(limit + 1)
    else:
        raw = sys.stdin.buffer.read(limit + 1)
    require(len(raw) <= limit, "Wood layout exceeds 80 KiB including its header.")
    try:
        program = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise ValueError("Expected UTF-8 JSON with units and parts.") from None
    spec = document(program, args.material)
    if args.wood_action in ("preview", "save"):
        from .workflow import run as execute

        try:
            result = execute(args.name, spec, preview=getattr(args, "preview", None), write=getattr(args, "write", None))
        except ValueError as exc:
            if not args.json:
                raise
            print(json.dumps({"ok": False, "action": args.wood_action, "issues": [str(exc)]}))
            return 1
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        else:
            m, buy = result["metrics"], result["purchases"]
            print(f"{result['action']} {args.name} · {m['pieces']} parts · {m['hardware_count']} fittings "
                  f"· {buy['stock_count']} stock items")
            for finding in result["findings"] + buy["warnings"]:
                print(f"{finding['code']}  {finding['action']}")
            if "directory" in result:
                print(f"Open {result['directory']}/index.html")
            if args.wood_action == "preview":
                print("Use the same input with cad wood save and --preview " + result["preview_sha256"])
            else:
                print(f"Saved {result['revision']} and {result['cutting_revision']}.")
        return 0
    program = spec["wood_program"]
    report = check(program, spec["material"], include_parts=args.parts, appearance=spec.get("appearance"),
                   board_trim_mm=args.board_trim_mm)
    if report["ok"] and args.wood_action == "compile":
        from ..intelligence.designer import compile_for_wood

        source = compile_for_wood(args.name, spec, units=spec.get("units", program["units"]))
        job = parse(tomllib.loads(source))
        require(len(job.pieces) == report["piece_count"], "Compiled piece count differs from the draft.")
        if not args.json:
            print(source, end="")
            return 0
        report["toml"] = source
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    elif report["ok"]:
        spans = " × ".join(f"{n:g}" for n in report["size_mm"])
        print(f"{report['piece_count']} pieces, {spans} mm, {report['face_contacts']} face contacts.")
        for row in report["cuts"]:
            sizes = " × ".join(f"{n:g}" for n in row["size_mm"])
            print(f"  {row['qty']} at {sizes} mm")
        for row in report.get("parts", []):
            print(f"  {row['id']}  {row['min_mm']} to {row['max_mm']} mm")
        print(report["review"])
    else:
        for reason in report["issues"]:
            print(reason, file=sys.stderr)
    return 0 if report["ok"] else 1
