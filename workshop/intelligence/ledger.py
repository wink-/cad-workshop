"""Reserve before sending. A failed or interrupted attempt keeps its full allowance."""

import json
from uuid import uuid4

from .. import localdb, machine
from ..capabilities.store import now
from ..parts.catalog import require

TABLES = {
    "limits": """CREATE TABLE limits (
        provider TEXT PRIMARY KEY, ceiling INTEGER NOT NULL CHECK(ceiling>=0)
    ) STRICT""",
    "attempts": """CREATE TABLE attempts (
        id TEXT PRIMARY KEY, provider TEXT NOT NULL, model TEXT NOT NULL,
        scope TEXT NOT NULL, fingerprint TEXT NOT NULL, started TEXT NOT NULL,
        reserved INTEGER NOT NULL CHECK(reserved>=0), status TEXT NOT NULL,
        elapsed REAL, input_tokens INTEGER, output_tokens INTEGER,
        estimate INTEGER, response TEXT
    ) STRICT""",
}
PROVIDERS = ("measurements", "manual", "ollama", "gemini")


def connect(*, write=False):
    return localdb.connect(
        machine.SETTINGS.with_name("reviews.sqlite3"), TABLES, 1, write=write
    )


def _usage(db, provider):
    ceiling = 0
    totals = dict(
        attempts=0,
        completed=0,
        failed=0,
        pending=0,
        reserved_micro_usd=0,
        estimates=0,
        estimated_micro_usd=None,
        input_tokens=None,
        output_tokens=None,
    )
    if db is not None:
        row = db.execute(
            "SELECT ceiling FROM limits WHERE provider=?", (provider,)
        ).fetchone()
        ceiling = row[0] if row else 0
        totals = dict(
            db.execute(
                """SELECT COUNT(*) attempts, COUNT(*) FILTER(WHERE status='completed') completed,
            COUNT(*) FILTER(WHERE status='failed') failed,
            COUNT(*) FILTER(WHERE status='pending') pending,
            COALESCE(SUM(reserved),0) reserved_micro_usd, COUNT(estimate) estimates,
            SUM(estimate) estimated_micro_usd, SUM(input_tokens) input_tokens,
            SUM(output_tokens) output_tokens FROM attempts WHERE provider=?""",
                (provider,),
            ).fetchone()
        )
    return {
        "limit_micro_usd": ceiling,
        "remaining_micro_usd": max(0, ceiling - totals["reserved_micro_usd"]),
        **totals,
    }


def usage():
    with connect() as db:
        return {key: _usage(db, key) for key in PROVIDERS}


def budget(provider, amount):
    # Only one paid transport. Neither offline submissions nor localhost can spend.
    require(
        provider == "gemini" and type(amount) is int and 0 <= amount <= 10**12,
        "Choose a nonnegative Gemini ceiling up to 10^12 micro USD.",
    )
    with connect(write=True) as db:
        db.execute("INSERT OR REPLACE INTO limits VALUES (?,?)", (provider, amount))
        return _usage(db, provider)


def reserve(provider, model, scope, fingerprint, cost):
    require(
        provider in PROVIDERS
        and type(cost) is int
        and (
            (provider == "gemini" and scope == "drawing" and cost > 0)
            or (provider != "gemini" and cost == 0)
        ),
        "Invalid provider reservation.",
    )
    attempt = uuid4().hex
    with connect(write=True) as db:
        require(
            _usage(db, provider)["remaining_micro_usd"] >= cost,
            "Insufficient review budget. No request sent.",
        )
        db.execute(
            """INSERT INTO attempts(id,provider,model,scope,fingerprint,started,reserved,status)
                      VALUES(?,?,?,?,?,?,?,'pending')""",
            (attempt, provider, model, scope, fingerprint, now(), cost),
        )
    return attempt


def finish(attempt, elapsed, result=None, estimate=None):
    result = result or {}
    tokens = [result.get(k) for k in ("input_tokens", "output_tokens")]
    require(
        all(n is None or type(n) is int and 0 <= n <= 10**9 for n in tokens),
        "Invalid token count.",
    )
    data = result.get("response")
    with connect(write=True) as db:
        changed = db.execute(
            """UPDATE attempts SET status=?, elapsed=?, input_tokens=?, output_tokens=?,
            estimate=?, response=? WHERE id=? AND status='pending'""",
            (
                "completed" if data else "failed",
                elapsed,
                *tokens,
                estimate,
                json.dumps(data, allow_nan=False) if data else None,
                attempt,
            ),
        )
        require(
            changed.rowcount == 1, "Review receipt was already closed or is missing."
        )


def reports(scope, fingerprint):
    with connect() as db:
        if db is None:
            return False, 0, []
        exists = db.execute(
            "SELECT 1 FROM attempts WHERE scope=? AND status='completed' LIMIT 1",
            (scope,),
        ).fetchone()
        # Compare the most recent response from each distinct reviewer.
        rows = db.execute(
            """SELECT id,provider,model,started,response,elapsed FROM (
            SELECT *,ROW_NUMBER() OVER(PARTITION BY provider,model ORDER BY rowid DESC) AS n
            FROM attempts WHERE scope=? AND fingerprint=? AND status='completed')
            WHERE n=1 ORDER BY started DESC LIMIT 16""",
            (scope, fingerprint),
        ).fetchall()
        total = db.execute(
            "SELECT COUNT(*) FROM attempts WHERE scope=? AND fingerprint=?",
            (scope, fingerprint),
        ).fetchone()[0]
    return bool(exists), total, rows
