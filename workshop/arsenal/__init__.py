"""Curated personal hardware arsenal and AI-optimized search."""

import json
import tomllib
from collections import Counter
from pathlib import Path

from .. import core
from ..catalog import records as catalog_records
from . import index, intake, schema, store


def _read_structured_file(path: Path) -> dict:
    schema.require(path.is_file(), f"File not found: {path}")
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    return tomllib.loads(text)


def register(sub):
    root = sub.add_parser(
        "arsenal",
        help="curate, ingest, and search neat hardware and build patterns",
    )
    commands = root.add_subparsers(dest="operation", required=True)

    def cmd(name, help_text, *fields):
        p = commands.add_parser(name, help=help_text)
        for field in fields:
            p.add_argument(field)
        p.add_argument("--json", action="store_true", help="machine-readable output")
        return p

    p = cmd("search", "ranked offline search returning AI decision cards")
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--kind", choices=("all", "hardware", "pattern"), default="all")
    p.add_argument("--scope", choices=("all", "arsenal", "builtin"), default="all")
    p.add_argument("--category")
    p.add_argument("--verification", choices=(*schema.VERIFICATIONS, "pattern"))
    p.add_argument(
        "--cad-ready",
        action="store_true",
        help="only return datasheet or measured items",
    )
    p.add_argument(
        "--where",
        action="append",
        default=[],
        metavar="FILTER",
        help="numeric comparison, e.g. 'load_kg>=100'",
    )
    p.add_argument("--limit", type=int, default=20)

    cmd("show", "inspect full record, mount interface, links, and patterns", "id")

    p = cmd("rubrics", "inspect standardized categories, mount kinds, and intake rules")
    p.add_argument("category", nargs="?")

    cmd("check", "validate personal arsenal files, cross-links, and FTS5 index")

    p = cmd("ingest", "validate and commit a hardware/pattern TOML or JSON draft", "path")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="print the intake review card without writing to the workspace",
    )
    p.add_argument(
        "--update",
        action="store_true",
        help="allow replacing existing personal arsenal records with matching IDs",
    )

    p = cmd(
        "promote",
        "upgrade a personal item to datasheet or measured with confirmed specs",
        "id",
    )
    p.add_argument(
        "--verification",
        required=True,
        choices=("datasheet", "measured"),
    )
    p.add_argument(
        "--from",
        dest="spec_file",
        help="JSON or TOML file containing dimensions, properties, mount, evidence, or clear_missing",
    )

    p = cmd(
        "link",
        "attach a retailer/pack listing to an existing hardware item without duplicating it",
        "id",
    )
    p.add_argument("--retailer", required=True)
    p.add_argument("--url", required=True)
    p.add_argument("--sku")
    p.add_argument("--pack", type=int)
    p.add_argument("--note")


def check_workspace(root: Path) -> dict:
    hardware, patterns = store.load_workspace(root)
    builtin_items = catalog_records.builtin()
    known_hw = set(hardware) | set(builtin_items)
    warnings = []
    for pat in patterns.values():
        dangling = [u for u in pat.get("uses", []) if u not in known_hw]
        if dangling:
            warnings.append(
                f"Pattern {pat['id']} references unknown hardware IDs: {', '.join(dangling)}"
            )
    for item in hardware.values():
        for msg in schema.check_warnings(item):
            warnings.append(f"{item['id']}: {msg}")
    idx = index.refresh(root)
    return {
        "hardware_count": len(hardware),
        "pattern_count": len(patterns),
        "categories": dict(sorted(Counter(i["category"] for i in hardware.values()).items())),
        "verifications": dict(
            sorted(Counter(i["verification"] for i in hardware.values()).items())
        ),
        "warnings": warnings,
        "index": idx,
    }


def execute(args, root: Path) -> dict:
    op = args.operation
    if op == "search":
        return index.search(
            root,
            args.query,
            kind=args.kind,
            scope=args.scope,
            category=args.category,
            verification=args.verification,
            cad_ready=args.cad_ready,
            where=args.where,
            limit=args.limit,
        )
    if op == "show":
        return index.get_item(root, args.id)
    if op == "rubrics":
        return intake.template_for(args.category)
    if op == "check":
        return check_workspace(root)
    if op == "ingest":
        draft = _read_structured_file(Path(args.path))
        if args.dry_run:
            return {"dry_run": True, **intake.inspect_draft(draft, root)}
        return {"dry_run": False, **intake.commit_draft(draft, root, allow_update=args.update)}
    if op == "promote":
        patch = _read_structured_file(Path(args.spec_file)) if args.spec_file else {}
        updated = store.promote_hardware(
            root,
            args.id,
            verification=args.verification,
            dimensions=patch.get("dimensions"),
            properties=patch.get("properties"),
            mount=patch.get("mount"),
            clear_missing=patch.get("clear_missing"),
            evidence=patch.get("evidence"),
            notes=patch.get("notes"),
        )
        idx = index.refresh(root)
        return {"item": updated, "index": idx}
    if op == "link":
        listing = {"retailer": args.retailer, "url": args.url}
        if args.sku:
            listing["sku"] = args.sku
        if args.pack is not None:
            listing["pack_quantity"] = args.pack
        if args.note:
            listing["unit_note"] = args.note
        updated = store.attach_listing(
            root,
            args.id,
            listing,
            builtin_items=catalog_records.builtin(),
        )
        idx = index.refresh(root)
        return {"item": updated, "index": idx}
    raise ValueError(f"Unknown arsenal operation {op!r}")


def run(args) -> int:
    result = execute(args, core.data_root())
    if args.json:
        print(json.dumps({"ok": True, **result}, indent=2, ensure_ascii=False))
        return 0
    op = args.operation
    if op == "search":
        for card in result["items"]:
            specs = ", ".join(f"{k}={v}" for k, v in (card.get("headline_specs") or {}).items())
            print(
                f"{card['id']:<34} {card['category']:<10} {card['verification']:<10} {card['name']}"
            )
            if card.get("solves"):
                print(f"  solves: {card['solves']}")
            if specs:
                print(f"  specs:  {specs}")
        print(f"{result['returned']} of {result['count']} matches")
        return 0
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0
