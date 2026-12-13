"""Local, transactional station data. Read paths never create a file."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime

from .. import intent, machine
from ..parts.catalog import require
from ..review.records import regular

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


@contextmanager
def connect(*, write=False):
    file = path()
    directory = file.parent
    if write:
        directory.mkdir(mode=0o700, exist_ok=True)
    if directory.exists() or directory.is_symlink() or directory.is_junction():
        regular(directory, True)
    for suffix in ("", "-journal", "-wal", "-shm"):
        item = file.with_name(file.name + suffix)
        if item.exists() or item.is_symlink() or item.is_junction():
            regular(item)
    if not file.exists():
        if not write:
            yield None
            return
        file.touch(mode=0o600, exist_ok=False)
    uri = file.absolute().as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        names = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'"
            )
        }
        if write and not version and not names:
            for sql in TABLES.values():
                db.execute(sql)
            db.execute(f"PRAGMA user_version={SCHEMA}")
        else:
            require(
                version == SCHEMA and names == TABLES.keys(),
                "Unsupported capability store. Preserve it and check the workshop version.",
            )
        yield db
        if write:
            db.commit()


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
