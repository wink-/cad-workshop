"""Roll up lumber, panel and hardware purchases without mixing lengths and areas."""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from ..parts.catalog import require


def _hardware(rec, items, lines):
    seen = set()
    for row in rec.table("hardware.csv"):
        uid, kind = row["id"], row["kind"]
        require(
            uid and uid not in seen and kind.strip(),
            "Duplicate or missing hardware ID or kind",
        )
        seen.add(uid)
        require(row["piece"] in items, f"Hardware {uid} references an unknown piece")
        try:
            rate = Decimal(row["unit_cost"])
        except (InvalidOperation, TypeError) as exc:
            raise ValueError(f"Invalid hardware price for {uid}") from exc
        require(
            rate.is_finite() and 0 <= rate <= 1_000_000_000,
            f"Invalid hardware price for {uid}",
        )
        length = 0
        if row.get("length_mm"):
            try:
                length = Decimal(row["length_mm"])
            except (InvalidOperation, TypeError) as exc:
                raise ValueError(f"Invalid hardware length for {uid}") from exc
            require(length.is_finite() and length > 0, f"Invalid hardware length for {uid}")
        if row.get("mate"):
            require(row["mate"] in items and row["mate"] != row["piece"],
                    f"Hardware {uid} has an invalid receiving piece")
        diameter = row.get("diameter_mm", "")
        if diameter:
            kind += f" Ø{diameter} mm"
        if row.get("basis") == "proposed":
            kind += " (proposed)"
        if row.get("mate") and not length:
            kind += " (length unknown)"
        lines["hardware", kind, length, "", rate].append(uid)
    return len(seen)


def _summary(category):
    result = {
        key: category[key]
        for key in (
            "pieces",
            "stock_count",
            "unit",
            "gross",
            "used",
            "unused",
            "utilization_percent",
            "kerf_loss",
            "trim_loss",
            "offcuts",
            "estimated_cost",
            "stock_groups",
        )
    }
    if "rough_allowance" in category and category["unit"] == "m":
        result["rough_allowance"] = category["rough_allowance"]
    return result


def budget(rec, cfg, items, rows, boards, sheets):
    require(items, "A wood cut plan needs at least one board or panel")
    currency = cfg["currency"]
    lines = defaultdict(list)
    for row in rows:
        category = "sheet" if row["unit"] == "m2" else "board"
        lines[category, row["group"], row["x_mm"], row["y_mm"], row["cost"]].append(
            row["stock"]
        )
    hardware_count = _hardware(rec, items, lines)
    unpriced = {row["id"] for row in rec.table("hardware.csv")
                if row.get("mate") and not Decimal(row["unit_cost"])}
    if hardware_count:
        require(
            currency == rec.data["currency"],
            "Stock and project hardware currencies must match. No currency conversion is applied.",
        )
    shopping = [
        [
            "category",
            "group",
            "x_mm",
            "y_mm",
            "quantity",
            "unit_cost",
            "cost",
            "currency",
            "rate_source",
            "ids",
        ]
    ]
    costs = dict.fromkeys(("board", "sheet", "hardware"), Decimal(0))
    order = {"board": 0, "sheet": 1, "hardware": 2}
    for category, group, w, h, rate in sorted(
        lines, key=lambda line: (order[line[0]], *line[1:])
    ):
        ids = lines[category, group, w, h, rate]
        source = {
            "board": "board_per_m3",
            "sheet": "sheet_each",
            "hardware": "hardware.csv",
        }[category]
        if category != "hardware" and group in cfg["prices"]:
            source = "prices"
        if category == "hardware" and unpriced.intersection(ids):
            source = "unpriced"
        amount = (rate * len(ids)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        costs[category] += amount
        shopping.append(
            {
                "category": category,
                "group": group,
                "x_mm": w or "",
                "y_mm": h,
                "quantity": len(ids),
                "unit_cost": rate,
                "cost": amount,
                "currency": currency,
                "rate_source": source,
                "ids": " ".join(sorted(ids)),
            }
        )
    for key, summary in (("sheet", sheets), ("board", boards)):
        require(float(costs[key]) == summary["estimated_cost"], "Stock budget mismatch")
    report = {
        **rec.identity(),
        "format": "mixed",
        "pieces": len(items),
        "stock_count": len(rows),
        "hardware_count": hardware_count,
        "stock_groups": sorted(boards["stock_groups"] + sheets["stock_groups"]),
        "boards": _summary(boards),
        "sheets": _summary(sheets),
        "costs": {k: float(v) for k, v in costs.items()},
        "estimated_cost": float(sum(costs.values())),
        "currency": currency,
        "kerf_mm": cfg["kerf_mm"],
        "trim_mm": cfg["trim_mm"],
        "assumptions": "Default stock rates are examples. Hardware uses project unit prices. Verify local quotes, dimensions, grain, kerf and trim. Excludes labour, tax, delivery and unscheduled supplies.",
    }
    if unpriced:
        report["unpriced_hardware"] = len(unpriced)
        report["assumptions"] += f" {len(unpriced)} fasteners have no positive price and add nothing to the estimate."
    pending = [r for r in rec.data.get("connections", []) if r.get("count") == "unknown"]
    if pending:
        report["unquantified_connections"] = len(pending)
        report["assumptions"] += f" Fastener counts are missing for {len(pending)} joints and excluded from purchases."
    return shopping, report
