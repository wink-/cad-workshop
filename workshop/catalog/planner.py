"""Read-only stock matching and date-aware whole-pack estimates."""

import math
import re
from collections import defaultdict, deque
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext


def _check(valid, message):
    if not valid:
        raise ValueError(message)


def _text(value, label):
    _check(isinstance(value, str) and value.strip(), f"Missing {label}")
    return value


def _day(value):
    try:
        _check(
            isinstance(value, str)
            and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value),
            "Expected date YYYY-MM-DD",
        )
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Use a valid calendar date in YYYY-MM-DD format") from exc


def _currency(value):
    _check(
        isinstance(value, str) and re.fullmatch("[A-Z]{3}", value),
        "Use a three-letter uppercase currency",
    )
    return value


def _count(value, label, minimum=1):
    _check(
        type(value) is int and value >= minimum,
        f"{label} must be an integer of at least {minimum}",
    )
    return value


def _mm(value, key):
    _check(
        type(value) in (float, int) and 0 < value <= 1e15 and math.isfinite(value),
        f"Use positive millimeters for {key}",
    )
    return value


def _flag(value, key):
    _check(type(value) is bool, f"{key} must be true or false")
    return value


def _item(items, row):
    _check(isinstance(row, dict), "Expected a catalog record")
    key = _text(row.get("id"), "item ID")
    item = items.get(key)
    _check(
        isinstance(item, dict) and item.get("id") == key,
        f"Unknown or inconsistent catalog ID {key}",
    )
    return item


def _fits(blank, request):
    length, width, _ = blank
    x, y, fixed = request
    # Only a numerical conversion tolerance. All cutting allowances belong
    # in the requested dimensions before the planner sees them.
    return (x <= length + 1e-7 and y <= width + 1e-7) or (
        not fixed and y <= length + 1e-7 and x <= width + 1e-7
    )


def _size(item, row, *, inventory=False):
    kind = _text(item.get("category"), "category")
    stock = kind in ("lumber", "sheet")
    sheet = kind == "sheet"
    offcut = inventory and _flag(row.get("offcut", False), "offcut")
    grain = _flag(row.get("grain", False), "grain")
    _check(not grain or sheet, "Grain orientation is for sheet stock")
    sized = stock and (not inventory or offcut)
    _check(
        ("length_mm" not in row or sized)
        and ("width_mm" not in row or (sheet and sized)),
        "Specify lengths only for lumber or sheets and widths only for sheets",
    )
    if not stock:
        _check(not offcut, "Only lumber and sheet stock can have offcuts")
        return (1, 1, True)
    dims = item.get("dimensions")
    _check(isinstance(dims, dict), "Missing stock dimensions")
    length = _mm(dims.get("length_mm"), "stock length")
    width = _mm(dims.get("width_mm"), "stock width") if sheet else 1
    fixed = (
        not sheet
        or _flag(item.get("grain", dims.get("grain", False)), "stock grain")
        or grain
    )
    requested = (
        _mm(row.get("length_mm", None if offcut else length), "length_mm"),
        _mm(row.get("width_mm", None if offcut and sheet else width), "width_mm"),
        fixed,
    )
    _check(
        _fits((length, width, fixed), requested),
        f"Dimensions do not fit {item['id']} stock with this grain orientation",
    )
    return requested


def _path(start, stock, ranked, outstanding, used):
    """Find an available request, rerouting earlier allocations if necessary.

    A smaller offcut may fit either of two requests while the next larger
    rectangle fits only one. Follow occupied slots back to their current lots
    to move the first allocation without losing any previously used stock.
    """
    queue = deque([start])
    parent = {start: None}
    seen = set()
    while queue:
        lot = queue.popleft()
        for need in ranked:
            if need in seen or not _fits(stock[lot], need):
                continue
            seen.add(need)
            if outstanding[need]:
                path = [(lot, need)]
                while parent[lot] is not None:
                    lot, need = parent[lot]
                    path.append((lot, need))
                return path
            for other in used[need]:
                if other not in parent:
                    parent[other] = (lot, need)
                    queue.append(other)
    return []


def _allocate(requests, inventory):
    # Group equivalent demand without expanding quantities into unit rows.
    outstanding = defaultdict(int)
    for need, row in requests:
        outstanding[need] += row["quantity"]
    ranked = sorted(outstanding, key=lambda s: (-s[0] * s[1], not s[2], -s[0], -s[1]))
    remaining = sum(outstanding.values())
    stock = {row["lot"]: size for size, row in inventory}
    used = defaultdict(dict)
    inventory.sort(
        key=lambda p: (not p[1].get("offcut", False), p[0][0] * p[0][1], p[1]["lot"])
    )
    for _, row in inventory:
        if not remaining:
            break
        free = row["quantity"]
        while free:
            path = _path(row["lot"], stock, ranked, outstanding, used)
            if not path:
                break
            vacancy = path[0][1]
            amount = min(free, outstanding[vacancy])
            for i in range(1, len(path)):
                amount = min(amount, used[path[i][1]][path[i - 1][0]])
            outstanding[vacancy] -= amount
            remaining -= amount
            free -= amount
            for i, (lot, need) in enumerate(path):
                slots = used[need]
                if i:
                    prior = path[i - 1][0]
                    slots[prior] -= amount
                    if not slots[prior]:
                        del slots[prior]
                slots[lot] = slots.get(lot, 0) + amount

    # Restore request order and show actual lot IDs, smallest offcut first.
    queues = defaultdict(deque)
    order = {row["lot"]: i for i, (_, row) in enumerate(inventory)}
    for need, counts in used.items():
        queues[need].extend(sorted(counts.items(), key=lambda p: order[p[0]]))
    for need, row in requests:
        shortage = row["quantity"]
        allocations = []
        while shortage and queues[need]:
            lot, count = queues[need].popleft()
            amount = min(shortage, count)
            allocations.append({"lot": lot, "quantity": amount})
            shortage -= amount
            if count > amount:
                queues[need].appendleft((lot, count - amount))
        row.update(
            allocations=allocations,
            available=row["quantity"] - shortage,
            shortage=shortage,
        )
    return remaining


def _quotes(items, prices, currency, cutoff):
    """Last observed price and pack size per supplier SKU in the chosen currency."""
    latest = {}
    quoted_days = set()
    for row in prices:
        _item(items, row)
        day = _day(row.get("date"))
        code = _currency(row.get("currency"))
        vendor = _text(row.get("supplier"), "supplier")
        sku = _text(row.get("part_number"), "part number")
        pack = _count(row.get("pack"), "pack")
        price = row.get("price")
        _check(
            isinstance(price, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", price),
            "Price must be a nonnegative decimal string per pack",
        )
        if code != currency or day > cutoff:
            continue
        key = row["id"], vendor.casefold(), sku.casefold()
        _check(
            (key, day) not in quoted_days,
            "Conflicting prices for one supplier part on the same day",
        )
        quoted_days.add((key, day))
        if key not in latest or day > latest[key][2]:
            latest[key] = vendor, sku, day, pack, price, row
    by_id = defaultdict(list)
    for (item, _, _), offer in latest.items():
        by_id[item].append(offer)
    return by_id


def _buy(item, shortage, quotes, currency):
    choices = []
    for vendor, sku, day, pack, price, row in quotes:
        packs = (shortage + pack - 1) // pack
        if "bulk_min" in row and packs >= row["bulk_min"]:
            price = row["bulk_price"]
        quantity = packs * pack
        subtotal = (Decimal(price) * packs).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        rank = (subtotal, quantity, -day.toordinal(), vendor, sku)
        choices.append(
            (
                rank,
                {
                    "id": item,
                    "shortage": shortage,
                    "supplier": vendor,
                    "part_number": sku,
                    "date": day.isoformat(),
                    "pack": pack,
                    "packs": packs,
                    "quantity": quantity,
                    "surplus": quantity - shortage,
                    "currency": currency,
                    "price": price,
                    "total": str(subtotal),
                },
            )
        )
    return min(choices, key=lambda c: c[0])[1]


def plan(
    items: dict[str, dict],
    lines: list[dict],
    lots: list[dict],
    prices: list[dict],
    *,
    currency: str = "USD",
    as_of: str | None = None,
) -> dict:
    """Plan against a snapshot. Never mutate the input catalog or reserve stock."""
    _check(
        isinstance(items, dict)
        and all(isinstance(rows, list) for rows in (lines, lots, prices)),
        "Expected items by ID and lists of demand, inventory and prices",
    )
    cutoff = _day(as_of) if as_of is not None else date.today()
    offers = _quotes(items, prices, _currency(currency), cutoff)
    demand = defaultdict(list)
    result = []
    for line in lines:
        item = _item(items, line)
        _count(line.get("quantity"), "quantity")
        _text(line.get("reason"), "reason")
        row = dict(line)
        result.append(row)
        demand[item["id"]].append((_size(item, line), row))
    inventory = defaultdict(list)
    names = set()
    for lot in lots:
        item = _item(items, lot)
        name = _text(lot.get("lot"), "lot")
        _check(name not in names, f"Duplicate inventory lot {name}")
        names.add(name)
        _count(lot.get("quantity"), "inventory quantity", 0)
        inventory[item["id"]].append((_size(item, lot, inventory=True), lot))

    warnings = [
        "This estimate uses current balances and makes no reservations. The cutoff applies to prices and retailer checks.",
        "Each priced shortage uses one supplier part number. Verify prices and availability. Freight, tax and labor are excluded.",
    ]
    if any(items[key]["category"] in ("lumber", "sheet") for key in demand):
        warnings.append(
            "One eligible blank per requested piece. Include kerf and trim in the request. Confirm dimensions, grain and condition before cutting."
        )
    unpriced = []
    purchases = []
    subtotal = Decimal("0.00")
    # Include enough decimal places for multiplication before rounding to cents.
    with localcontext() as context:
        context.prec = max(
            28,
            max((len(p["price"]) for p in prices), default=0)
            + len(str(sum(line["quantity"] for line in lines)))
            + 4,
        )
        for key, requests in demand.items():
            missing = _allocate(requests, inventory[key])
            if missing and offers[key]:
                purchase = _buy(key, missing, offers[key], currency)
                purchases.append(purchase)
                subtotal += Decimal(purchase["total"])
            elif missing:
                unpriced.append(key)
    if unpriced:
        warnings.append(
            f"Partial subtotal. No eligible {currency} quote for "
            + ", ".join(unpriced)
            + "."
        )
    return {
        "lines": result,
        "purchases": purchases,
        "currency": currency,
        "as_of": cutoff.isoformat(),
        "subtotal": str(subtotal),
        "unpriced": unpriced,
        "warnings": warnings,
    }
