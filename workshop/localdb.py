"""Small, private checkout databases with strict schemas and read-only inspection."""

import sqlite3
from contextlib import closing, contextmanager

from .parts.catalog import require
from .review.records import regular


@contextmanager
def connect(file, tables, schema, *, write=False):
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
        if write:
            db.execute("PRAGMA synchronous=NORMAL")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        names = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'"
            )
        }
        if write and not version and not names:
            for sql in tables.values():
                db.execute(sql)
            db.execute(f"PRAGMA user_version={schema}")
        else:
            require(
                version == schema and names == tables.keys(),
                "Unsupported local database. Preserve it and check the workshop version.",
            )
        yield db
        if write:
            db.commit()
