"""Run the common challenge pack locally without connecting to providers."""

import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core
from ..parts.catalog import require
from ..review.records import regular


def register(sub):
    b = sub.add_parser(
        "benchmark", help="test agents and compare verified CAD submissions"
    )
    commands = b.add_subparsers(dest="action", required=True)
    for action, description in {
        "pack": "write the shared task ZIP and editable JSON template",
        "reference": "run the built-in known-good CAD control",
        "run": "score a completed submission",
        "review": "attach visual ratings to a report",
        "verify": "rebuild and compare the original evidence",
        "compare": "compare two or more reports, baseline first",
    }.items():
        parser = commands.add_parser(action, help=description)
        parser.add_argument("--json", action="store_true")
        if action not in ("pack", "reference"):
            parser.add_argument(
                "inputs",
                type=Path,
                nargs="+" if action == "compare" else 2 if action == "review" else 1,
            )
        if action != "verify":
            parser.add_argument("--output", type=Path, help="new output directory")
        if action == "compare":
            parser.add_argument(
                "--fail-on-regression",
                action="store_true",
                help="exit nonzero on any lost check",
            )


def read(path, limit):
    from .results import decode

    with regular(path).open("rb") as f:
        return decode(f.read(limit + 1), limit)


def write(files, action, destination=None):
    if destination is None:
        parent = core.ROOT / "out" / "benchmarks"
        for path in (parent.parent, parent):
            path.mkdir(exist_ok=True)
            regular(path, True)
        destination = parent / (
            action + "-" + datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%fZ")
        )
    require(
        not destination.exists() and not destination.is_symlink(),
        "Choose an unused output folder.",
    )
    destination.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / "ready"
        stage.mkdir()
        for name, data in files.items():
            path = stage / name
            if isinstance(data, bytes):
                path.write_bytes(data)
            else:
                if not isinstance(data, str):
                    data = (
                        json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)
                        + "\n"
                    )
                path.write_text(data, encoding="utf8", newline="\n")
        require(not destination.exists(), "Output folder appeared during evaluation.")
        stage.rename(destination)
    return destination


def run(args):
    from . import report, results, suite

    action = args.action
    status = 0
    if action == "pack":
        files = {**suite.contents(), "challenges.zip": suite.pack()}
        data = {
            "suite": suite.VERSION,
            "protocol": results.protocol(),
            "tasks": list(suite.TASKS),
        }
    elif action == "verify":
        data = results.replay(read(args.inputs[0], results.REPORT_LIMIT))
        print(json.dumps(data, indent=2))
        return int(not data["ok"])
    elif action == "compare":
        require(2 <= len(args.inputs) <= 32, "Supply 2 to 32 reports.")
        data = results.compare([read(p, results.REPORT_LIMIT) for p in args.inputs])
        files = {"comparison.json": data, "index.html": report.comparison(data)}
        status = int(args.fail_on_regression and data["regressions"])
    else:
        if action == "review":
            base = read(args.inputs[0], results.REPORT_LIMIT)
            ratings = read(args.inputs[1], results.LIMIT)
            require(
                ratings.get("report") == base.get("sha256"),
                "Ratings belong to another report.",
            )
            data = results.review(base, ratings.get("scores"))
        else:
            data = results.evaluate(
                None if action == "reference" else read(args.inputs[0], results.LIMIT)
            )
        files = {"result.json": data, "index.html": report.card(data)}
        if action == "run":
            files.update(
                {
                    "blind.html": report.card(data, True),
                    "ratings.json": {
                        "report": data["sha256"],
                        "scores": dict.fromkeys(suite.TASKS),
                    },
                }
            )
        status = int(len(data["summary"]["passed"]) != len(suite.TASKS))
    dest = write(files, action, args.output)
    if args.json:
        print(json.dumps({"directory": str(dest), **data}, allow_nan=False))
    else:
        if "summary" in data:
            s = data["summary"]
            print(
                f"{len(s['passed'])}/6 challenges · {s['technical']}/70 technical · Overall",
                s["overall"] if s["overall"] is not None else "unscored",
            )
        if action == "compare":
            print("Regressions detected" if data["regressions"] else "No lost checks")
        print(dest / ("challenges.zip" if action == "pack" else "index.html"))
    return status
