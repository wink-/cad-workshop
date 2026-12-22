"""Build standalone snapshots. Examples use synthetic balances, never a station database."""

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from . import ledger, records
from .planner import plan


def example(items):
    state = ledger.State(items)

    def post(action, **fields):
        state.apply(
            {"time": "2026-09-01T12:00:00+00:00", "action": action, "data": fields}
        )

    def receive(key, lot, count, place, **size):
        post(
            "receive",
            id=key,
            lot=lot,
            quantity=count,
            location=place,
            offcut=bool(size),
            **size,
        )

    def quote(key, code, day, pack, price):
        post(
            "quote",
            id=key,
            supplier="Example Supply",
            part_number=code,
            pack=pack,
            currency="USD",
            date=day,
            price=price,
        )

    receive("bearing-608", "bin-a4", 3, "Drawer A4")
    post("use", lot="bin-a4", quantity=1, reason="Example fixture")
    receive("bearing-625", "bin-a6", 5, "Drawer A6")
    receive("washer-m4", "bin-b1", 16, "Drawer B1")
    receive("spf-2x4-8ft", "rack-14", 1, "Rack 1", length_mm=720)
    receive(
        "birch-ply-18-4x8", "panel-05", 1, "Panel cart", length_mm=920, width_mm=440
    )
    receive("shelf-pin", "bin-c5", 8, "Drawer C5")
    for day, cost in [
        ("2026-01-10", "7.50"),
        ("2026-04-12", "8.00"),
        ("2026-08-07", "6.80"),
    ]:
        quote("bearing-608", "DEMO-608", day, 2, cost)
    quote("spf-2x4-8ft", "DEMO-SPF", "2026-05-17", 1, "4.95")
    quote("spf-2x4-8ft", "DEMO-SPF", "2026-08-07", 1, "5.25")
    quote("birch-ply-18-4x8", "DEMO-18", "2026-06-10", 1, "69.50")
    quote("shelf-pin", "DEMO-PIN", "2026-07-01", 20, "3.95")
    lines = [
        {"id": "bearing-608", "quantity": 6, "reason": "Six bearing positions"},
        {
            "id": "spf-2x4-8ft",
            "quantity": 2,
            "length_mm": 680,
            "reason": "Two rail blanks",
        },
        {
            "id": "birch-ply-18-4x8",
            "quantity": 1,
            "length_mm": 890,
            "width_mm": 420,
            "grain": True,
            "reason": "Panel blank",
        },
    ]
    return state, plan(items, lines, state.in_stock(), state.prices, as_of="2026-09-01")


def safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def table(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        for row in rows:
            writer.writerow([safe(row.get(k, "")) for k in header])


def write(root, state, sample=None, *, default_unit="mm"):
    now = datetime.now(UTC)
    output = root / "out"
    output.mkdir(parents=True, exist_ok=True)
    dest = output / now.strftime("catalog-%Y%m%d-%H%M%S-%fZ")
    items = sorted(state.items.values(), key=lambda i: (i["category"], i["id"]))
    data = {
        "items": items,
        "lots": state.in_stock(),
        "prices": sorted(state.prices, key=lambda p: p["date"], reverse=True),
        "listings": list(state.products().values()),
        "observations": state.observations,
        "personal": sorted(state.personal),
        "example": sample,
        "default_unit": default_unit if default_unit in ("in", "mm") else "mm",
        "generated": now.isoformat(timespec="seconds"),
    }
    template = Path(__file__).with_name("catalog.html").read_text(encoding="utf8")
    embedded = json.dumps(data, allow_nan=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    with TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp) / "catalog"
        stage.mkdir()
        (stage / "index.html").write_text(
            template.replace("__CATALOG_JSON__", embedded), encoding="utf8"
        )
        (stage / "catalog.json").write_text(
            json.dumps(data, indent=2) + "\n", encoding="utf8"
        )
        table(
            stage / "items.csv",
            [
                "id",
                "name",
                "category",
                "supplier",
                "part_number",
                "dimensions",
                "properties",
                "grain",
                "tags",
                "source",
                "notes",
            ],
            (
                {
                    **i,
                    "dimensions": json.dumps(i["dimensions"]),
                    "properties": json.dumps(i["properties"]),
                    "tags": " | ".join(i["tags"]),
                }
                for i in items
            ),
        )
        table(
            stage / "inventory.csv",
            ["id", "lot", "location", "quantity", "offcut", "length_mm", "width_mm"],
            data["lots"],
        )
        table(
            stage / "prices.csv",
            ["id", "date", "supplier", "part_number", "currency", "price", "pack",
             "bulk_min", "bulk_price"],
            data["prices"],
        )
        table(
            stage / "listings.csv",
            ["id", "supplier", "part_number", "model", "url", "availability",
             "availability_date", "model_date", "url_date"],
            data["listings"],
        )
        stage.rename(dest)
    return {"file": str(dest / "index.html"), "snapshot_sha256": records.digest(data)}
