"""Plan, inspect and run the checkout's local engineering queue."""

import json
import sqlite3

from .. import cloud_gpu, simulation
from . import cloud, queue


def listing(project=None):
    try:
        return queue.listing(project)
    except sqlite3.Error as exc:
        raise ValueError("Local job queue unavailable.") from exc


def register(sub):
    cli = sub.add_parser(
        "jobs", help="schedule checked local builds, renders and studies"
    )
    actions = cli.add_subparsers(dest="action", required=True)
    cloud.register(actions)
    cloud_gpu.register(actions)
    for action, description in (
        ("add", "capture a project and queue one job"),
        ("list", "inspect recent jobs in this workspace"),
        ("show", "inspect the inputs and receipt for one attempt"),
        ("plan", "preview current dispatch decisions without writing"),
        ("run", "run a single pass over pending jobs in the foreground"),
        ("cancel", "cancel a pending job"),
        ("retry", "create a new attempt from unchanged inputs"),
        ("recover", "identify interrupted work after a dispatcher exit"),
    ):
        p = actions.add_parser(action, help=description, allow_abbrev=False)
        p.add_argument("--json", action="store_true", help="print JSON (default)")
        if action == "add":
            p.add_argument("task", choices=queue.TASKS)
            p.add_argument("project")
            p.add_argument("--study", choices=simulation.STUDIES)
            p.add_argument(
                "--native", action="store_true", help="require the tested native solver"
            )
            for key in queue.LIMITS:
                p.add_argument("--" + key.replace("_", "-"), type=int, metavar="MIB")
        if action in ("add", "retry"):
            p.add_argument(
                "--cpu",
                action="store_true",
                help="require verified CPU for this render only",
            )
        if action in ("show", "cancel", "retry"):
            p.add_argument("id")
        if action in ("plan", "run"):
            p.add_argument(
                "id", nargs="?", help="restrict this pass to one pending job"
            )
            p.add_argument(
                "--max-parallel",
                type=int,
                choices=range(1, 9),
                default=1,
                help="maximum independent builds per wave (default 1)",
            )


def run(args):
    if args.action == "cloud":
        return cloud.run(args)
    if args.action == "cloud-gpu":
        return cloud_gpu.run(args)
    code = 0
    try:
        if args.action == "add":
            data = queue.add(
                {
                    key: getattr(args, key)
                    for key in (
                        "task",
                        "project",
                        "study",
                        "native",
                        "cpu",
                        *queue.LIMITS,
                    )
                }
            )
        elif args.action == "list":
            data = listing()
        elif args.action == "show":
            data = queue.show(args.id)
        elif args.action == "cancel":
            data = queue.cancel(args.id)
        elif args.action == "retry":
            data = queue.retry(args.id, cpu=args.cpu)
        else:
            from . import runner

            if args.action == "recover":
                data = runner.recover()
            elif args.action == "plan":
                data = runner.plan(args.id, args.max_parallel)
            else:
                data = runner.dispatch(args.id, args.max_parallel)
                code = int(not data["ok"])
    except sqlite3.Error as exc:
        raise ValueError(
            "Queue unavailable. Preserve the local database and check the checkout."
        ) from exc
    print(json.dumps(data, indent=2, allow_nan=False))
    return code
