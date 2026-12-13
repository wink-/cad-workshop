"""Local, transactional station data. Read paths never create a file."""

import json
from datetime import UTC, datetime

from .. import intent, localdb, machine
from ..parts.catalog import require

SCHEMA = 1
TABLES = {
    "station": """CREATE TABLE station (
        id INTEGER PRIMARY KEY CHECK (id=1), updated TEXT NOT NULL,
        signature TEXT NOT NULL, inventory TEXT NOT NULL,
        capabilities TEXT NOT NULL, checks TEXT NOT NULL)""",
    "trials": """CREATE TABLE trials (
        digest TEXT PRIMARY KEY, signature TEXT NOT NULL, recorded TEXT NOT NULL,
        kind TEXT NOT NULL, backend TEXT NOT NULL, ok INTEGER NOT NULL,
        pairs INTEGER NOT NULL, requested INTEGER NOT NULL,
        preview_ms REAL, iteration_ms REAL, cpu_iteration_ms REAL,
        iteration_change_percent REAL, peak_ram_mib REAL, peak_vram_mib REAL)""",
    "events": """CREATE TABLE events (
        signature TEXT NOT NULL, recorded TEXT NOT NULL,
        operation TEXT NOT NULL, target TEXT NOT NULL, ok INTEGER NOT NULL)""",
}


def now():
    return datetime.now(UTC).isoformat(timespec="microseconds")


def timestamp(value):
    """Never pass through arbitrary text from a record."""
    parsed = datetime.fromisoformat(value)
    require(parsed.tzinfo is not None, "Missing time zone.")
    return parsed.astimezone(UTC).isoformat(timespec="microseconds")


def path():
    return machine.SETTINGS.with_name("capabilities.sqlite3")


def connect(*, write=False):
    return localdb.connect(path(), TABLES, SCHEMA, write=write)


def station(db):
    if db is None:
        return None
    row = db.execute("SELECT * FROM station WHERE id=1").fetchone()
    if not row:
        return None
    require(
        all(isinstance(row[k], str) for k in ("inventory", "capabilities", "checks")),
        "Invalid station record.",
    )
    return {
        "signature": row["signature"],
        "updated": timestamp(row["updated"]),
        **{
            k: intent.decode(row[k].encode())
            for k in ("inventory", "capabilities", "checks")
        },
    }


def save(db, signature, inventory, capabilities, checks):
    updated = now()
    db.execute(
        "INSERT OR REPLACE INTO station VALUES (1, ?, ?, ?, ?, ?)",
        (
            updated,
            signature,
            *(
                json.dumps(data, allow_nan=False)
                for data in (inventory, capabilities, checks)
            ),
        ),
    )
    return updated


def record(db, row):
    db.execute(
        """INSERT OR IGNORE INTO trials VALUES
        (:digest, :signature, :recorded, :kind, :backend, :ok, :pairs, :requested,
         :preview_ms, :iteration_ms, :cpu_iteration_ms, :iteration_change_percent,
         :peak_ram_mib, :peak_vram_mib)""",
        row,
    )


def event(db, signature, operation, target, ok):
    db.execute(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
        (signature, now(), operation, target, ok),
    )


def latest(db, signature, operation):
    if db is None:
        return {}
    rows = db.execute(
        """SELECT target, ok, recorded FROM events
           WHERE signature=? AND operation=? ORDER BY rowid""",
        (signature, operation),
    )
    return {r["target"]: (r["ok"] == 1, timestamp(r["recorded"])) for r in rows}
