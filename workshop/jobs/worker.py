"""Internal process entry point. Execute one claimed record, never user commands."""

import json
import os
import sys
import time

import psutil

from .. import machine
from ..capabilities.store import now
from ..parts.catalog import require
from . import operations, queue, runner


def work(token, job_id):
    with queue.connect(write=True) as db:
        scope = runner.owner(db, token)
        row = queue.get(db, scope, job_id)
        require(
            row["status"] == "running" and row["worker"] is None, "Job was not claimed."
        )
        spec, guard = queue.decode(row)
        db.execute(
            "UPDATE jobs SET worker=?,birth=? WHERE id=?",
            (os.getpid(), psutil.Process().create_time(), job_id),
        )
    started = time.monotonic()
    status, reason, result = "failed", "failed", None
    try:
        if scope != queue.workspace():
            reason = "workspace"
        else:
            machine.apply(machine.load())
            receipt = queue.receipt(operations.execute(spec, guard, row["renderer"]))
            require(receipt["renderer"] == row["renderer"], "Unexpected device.")
            result = json.dumps(receipt)
            status, reason = "succeeded", None
    except operations.Stale:
        reason = "stale"
    except Exception:
        # Do not put local tool output, project paths or exception text into the API.
        reason = "failed"

    with queue.connect(write=True) as db:
        runner.owner(db, token)
        db.execute(
            """UPDATE jobs SET status=?,reason=?,receipt=?,elapsed_s=?,updated=?
                   WHERE id=? AND status='running' AND worker=?""",
            (
                status,
                reason,
                result,
                round(time.monotonic() - started, 3),
                now(),
                job_id,
                os.getpid(),
            ),
        )
    return int(status != "succeeded")


if __name__ == "__main__":
    sys.exit(work(*sys.argv[1:]))
