"""Private, append-only stock and price journal. No private state needed to read the library."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from ..parts.catalog import require
from . import records as rec


def count(value):
    require(
        type(value) is int and 0 < value <= 1_000_000,
        "Expected 1 to 1000000 whole units",
    )
    return value


def iso_date(value):
    rec.text(value, "date", 10)
    require(date.fromisoformat(value).isoformat() == value, "Use YYYY-MM-DD")
    return value


def product_key(row):
    return row["supplier"].casefold(), row["part_number"].casefold()


def listing(row, *, observation=False):
    common = "id supplier part_number date"
    if observation:
        rec.fields(row, common, "url model availability")
    else:
        rec.fields(row, common + " currency pack price", "bulk_price bulk_min")
    rec.text(row["supplier"], "supplier", 120)
    rec.text(row["part_number"], "part number", 120)
    iso_date(row["date"])
    if observation:
        require(len(row) > 4, "Supply a URL, model or availability")
        if "url" in row:
            url = rec.text(row["url"], "product URL", 2048)
            parts = urlsplit(url)
            require(
                parts.scheme == "https" and parts.hostname and parts.username is None
                and "\\" not in url and not any(c.isspace() for c in url)
                and parts.port in (None, 443),
                "Expected an HTTPS product URL without credentials",
            )
        if "model" in row:
            rec.text(row["model"], "model", 120)
        if "availability" in row:
            require(row["availability"] in ("available", "unavailable", "unknown"),
                    "Invalid availability")
        return
    require(
        re.fullmatch(r"[A-Z]{3}", rec.text(row["currency"], "currency", 3)),
        "Use a three-letter currency code",
    )
    count(row["pack"])
    price = rec.text(row["price"], "pack price", 14)
    require(
        re.fullmatch(r"(0|[1-9]\d{0,8})(\.\d{1,2})?", price, re.ASCII)
        and Decimal(price) > 0,
        "Positive pack price required, up to two decimal places",
    )
    if "bulk_price" in row or "bulk_min" in row:
        count(row.get("bulk_min"))
        bulk = rec.text(row.get("bulk_price"), "bulk pack price", 14)
        require(re.fullmatch(r"(0|[1-9]\d{0,8})(\.\d{1,2})?", bulk, re.ASCII)
                and 0 < Decimal(bulk) < Decimal(price), "Invalid bulk pack price")


def stock(row, item):
    rec.fields(row, "id lot location quantity offcut", "length_mm width_mm")
    rec.text(row["location"], "location", 120)
    rec.slug(row["lot"], "lot ID")
    count(row["quantity"])
    cat = item["category"]
    require(
        cat != "material",
        "Material properties have no countable unit. Receive a specific stock item.",
    )
    require(type(row["offcut"]) is bool, "Invalid offcut flag")
    keys = {"length_mm", "width_mm"} & row.keys()
    if not row["offcut"]:
        require(not keys, "Specify lengths only for offcuts")
        return
    expected = {"length_mm", "width_mm"} if cat == "sheet" else {"length_mm"}
    require(
        cat in rec.STOCK and keys == expected,
        "Offcuts need lumber length or sheet length and width in mm",
    )
    for k in keys:
        rec.numeric(row[k], k, item["dimensions"][k])


class State:
    def __init__(self, items):
        self.items = dict(items)
        self.personal = set()
        self.lots = {}
        self.prices = []
        self.observations = []
        self.events = []
        self._quotes = set()
        self._owners = {
            (i["supplier"].casefold(), i["part_number"].casefold()): key
            for key, i in self.items.items()
            if "supplier" in i
        }

    def apply(self, event):
        rec.fields(event, "time action data")
        when = datetime.fromisoformat(rec.text(event["time"], "timestamp", 40))
        require(when.tzinfo is not None, "Missing timestamp zone")
        kind, row = event["action"], event["data"]
        require(isinstance(row, dict), "Invalid journal data")
        if kind == "add":
            rec.insert(self.items, row)
            if "supplier" in row:
                code = row["supplier"].casefold(), row["part_number"].casefold()
                require(code not in self._owners, "Conflicting supplier code")
                self._owners[code] = row["id"]
            self.personal.add(row["id"])
        elif kind == "use":
            rec.fields(row, "lot quantity reason")
            lot = rec.slug(row["lot"], "lot ID")
            rec.text(row["reason"], "reason", 250)
            require(lot in self.lots, f"Unknown lot {lot}")
            require(
                count(row["quantity"]) <= self.lots[lot]["quantity"],
                "Insufficient stock",
            )
            self.lots[lot]["quantity"] -= row["quantity"]
        elif kind in ("receive", "quote", "listing"):
            item = rec.get(self.items, row.get("id"))
            if kind == "receive":
                stock(row, item)
                require(row["lot"] not in self.lots, f"Duplicate lot {row['lot']}")
                self.lots[row["lot"]] = dict(row)
            else:
                listing(row, observation=kind == "listing")
                require(
                    item["category"] != "material",
                    "Quote a specific stock item, not a material property",
                )
                code = product_key(row)
                owner = self._owners.setdefault(code, item["id"])
                require(
                    owner == item["id"],
                    "Supplier code already identifies a different item",
                )
                if kind == "listing":
                    self.observations.append(row)
                else:
                    key = (*code, row["currency"], row["date"])
                    require(
                        key not in self._quotes,
                        "Already quoted for this supplier code, currency and day",
                    )
                    self._quotes.add(key)
                    self.prices.append(row)
        else:
            raise ValueError("Unknown journal action")
        self.events.append(event)

    def products(self, cutoff="9999-12-31"):
        """Project legacy quotes and partial updates without rewriting the journal."""
        products = {}
        for row in sorted((*self.prices, *self.observations), key=lambda r: r["date"]):
            if row["date"] > cutoff:
                break
            product = products.setdefault(product_key(row), {
                "id": row["id"], "supplier": row["supplier"],
                "part_number": row["part_number"], "availability": "unknown",
                "latest_prices": {},
            })
            if "price" in row:
                product["latest_prices"][row["currency"]] = row
            for field in ("url", "model", "availability"):
                if field in row:
                    product[field] = row[field]
                    product[field + "_date"] = row["date"]
        return products

    def snapshot(self):
        return {"schema": 1, "events": self.events, "references": self.references()}

    def references(self):
        # Bind local lots and price history to the geometry they actually refer to.
        keys = {x["id"] for x in (*self.lots.values(), *self.prices, *self.observations)}
        return {
            k: rec.digest(
                {
                    n: self.items[k].get(n)
                    for n in (
                        "id",
                        "category",
                        "dimensions",
                        "grain",
                        "supplier",
                        "part_number",
                    )
                }
            )
            for k in sorted(keys)
        }

    def in_stock(self):
        return [lot for lot in self.lots.values() if lot["quantity"]]


def event(action, **data):
    return {"action": action, "time": datetime.now(UTC).isoformat(), "data": data}


def no_duplicate(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "Duplicate JSON field")
    return value


def decode(data):
    try:
        return json.loads(data, object_pairs_hook=no_duplicate)
    except RecursionError as exc:
        raise ValueError("Snapshot too deeply nested") from exc


def load(db, items, events=(), *, restore=None):
    """Serialise writers before reading balances. Validate the entire batch before commit."""
    db = Path(db)
    require(not db.is_symlink(), "Do not use a link as a local catalog database")
    state = State(items)
    writing = bool(events) or restore is not None
    if not db.exists() and not writing:
        return state
    db.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(db, timeout=10)) as con, con:
            con.execute("PRAGMA trusted_schema = OFF")
            con.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                require(
                    not con.execute("SELECT name FROM sqlite_master").fetchone(),
                    "Not a workshop catalog",
                )
                if not writing:
                    return state
                con.execute(
                    "CREATE TABLE journal (seq INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
                )
                con.execute(
                    "CREATE TABLE refs (id TEXT PRIMARY KEY, digest TEXT NOT NULL)"
                )
                con.execute("PRAGMA user_version = 1")
            else:
                require(version == 1, "Unrecognized local database version")
            for (payload,) in con.execute("SELECT payload FROM journal ORDER BY seq"):
                state.apply(decode(payload))
            previous = dict(con.execute("SELECT id,digest FROM refs"))
            require(
                previous == state.references(),
                "Stored dimensions or identifiers changed. Review catalog references.",
            )
            if restore is not None:
                require(
                    not state.events and not events,
                    "Restore requires an empty station catalog",
                )
                rec.fields(restore, "schema events references")
                require(
                    type(restore["schema"]) is int
                    and restore["schema"] == 1
                    and isinstance(restore["events"], list),
                    "Expected a schema 1 catalog snapshot",
                )
                events = restore["events"]
            for action in events:
                state.apply(action)
            if writing:
                refs = state.references()
                if restore is not None:
                    require(
                        refs == restore["references"],
                        "Incompatible snapshot references",
                    )
                con.executemany(
                    "INSERT INTO journal(payload) VALUES (?)",
                    [(json.dumps(e, allow_nan=False),) for e in events],
                )
                con.executemany(
                    "INSERT INTO refs VALUES (?,?)",
                    [(k, v) for k, v in refs.items() if k not in previous],
                )
        return state
    except sqlite3.Error as exc:
        raise ValueError(f"Local catalog database: {exc}") from exc


def snapshot_bytes(state):
    data = (
        json.dumps(state.snapshot(), indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode()
    require(len(data) <= 64_000_000, "Catalog snapshot exceeds 64 MB")
    return data, hashlib.sha256(data).hexdigest()


def read_snapshot(path, sha256):
    with Path(path).open("rb") as f:
        data = f.read(64_000_001)
    require(
        len(data) <= 64_000_000 and hashlib.sha256(data).hexdigest() == sha256,
        "Snapshot size or SHA-256 mismatch",
    )
    result = decode(data)
    require(isinstance(result, dict), "Invalid snapshot")
    return result
