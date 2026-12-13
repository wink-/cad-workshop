"""Reference library, local stock and cost planning."""

import json
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

from .. import core
from ..parts.catalog import require
from . import ledger, records
from .planner import plan


def register(sub):
    root = sub.add_parser(
        "catalog", help="look up parts, plan stock and track private quotes"
    )
    commands = root.add_subparsers(dest="operation", required=True)

    def cmd(name, help, *fields):
        p = commands.add_parser(name, help=help)
        for field in fields:
            p.add_argument(field)
        p.add_argument("--json", action="store_true", help="machine-readable output")
        return p

    p = cmd("search", "find text, supplier codes, dimensions and properties")
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--category", choices=records.CATEGORIES)
    p.add_argument(
        "--where",
        action="append",
        default=[],
        metavar="FILTER",
        help="numeric comparison, e.g. 'bore_mm>=8'",
    )
    p.add_argument(
        "--available", action="store_true", help="require a positive lot balance"
    )
    cmd("show", "item, suppliers, stock and dated offers", "id")
    cmd("check", "verify the reference data and private ledger")
    cmd("add", "import a TOML collection into this station only", "path")
    p = cmd("inventory", "current lots and their locations")
    p.add_argument("id", nargs="?")
    p.add_argument(
        "--all", action="store_true", help="include exhausted lots and movement history"
    )
    p = cmd("receive", "add a newly identified lot or measured offcut", "id", "lot")
    p.add_argument("--location", required=True)
    p.add_argument("--quantity", type=int, default=1)

    def sizes(p):
        p.add_argument(
            "--length-mm",
            type=float,
            help="usable length in mm (marks a receipt as an offcut)",
        )
        p.add_argument(
            "--width-mm", type=float, help="usable width in mm for sheet offcuts"
        )

    sizes(p)
    p = cmd("use", "record stock used from one lot", "lot")
    p.add_argument("--quantity", type=int, default=1)
    p.add_argument("--reason", required=True)
    p = cmd("quote", "record a dated pack price", "id")
    p.add_argument("--supplier", required=True)
    p.add_argument("--part-number", required=True)
    p.add_argument("--price", required=True, help="total price per pack, decimal")
    p.add_argument("--date", default=date.today().isoformat())
    p.add_argument("--currency", default="USD")
    p.add_argument("--pack", type=int, default=1)
    cmd("history", "all dated supplier prices", "id")
    cmd("mass", "estimate full-density mass of a checked CAD design", "name", "id")
    p = cmd("estimate", "check stock and price one quantity", "id")
    p.add_argument("--quantity", type=int, default=1)
    p.add_argument("--grain", action="store_true", help="keep length along grain")
    sizes(p)
    for price in (
        p,
        cmd("plan", "compare checked design requirements to stock", "name"),
    ):
        price.add_argument("--currency", default="USD")
        price.add_argument(
            "--as-of", help="include quotes up to this date, using today's stock"
        )
    cmd("report", "create a private offline HTML catalog and CSV files")
    cmd("backup", "save a private, portable inventory snapshot and its SHA-256")
    p = cmd("restore", "restore a trusted snapshot to an empty ledger", "path")
    p.add_argument("--sha256", required=True, help="digest printed at backup")


def sizes(a):
    return {
        k: getattr(a, k) for k in ("length_mm", "width_mm") if getattr(a, k) is not None
    }


def changes(a):
    op = a.operation
    if op == "add":
        rows = records.collection(core.read_toml(Path(a.path)))
        return [ledger.event(op, **records.validate(row)) for row in rows]
    if op == "receive":
        return [
            ledger.event(
                op,
                id=a.id,
                lot=a.lot,
                location=a.location,
                quantity=a.quantity,
                offcut=bool(sizes(a)),
                **sizes(a),
            )
        ]
    if op == "use":
        return [ledger.event(op, lot=a.lot, quantity=a.quantity, reason=a.reason)]
    if op == "quote":
        return [
            ledger.event(
                op,
                **{
                    k: getattr(a, k)
                    for k in (
                        "id",
                        "supplier",
                        "part_number",
                        "price",
                        "pack",
                        "currency",
                        "date",
                    )
                },
            )
        ]
    return []


def summary(state):
    return {
        "items": len(state.items),
        "categories": dict(
            sorted(Counter(i["category"] for i in state.items.values()).items())
        ),
        "supplier_codes": sum("part_number" in i for i in state.items.values()),
        "personal_items": len(state.personal),
        "active_lots": len(state.in_stock()),
        "quotes": len(state.prices),
        "catalog_sha256": records.digest(state.items),
        "journal_sha256": records.digest(state.events),
    }


def execute(a, root):
    from . import report

    refs = records.builtin()
    if a.command == "example":
        state, sample = report.example(refs)
        return {
            **summary(state),
            **report.write(root, state, sample),
            "example": True,
            "estimate": sample,
        }
    op = a.operation
    restore = ledger.read_snapshot(a.path, a.sha256) if op == "restore" else None
    actions = changes(a)
    state = ledger.load(
        root / ".cad" / "catalog.sqlite3", refs, actions, restore=restore
    )
    if op in ("restore", "check", "add"):
        return summary(state)
    if op in ("receive", "use"):
        return {"balance": state.lots[a.lot], "event": actions[0]}
    if op == "quote":
        return {"quote": actions[0]["data"]}
    if op == "backup":
        data, sha = ledger.snapshot_bytes(state)
        path = (
            root
            / "out"
            / datetime.now(UTC).strftime("catalog-snapshot-%Y%m%d-%H%M%S-%fZ.json")
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(data)
        return {"file": str(path), "sha256": sha, "events": len(state.events)}
    if op == "report":
        return {**summary(state), **report.write(root, state)}
    lots = state.in_stock()
    if op == "search":
        have = {lot["id"] for lot in lots}
        found = records.search(state.items, a.query, a.category, a.where)
        matches = [i for i in found if not a.available or i["id"] in have]
        return {"count": len(matches), "items": matches}
    if getattr(a, "id", None) is not None:
        item = records.get(state.items, a.id)
    if op == "inventory":
        selected = [
            r
            for r in state.lots.values()
            if (not a.id or r["id"] == a.id) and (a.all or r["quantity"])
        ]
        result = {"lots": selected}
        if a.all:
            keys = {r["lot"] for r in selected}
            result["movements"] = [
                e
                for e in state.events
                if e["action"] in ("receive", "use") and e["data"]["lot"] in keys
            ]
        return result
    if op in ("show", "history"):
        prices = sorted(
            (r for r in state.prices if r["id"] == a.id),
            key=lambda r: r["date"],
            reverse=True,
        )
        if op == "history":
            return {"id": a.id, "prices": prices}
        return {
            "item": item,
            "personal": a.id in state.personal,
            "lots": [r for r in lots if r["id"] == a.id],
            "prices": prices,
        }
    if op == "mass":
        from .material import mass

        return mass(a.name, item)
    if op == "plan":
        from .project import demand

        request = demand(a.name, state.items)
    else:
        require(
            item["category"] != "material",
            "Choose a purchasable item. Use catalog mass for material properties.",
        )
        request = {
            "lines": [
                dict(
                    id=a.id,
                    quantity=ledger.count(a.quantity),
                    reason="Requested quantity",
                    grain=a.grain,
                    **sizes(a),
                )
            ],
            "warnings": [item["notes"]],
        }
    result = plan(
        state.items,
        request.pop("lines"),
        lots,
        state.prices,
        currency=a.currency,
        as_of=a.as_of,
    )
    result["warnings"] = request.pop("warnings") + result["warnings"]
    return {
        **request,
        **result,
        "journal_sha256": records.digest(state.events),
        "catalog_sha256": records.digest(state.items),
    }


def run(a):
    result = execute(a, core.ROOT if a.command == "example" else core.data_root())
    op = getattr(a, "operation", None)
    if a.json:
        print(json.dumps({"ok": True, **result}, indent=2))
    elif op == "search":
        for i in result["items"]:
            print(f"{i['id']:<30} {i['category']:<12} {i['name']}")
        print(f"{result['count']} matches")
    elif op in ("estimate", "plan"):
        if "project" in result:
            print(result["project"], result["revision"])
        for row in result["lines"]:
            print(
                f"{row['id']}  need {row['quantity']}  from stock {row['available']}  short {row['shortage']}"
            )
            print("  " + row["reason"])
            for allocation in row["allocations"]:
                print(f"  {allocation['lot']} × {allocation['quantity']}")
        for buy in result["purchases"]:
            print(
                f"{buy['id']}  {buy['packs']} × {buy['supplier']} {buy['part_number']}  ({buy['pack']} per pack)  {buy['total']} {buy['currency']}  {buy['date']}"
            )
        if result["unpriced"] and not result["purchases"]:
            print(
                "No priced purchases. Missing quotes for", ", ".join(result["unpriced"])
            )
        else:
            print("Priced subtotal", result["currency"], result["subtotal"])
        for warning in result["warnings"]:
            print("•", warning)
    elif op == "report" or a.command == "example":
        print(result["file"])
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0
