"""Reference library, local stock and cost planning."""

import json
import math
from collections import Counter
from datetime import UTC, date, datetime
from fractions import Fraction
from pathlib import Path

from .. import core, settings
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

    def add_units(p):
        p.add_argument(
            "--units",
            choices=("in", "mm"),
            default=None,
            help="display units for text output (defaults to station display_units)",
        )

    p = cmd("search", "find text, supplier codes, dimensions and properties")
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--category", choices=records.CATEGORIES)
    p.add_argument(
        "--where",
        action="append",
        default=[],
        metavar="FILTER",
        help="numeric comparison, e.g. 'bore_mm>=8', 'width_in=3-1/2', 'length_ft>=6'",
    )
    p.add_argument(
        "--available", action="store_true", help="require a positive lot balance"
    )
    add_units(p)
    p = cmd("show", "item, suppliers, stock and dated offers", "id")
    add_units(p)
    cmd("check", "verify the reference data and private ledger")
    cmd("add", "import a TOML collection into this station only", "path")
    p = cmd("inventory", "current lots and their locations")
    p.add_argument("id", nargs="?")
    p.add_argument(
        "--all", action="store_true", help="include exhausted lots and movement history"
    )
    add_units(p)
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
        p.add_argument(
            "--length-in",
            help="usable length in inches, e.g. 36 or 36-1/2 (converted at 25.4 mm/in)",
        )
        p.add_argument(
            "--width-in",
            help="usable width in inches for sheet offcuts, e.g. 24 or 18-1/2",
        )

    sizes(p)
    p = cmd("use", "record stock used from one lot", "lot")
    p.add_argument("--quantity", type=int, default=1)
    p.add_argument("--reason", required=True)
    p = cmd("quote", "record a dated pack price", "id")
    p.add_argument("--price", required=True, help="total price per pack, decimal")
    listing = cmd("listing", "record a product link or availability check", "id")
    for parser in (p, listing):
        parser.add_argument("--supplier", required=True)
        parser.add_argument("--part-number", required=True)
        parser.add_argument("--date", default=date.today().isoformat())
        parser.add_argument("--url")
        parser.add_argument("--model")
        parser.add_argument("--availability", choices=("available", "unavailable", "unknown"))
    cmd("listings", "latest retailer products and prices").add_argument("id", nargs="?")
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
        price.add_argument("--supplier", help="restrict estimates to one retailer")
        price.add_argument(
            "--as-of", help="include quotes up to this date, using today's stock"
        )
        add_units(price)
    cmd("report", "create a private offline HTML catalog and CSV files")
    cmd("backup", "save a private, portable inventory snapshot and its SHA-256")
    p = cmd("restore", "restore a trusted snapshot to an empty ledger", "path")
    p.add_argument("--sha256", required=True, help="digest printed at backup")


def sizes(a):
    out = {}
    for axis in ("length", "width"):
        mm_val = getattr(a, f"{axis}_mm", None)
        in_raw = getattr(a, f"{axis}_in", None)
        require(
            not (mm_val is not None and in_raw is not None),
            f"Specify either --{axis}-mm or --{axis}-in, not both",
        )
        if mm_val is not None:
            out[f"{axis}_mm"] = mm_val
        elif in_raw is not None:
            inches = (
                records.parse_positive_number(in_raw, f"--{axis}-in")
                if isinstance(in_raw, str)
                else float(in_raw)
            )
            require(
                math.isfinite(inches) and inches > 0,
                f"Invalid --{axis}-in",
            )
            out[f"{axis}_mm"] = round(inches * records.INCH_MM, 6)
    return out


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
    if op in ("quote", "listing"):
        common = dict(id=a.id, supplier=a.supplier, part_number=a.part_number, date=a.date)
        details = {k: vars(a)[k] for k in ("url", "model", "availability") if vars(a)[k] is not None}
        events = []
        if op == "quote":
            events.append(ledger.event(op, **common, price=a.price, pack=a.pack, currency=a.currency))
        if details or op == "listing":
            events.append(ledger.event("listing", **common, **details))
        return events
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
        "listings": len(state.products()),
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
        out = {"quote": actions[0]["data"]}
        if len(actions) > 1:
            out["listing"] = state.products()[ledger.product_key(actions[0]["data"])]
        return out
    if op == "listing":
        return {"listing": state.products()[ledger.product_key(actions[0]["data"])]}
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
        unit = settings.load(root).get("units.display_units", "mm")
        return {**summary(state), **report.write(root, state, default_unit=unit)}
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
    if op in ("show", "history", "listings"):
        products = [p for p in state.products().values() if not a.id or p["id"] == a.id]
        if op == "listings":
            return {"listings": products}
        prices = sorted(
            (r for r in state.prices if r["id"] == a.id),
            key=lambda r: r["date"],
            reverse=True,
        )
        if op == "history":
            return {"id": a.id, "prices": prices, "observations": sorted(
                (r for r in state.observations if r["id"] == a.id),
                key=lambda r: r["date"], reverse=True)}
        return {
            "item": item,
            "listings": products,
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
    result = estimate(state, request.pop("lines"), a.currency, a.as_of, a.supplier)
    result["warnings"] = request.pop("warnings") + result["warnings"]
    return {
        **request,
        **result,
        "journal_sha256": records.digest(state.events),
        "catalog_sha256": records.digest(state.items),
    }


def estimate(state, lines, currency, as_of=None, supplier=None):
    if supplier is not None:
        records.text(supplier, "supplier", 120)
    cutoff = as_of or date.today().isoformat()
    products = {
        key: p for key, p in state.products(cutoff).items()
        if supplier is None or key[0] == supplier.casefold()
    }
    eligible = [p for p in products.values() if p["availability"] != "unavailable"]
    result = plan(
        state.items,
        lines,
        state.in_stock(),
        [q for p in eligible for q in p["latest_prices"].values()],
        currency=currency,
        as_of=cutoff,
    )
    if supplier is not None:
        result["supplier"] = supplier
        result["warnings"].append(
            f"Restricted to supplier {supplier} (no matching listings recorded)."
            if not products
            else f"Restricted to supplier {supplier}."
        )
    for purchase in result["purchases"]:
        product = products[ledger.product_key(purchase)]
        for field in ("availability", "availability_date", "url", "model"):
            if field in product:
                purchase[field] = product[field]
    needed = {line["id"] for line in result["lines"] if line["shortage"]}
    result["listings"] = [p for p in products.values() if p["id"] in needed]
    return result


def _format_inches(mm_value: float) -> str:
    inches = mm_value / records.INCH_MM
    frac = Fraction(inches).limit_denominator(32)
    if math.isclose(float(frac), inches, abs_tol=1e-4, rel_tol=0):
        whole, rem = divmod(frac.numerator, frac.denominator)
        if rem == 0:
            return f"{whole} in"
        if whole == 0:
            return f"{rem}/{frac.denominator} in"
        return f"{whole}-{rem}/{frac.denominator} in"
    return f"{inches:.4f}".rstrip("0").rstrip(".") + " in"


def _format_length(mm_value: float, unit: str) -> str:
    if unit == "in":
        return _format_inches(mm_value)
    return f"{mm_value:g} mm"


def _stock_summary(item: dict, unit: str) -> str:
    dims = item.get("dimensions", {})
    if item.get("category") in records.STOCK and {
        "length_mm",
        "width_mm",
        "thickness_mm",
    } <= dims.keys():
        parts = [
            _format_length(dims["length_mm"], unit),
            _format_length(dims["width_mm"], unit),
            _format_length(dims["thickness_mm"], unit),
        ]
        # Strip repeated trailing unit for compact "L × W × T unit" display
        suffix = f" {unit}"
        compact = [p.removesuffix(suffix) for p in parts]
        return f"{' × '.join(compact)} {unit}"
    return ""


def _resolve_display_unit(a, root) -> str:
    explicit = getattr(a, "units", None)
    if explicit in ("in", "mm"):
        return explicit
    try:
        configured = settings.load(root).get("units.display_units", "mm")
        return configured if configured in ("in", "mm") else "mm"
    except Exception:
        return "mm"


def run(a):
    root = core.ROOT if a.command == "example" else core.data_root()
    result = execute(a, root)
    op = getattr(a, "operation", None)
    unit = _resolve_display_unit(a, root)
    if a.json:
        print(json.dumps({"ok": True, **result}, indent=2))
    elif op == "search":
        for i in result["items"]:
            dims = _stock_summary(i, unit)
            suffix = f"  [{dims}]" if dims else ""
            print(f"{i['id']:<30} {i['category']:<12} {i['name']}{suffix}")
        print(f"{result['count']} matches")
    elif op == "show":
        item = result["item"]
        print(f"{item['id']}  ({item['category']})")
        print(f"  Name:   {item['name']}")
        if item.get("supplier") or item.get("part_number"):
            print(
                f"  Part:   {item.get('supplier', '')} {item.get('part_number', '')}".rstrip()
            )
        if item.get("tags"):
            print(f"  Tags:   {', '.join(item['tags'])}")
        if "grain" in item:
            print(f"  Grain:  {'along length' if item['grain'] else 'none'}")
        if item.get("dimensions"):
            print(f"  Dimensions ({unit}):")
            for k, v in item["dimensions"].items():
                label = k[:-3] if k.endswith("_mm") else k
                if unit == "in" and k.endswith("_mm"):
                    print(f"    {label:<18} {_format_inches(v)}  ({v:g} mm)")
                else:
                    print(f"    {label:<18} {v:g} mm")
        if item.get("properties"):
            print("  Properties:")
            for k, v in item["properties"].items():
                print(f"    {k:<18} {v:g}")
        print(f"  Source: {item['source']}")
        print(f"  Notes:  {item['notes']}")
        if result["lots"]:
            print("  On hand:")
            for lot in result["lots"]:
                size = ""
                if lot.get("offcut"):
                    parts = [_format_length(lot["length_mm"], unit)]
                    if lot.get("width_mm"):
                        parts.append(_format_length(lot["width_mm"], unit))
                    size = f"  (offcut {' × '.join(parts)})"
                print(
                    f"    {lot['lot']}  ×{lot['quantity']}  @ {lot['location']}{size}"
                )
        if result["listings"]:
            print("  Listings:")
            for product in result["listings"]:
                detail = "  ".join(
                    p
                    for p in (
                        product.get("model"),
                        product["availability"],
                        product.get("availability_date"),
                        product.get("url"),
                    )
                    if p
                )
                print(f"    {product['supplier']} {product['part_number']}: {detail}")
        if result["prices"]:
            print("  Quotes:")
            for p in result["prices"]:
                print(
                    f"    {p['date']}  {p['supplier']} {p['part_number']}  {p['price']} {p['currency']} / {p['pack']}"
                )
    elif op == "inventory":
        if not result["lots"]:
            print("No matching stock lots.")
        for lot in result["lots"]:
            size = ""
            if lot.get("offcut"):
                parts = [_format_length(lot["length_mm"], unit)]
                if lot.get("width_mm"):
                    parts.append(_format_length(lot["width_mm"], unit))
                size = f"  offcut {' × '.join(parts)}"
            print(
                f"{lot['lot']:<18} {lot['id']:<28} ×{lot['quantity']:<4} {lot['location']}{size}"
            )
    elif op in ("estimate", "plan"):
        if "project" in result:
            print(result["project"], result["revision"])
        for row in result["lines"]:
            blank = ""
            if unit == "in" and row.get("length_mm"):
                dims = [_format_inches(row["length_mm"])]
                if row.get("width_mm"):
                    dims.append(_format_inches(row["width_mm"]))
                blank = f"  [{' × '.join(dims)}]"
            print(
                f"{row['id']}  need {row['quantity']}  from stock {row['available']}  short {row['shortage']}{blank}"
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
