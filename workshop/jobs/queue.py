"""Queue records live in one checkout. Bind each attempt to its original workspace."""

import json
import os
import re
from uuid import uuid4

from .. import core, intent, localdb, machine, simulation
from ..capabilities.store import now, timestamp
from ..lab.stock import BACKENDS
from ..parts.catalog import require

TASKS = ("build", "render", "simulation")
PENDING = ("queued", "blocked")
STATES = (*PENDING, "running", "succeeded", "failed", "cancelled", "interrupted")
RETRYABLE = ("failed", "cancelled", "interrupted")
LIMITS = ("ram_mib", "vram_mib", "disk_mib")
TABLES = {
    "jobs": """CREATE TABLE jobs (
        id TEXT PRIMARY KEY, workspace TEXT NOT NULL, project TEXT NOT NULL,
        spec TEXT NOT NULL, inputs TEXT NOT NULL, fingerprint TEXT NOT NULL,
        created TEXT NOT NULL, updated TEXT NOT NULL, retry_of TEXT,
        status TEXT NOT NULL, reason TEXT, renderer TEXT, receipt TEXT, elapsed_s REAL,
        worker INTEGER, birth REAL
    )""",
    "dispatcher": """CREATE TABLE dispatcher (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), token TEXT NOT NULL,
        workspace TEXT NOT NULL, pid INTEGER NOT NULL, birth REAL NOT NULL
    )""",
}
REASONS = {
    "wait": "Insufficient resources. Run jobs plan before trying again.",
    "check": "Review the machine checks with jobs plan before trying again.",
    "stale": "Inputs changed. Inspect the project and queue a new job.",
    "failed": "The workflow failed. Inspect the project and verify the original inputs before retrying.",
    "interrupted": "No completion receipt. Inspect existing outputs before an explicit retry.",
    "workspace": "The active workspace changed. Restore it before retrying.",
    "cancelled": "Cancelled before starting.",
}


def connect(*, write=False):
    return localdb.connect(
        machine.SETTINGS.with_name("jobs.sqlite3"), TABLES, 1, write=write
    )


def workspace():
    # Do not store the absolute location or allow a switched workspace to rebind names.
    path = core.data_root().resolve()
    stat = path.stat()
    return intent.digest([os.path.normcase(str(path)), stat.st_dev, stat.st_ino])


def validate(spec):
    require(
        isinstance(spec, dict)
        and spec.keys() == {"task", "project", "study", "native", "cpu", *LIMITS}
        and isinstance(spec["project"], str)
        and spec["task"] in TASKS
        and type(spec["native"]) is bool
        and type(spec["cpu"]) is bool,
        "Invalid job specification.",
    )
    core.valid_name(spec["project"])
    for field in LIMITS:
        n = spec[field]
        require(
            n is None or type(n) is int and 1 <= n < 2**31,
            "Use positive whole MiB per job.",
        )
    if spec["task"] == "simulation":
        require(
            isinstance(spec["study"], str) and spec["study"] in simulation.STUDIES,
            "Choose an explicit simulation --study.",
        )
    else:
        require(
            spec["study"] is None and not spec["native"],
            "Study options require simulation.",
        )
    require(
        not spec["cpu"] or spec["task"] == "render", "Only render jobs accept --cpu."
    )
    require(
        spec["vram_mib"] is None or (spec["task"] == "render" and not spec["cpu"]),
        "Only automatic render jobs accept a VRAM estimate.",
    )


def identifier(value):
    require(
        isinstance(value, str) and re.fullmatch("[a-f0-9]{12}", value),
        "Invalid job ID.",
    )
    return value


def get(db, scope, job_id):
    identifier(job_id)
    row = (
        db
        and db.execute(
            "SELECT * FROM jobs WHERE workspace=? AND id=?", (scope, job_id)
        ).fetchone()
    )
    require(row is not None, "Unknown job in this workspace.")
    return row


def decode(row):
    spec, guard = (intent.decode(row[k].encode()) for k in ("spec", "inputs"))
    validate(spec)
    require(
        row["project"] == spec["project"]
        and row["fingerprint"] == intent.digest([row["workspace"], spec, guard]),
        "Job record changed. Review the local queue.",
    )
    return spec, guard


def receipt(data):
    require(
        isinstance(data, dict)
        and data.keys() == {"revision", "output", "renderer", "digest"}
        and all(
            isinstance(data[k], str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", data[k])
            for k in ("revision", "output")
        )
        and isinstance(data["digest"], str)
        and re.fullmatch("[a-f0-9]{64}", data["digest"])
        and data["renderer"] in (None, *BACKENDS),
        "Invalid completion receipt.",
    )
    return data


def public(row):
    spec, _ = decode(row)
    require(
        row["status"] in STATES
        and row["renderer"] in (None, *BACKENDS)
        and (row["reason"] is None or row["reason"] in REASONS)
        and (row["elapsed_s"] is None or intent.number(row["elapsed_s"])),
        "Invalid job status.",
    )
    return dict(
        spec,
        id=identifier(row["id"]),
        status=row["status"],
        reason=REASONS.get(row["reason"]),
        created=timestamp(row["created"]),
        updated=timestamp(row["updated"]),
        renderer=row["renderer"],
        retry_of=identifier(row["retry_of"]) if row["retry_of"] else None,
        receipt=receipt(intent.decode(row["receipt"].encode()))
        if row["receipt"]
        else None,
        elapsed_s=row["elapsed_s"],
    )


def listing(project=None):
    args = [workspace()]
    where = "workspace=?"
    if project is not None:
        core.valid_name(project)
        where += " AND project=?"
        args.append(project)
    with connect() as db:
        if db is None:
            return {"items": [], "counts": {}}
        counts = {
            s: n
            for s, n in db.execute(
                f"SELECT status, count(*) FROM jobs WHERE {where} GROUP BY status", args
            )
            if s in STATES
        }
        rows = db.execute(
            f"SELECT * FROM jobs WHERE {where} ORDER BY rowid DESC LIMIT 50", args
        )
        return {"items": [public(row) for row in rows], "counts": counts}


def show(job_id):
    with connect() as db:
        row = get(db, workspace(), job_id)
        return public(row) | {"inputs": decode(row)[1]}


def insert(db, scope, spec, guard, previous=None):
    require(scope == workspace(), "Workspace changed while capturing the job.")
    stamp = now()
    job_id = uuid4().hex[:12]
    db.execute(
        """INSERT INTO jobs(id, workspace, project, spec, inputs, fingerprint, created, updated, retry_of, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued')""",
        (
            job_id,
            scope,
            spec["project"],
            json.dumps(spec),
            json.dumps(guard),
            intent.digest([scope, spec, guard]),
            stamp,
            stamp,
            previous,
        ),
    )
    return public(get(db, scope, job_id))


def add(spec):
    from . import operations

    validate(spec)
    scope = workspace()
    guard = operations.capture(spec)
    with connect(write=True) as db:
        return insert(db, scope, spec, guard)


def retry(job_id, *, cpu=False):
    from . import operations

    scope = workspace()
    with connect() as db:
        row = get(db, scope, job_id)
        require(
            row["status"] in RETRYABLE, "Retry a failed, cancelled or interrupted job."
        )
        spec, old = decode(row)
    if cpu:
        spec.update(cpu=True, vram_mib=None)
    validate(spec)
    guard = operations.capture(spec)
    require(
        (guard | {"request_sha256": None}) == (old | {"request_sha256": None}),
        "Inputs changed. Inspect them and submit a new job.",
    )
    with connect(write=True) as db:
        require(
            not db.execute("SELECT 1 FROM jobs WHERE retry_of=?", (job_id,)).fetchone(),
            "This job already has a retry. Check the newer attempt.",
        )
        return insert(db, scope, spec, guard, job_id)


def cancel(job_id):
    scope = workspace()
    with connect(write=True) as db:
        require(
            get(db, scope, job_id)["status"] in PENDING,
            "Only pending jobs can be cancelled.",
        )
        db.execute(
            "UPDATE jobs SET status='cancelled',reason='cancelled', updated=? WHERE id=?",
            (now(), job_id),
        )
        return public(get(db, scope, job_id))
