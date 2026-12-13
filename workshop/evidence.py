"""Authenticated build inputs and checked numeric results for derived work."""

import hashlib
import json
import math
import shutil
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from . import core, revisions
from .parts.catalog import require
from .sync import linked


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf8")


def read(path):
    data = json.loads(path.read_text(encoding="utf8"))
    require(isinstance(data, dict), f"Invalid {path.name}")
    return data


def inventory(stage, *, exclude=()):
    files = []
    for p in sorted(stage.rglob("*")):
        require(
            not linked(p) and (p.is_file() or p.is_dir()),
            "Unexpected link or special output file",
        )
        if (
            p.is_file()
            and p != stage / "checks.json"
            and p.relative_to(stage).as_posix() not in exclude
        ):
            files.append(p.relative_to(stage).as_posix())
    return revisions.hashes(stage, files)


def source_record(folder, kind):
    source, report, *_ = core.workflow(kind).validate(folder)
    require(not linked(source), "Use a local build directory")
    hashes = report["sha256"]
    # Some project kinds validate design.toml separately from the export list.
    require(
        all(Path(name).name == name and name not in (".", "..") for name in hashes),
        "Invalid CAD export name",
    )
    return source, {
        "project": folder.name,
        "kind": kind,
        "revision": source.name,
        "sha256": {
            **hashes,
            **revisions.hashes(source, ["design.toml", "checks.json"]),
        },
    }


def check_source(folder, source, record):
    prefix = "build" if record["kind"] == "part" else record["kind"]
    current = max(
        (p for p in (folder / "out").glob(prefix + "-*Z") if p.is_dir()), default=None
    )
    hashes = record["sha256"]
    require(
        source == current
        and not linked(source)
        and all(not linked(source / f) for f in hashes)
        and revisions.hashes(source, hashes) == hashes
        and digest((folder / "design.toml").read_bytes()) == hashes["design.toml"],
        "The validated design changed during processing. Rebuild and rerun.",
    )


def check_result(result, *, require_engine=True):
    json.dumps(result, allow_nan=False)

    def label(s):
        return isinstance(s, str) and bool(s.strip())

    require(
        isinstance(result, dict)
        and (not require_engine or label(result.get("engine"))),
        "Missing simulation method",
    )
    for key in ("assumptions", "limitations", "warnings"):
        lines = result.get(key, [] if key == "warnings" else None)
        require(
            isinstance(lines, list)
            and (key == "warnings" or lines)
            and all(map(label, lines)),
            f"Invalid result {key}",
        )
    metrics = result.get("metrics")
    require(
        isinstance(metrics, dict)
        and metrics
        and all(
            label(k) and type(v) in (int, float) and math.isfinite(v)
            for k, v in metrics.items()
        ),
        "Missing or invalid result metrics",
    )
    checks = result.get("checks")
    require(
        isinstance(checks, dict)
        and checks
        and all(label(k) and v is True for k, v in checks.items()),
        "Calculation checks failed",
    )


def stamp():
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%fZ")


@contextmanager
def snapshot_of(source, record):
    """Isolate a solver or manufacturing process from unrelated project files."""
    hashes = record["sha256"]
    with TemporaryDirectory() as tmp:
        snapshot = Path(tmp)
        for f in hashes:
            shutil.copyfile(source / f, snapshot / f)
        require(
            revisions.hashes(snapshot, hashes) == hashes, "Source snapshot mismatch"
        )
        yield snapshot
        require(
            revisions.hashes(snapshot, hashes) == hashes, "Process changed source files"
        )
