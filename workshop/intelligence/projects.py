"""Read checked dimensions, keeping the workspace and the source revision local."""

import json
import re
import sqlite3
from dataclasses import dataclass

from .. import core, intent
from ..benchmark import write
from ..jobs.queue import workspace
from ..parts.catalog import require
from ..review import records
from . import ledger, protocol


@dataclass(frozen=True)
class Review:
    scope: str
    fingerprint: str
    case: dict
    readings: dict
    revisions: list

    def comparison(self):
        return {
            "observations": [
                {
                    "field": key,
                    "observed_mm": self.readings.get(key),
                    "finding": protocol.finding(self.readings.get(key), target),
                    "evidence": (
                        "Current checks.json, " + key + " (mm)"
                        if key in self.readings
                        else "Absent from current checks.json. Review the changed feature."
                    ),
                }
                for key, target in self.case["targets"].items()
            ]
        }


def _metrics(record):
    # Only fixed keys and bounded numbers can enter a model prompt.
    values = {}
    for name in (
        "size_mm",
        "envelope_mm",
        "min_wall_mm",
        "required_wall_mm",
        "clear_width_mm",
        "ridge_mm",
        "ridge_above_floor_mm",
        "target_bores_mm",
    ):
        if name not in record.report:
            continue
        value = record.report[name]
        if isinstance(value, list):
            for index, n in enumerate(value[:8]):
                values[f"{name}_{index}"] = n
        else:
            values[name] = value
    require(
        values
        and len(values) <= 16
        and all(intent.number(n) and abs(n) <= 1e9 for n in values.values()),
        "No supported bounded millimeter measurements in this revision.",
    )
    return values


def capture(name, *, check=False):
    home = workspace()
    folder = records.project(name)
    history = records.history(folder)
    current = records.read(folder)
    require(history[-1] == current.directory.name, "Build changed. Repeat review.")
    if check:
        intent.checked(current)
    requirements = intent.current(folder)
    baseline = records.read(folder, history[-2]) if len(history) > 1 else current
    revisions = [baseline.identity(), current.identity()]
    targets = _metrics(baseline)
    readings = _metrics(current)
    brief = (
        "Compare current checks.json values (mm) with the previous build. A change "
        "may be intentional. Indices are zero based. Cite each key and explain the delta. "
        if baseline is not current
        else "Only one build is available. Cross-check the transcription of checks.json. "
        "These targets are from this same build and supply no independent validation. "
    )
    case = {
        "brief": brief
        + "Current measurements: "
        + json.dumps(readings, sort_keys=True),
        "targets": targets,
        "image_png": b"",
    }
    require(
        home == workspace() and records.history(folder) == history,
        "Workspace or build changed. Repeat review.",
    )
    scope = intent.digest([home, name])
    fingerprint = intent.digest([scope, revisions, requirements, protocol.digest(case)])
    return Review(scope, fingerprint, case, readings, revisions)


def destination(path):
    require(
        not path.drive.startswith("\\\\")
        and not path.exists()
        and not any(p.is_symlink() or p.is_junction() for p in (path, *path.parents))
        and not path.resolve().is_relative_to(core.ROOT.resolve()),
        "Choose a new unlinked private directory outside the checkout.",
    )


def prepare(name, output):
    destination(output)
    review = capture(name, check=True)
    files = {
        "REVIEW.txt": "Private measurements. Use an offline reviewer. Keep this folder local.\n\n"
        + protocol.request(review.case)
        + "\n\nFill in the reviewer model and observations in submission.json. "
        "Keep the fingerprint unchanged.\n",
        "submission.json": {
            "fingerprint": review.fingerprint,
            "model": "",
            "response": protocol.template(review.case),
        },
    }
    write(files, "review", output)
    return {
        "fingerprint": review.fingerprint,
        "submitted": False,
        "private": True,
        "files": list(files),
    }


def submission(review, path):
    data = intent.read(path)
    require(
        data.keys() == {"fingerprint", "model", "response"}
        and data["fingerprint"] == review.fingerprint,
        "This submission is not bound to the current review.",
    )
    require(
        isinstance(data["model"], str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,95}", data["model"]),
        "Supply a short reviewer model ID without paths.",
    )
    return data["model"], protocol.validate(review.case, data["response"])


def empty(state="missing"):
    return {"state": state, "attempts": 0, "reports": [], "disagreements": []}


def inspect(name):
    try:
        review = capture(name)
        exists, total, rows = ledger.reports(review.scope, review.fingerprint)
        if not rows:
            return empty("stale" if exists else "missing")
        reports = []
        for row in rows:
            require(
                row["provider"] in ("manual", "measurements", "ollama"),
                "Invalid provider.",
            )
            response = protocol.validate(
                review.case, intent.decode(row["response"].encode())
            )
            if row["provider"] == "measurements":
                require(response == review.comparison(), "Local measurements changed.")
            metadata = {
                key: row[key]
                for key in ("id", "provider", "model", "started", "elapsed")
            }
            reports.append({**metadata, **response})
        if not any(r["provider"] == "measurements" for r in reports):
            reports.append({"provider": "measurements", **review.comparison()})
        return {
            "state": "current",
            "attempts": total,
            "reports": reports,
            "fingerprint": review.fingerprint,
            "revisions": review.revisions,
            "single_build": review.revisions[0] == review.revisions[1],
            "targets": review.case["targets"],
            "disagreements": protocol.disagreements(reports),
        }
    except (
        ValueError,
        OSError,
        sqlite3.Error,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ):
        return empty("unavailable")
