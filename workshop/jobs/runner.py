"""One local foreground dispatcher and bounded waves of fresh Python workers."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from uuid import uuid4

import psutil

from .. import core
from ..capabilities.store import now
from ..parts.catalog import require
from . import planning, queue


def pending(scope, job_id=None):
    with queue.connect() as db:
        if job_id:
            row = queue.get(db, scope, job_id)
            require(row["status"] in queue.PENDING, "Select a queued or blocked job.")
            return [row]
        if db is None:
            return []
        return db.execute(
            "SELECT * FROM jobs WHERE workspace=? AND status IN ('queued','blocked') ORDER BY rowid",
            (scope,),
        ).fetchall()


def plan(job_id=None, parallel=1):
    scope = queue.workspace()
    jobs = pending(scope, job_id)
    if not jobs:
        return {"start": [], "deferred": [], "blocked": []}
    wave = planning.next_wave(jobs, parallel, planning.observe())
    require(queue.workspace() == scope, "Workspace changed during planning.")
    return wave


def alive(pid, birth):
    if not pid:
        return False
    try:
        process = psutil.Process(pid)
        return (
            abs(process.create_time() - birth) < 0.01
            and process.status() != psutil.STATUS_ZOMBIE
        )
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


def owner(db, token):
    row = db.execute("SELECT * FROM dispatcher WHERE token=?", (token,)).fetchone()
    require(row is not None, "Dispatcher is no longer active.")
    return row["workspace"]


@contextmanager
def lease(scope):
    token = uuid4().hex
    with queue.connect(write=True) as db:
        require(
            not db.execute("SELECT 1 FROM dispatcher").fetchone()
            and not db.execute("SELECT 1 FROM jobs WHERE status='running'").fetchone(),
            "A dispatcher owns this queue. Use jobs recover only after it exits.",
        )
        db.execute(
            "INSERT INTO dispatcher VALUES (1, ?, ?, ?, ?)",
            (token, scope, os.getpid(), psutil.Process().create_time()),
        )
    try:
        yield token
    finally:
        # An unacknowledged worker may still be publishing. Never release its slot.
        with queue.connect(write=True) as db:
            db.execute(
                """DELETE FROM dispatcher WHERE token=?
                       AND NOT EXISTS (SELECT 1 FROM jobs WHERE status='running')""",
                (token,),
            )


def recover():
    """Make abandonment explicit. Never restart work whose publication is uncertain."""
    scope = queue.workspace()
    with queue.connect(write=True) as db:
        runner = db.execute("SELECT * FROM dispatcher").fetchone()
        if runner:
            require(
                runner["workspace"] == scope,
                "Restore the original workspace before recovery.",
            )
            require(
                not alive(runner["pid"], runner["birth"]), "Dispatcher is still active."
            )
        rows = db.execute("SELECT * FROM jobs WHERE status='running'").fetchall()
        require(
            all(row["workspace"] == scope for row in rows),
            "Restore the original workspace before recovery.",
        )
        require(
            not any(alive(row["worker"], row["birth"]) for row in rows),
            "A worker may still be running. Check again after it exits.",
        )
        db.execute(
            """UPDATE jobs SET status='interrupted', reason='interrupted', updated=?
                   WHERE status='running'""",
            (now(),),
        )
        db.execute("DELETE FROM dispatcher")
        return {"interrupted": [row["id"] for row in rows]}


def claim(token, wave):
    launch = []
    with queue.connect(write=True) as db:
        scope = owner(db, token)
        require(scope == queue.workspace(), "Workspace changed before dispatch.")
        for status, entries in (
            ("blocked", wave["blocked"]),
            ("running", wave["start"]),
        ):
            for entry in entries:
                row = queue.get(db, scope, entry["id"])
                if row["status"] not in queue.PENDING:
                    continue  # A concurrent cancel won before the claim.
                queue.decode(row)
                reason = entry["status"] if status == "blocked" else None
                db.execute(
                    """UPDATE jobs SET status=?, reason=?, renderer=?, updated=? WHERE id=?""",
                    (status, reason, entry["renderer"], now(), row["id"]),
                )
                if status == "running":
                    launch.append(row["id"])
    return launch


def launch(token, job_id):
    # Do not inherit the console, project data or client stdin as a command channel.
    try:
        subprocess.run(
            [sys.executable, "-Es", "-m", "workshop.jobs.worker", token, job_id],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=core.ROOT,
            check=False,
        )
    except OSError:
        pass
    # The worker's durable receipt determines success, never its return code alone.
    with queue.connect(write=True) as db:
        scope = owner(db, token)
        row = queue.get(db, scope, job_id)
        if row["status"] == "running" and not alive(row["worker"], row["birth"]):
            db.execute(
                """UPDATE jobs SET status='interrupted', reason='interrupted', updated=?
                        WHERE id=?""",
                (now(), job_id),
            )


def dispatch(job_id=None, parallel=1):
    scope = queue.workspace()
    jobs = pending(scope, job_id)
    if not jobs:
        return {"ok": True, "items": [], "waves": []}
    waves = []
    with lease(scope) as token:
        remaining = jobs
        while remaining:
            require(scope == queue.workspace(), "Workspace changed during dispatch.")
            wave = planning.next_wave(remaining, parallel, planning.observe())
            ids = claim(token, wave)
            if ids:
                waves.append(ids)
                with ThreadPoolExecutor(max_workers=len(ids)) as pool:
                    list(pool.map(lambda identifier: launch(token, identifier), ids))
                with queue.connect() as db:
                    require(
                        not db.execute(
                            "SELECT 1 FROM jobs WHERE status='running'"
                        ).fetchone(),
                        "Missing completion. Inspect the queue before recovery.",
                    )
            deferred = {entry["id"] for entry in wave["deferred"]}
            remaining = [row for row in remaining if row["id"] in deferred]
        with queue.connect() as db:
            items = [queue.public(queue.get(db, scope, row["id"])) for row in jobs]
    return {
        "ok": all(row["status"] == "succeeded" for row in items),
        "items": items,
        "waves": waves,
    }
