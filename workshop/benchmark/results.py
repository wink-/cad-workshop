"""Scorecard, reproducibility checks and matched comparisons across agent trials."""

import base64
import binascii
import json
import platform
import time
from copy import deepcopy
from datetime import UTC, datetime

from .. import core, fleet
from ..parts.catalog import require
from ..review.records import sha
from . import grader, suite

WEIGHTS = {"accuracy": 40, "manufacturability": 30, "visual": 15, "time": 10, "cost": 5}
BUDGET = {"seconds": 900, "cost_usd": 3}
RUBRIC = [
    "Legible text and dimensions",
    "Clear layout without clipping",
    "Accurate explanation",
    "Critical interfaces visible",
    "Useful limitations or next checks",
]
LIMIT = 64 * 1024
REPORT_LIMIT = 1024 * 1024


def protocol():
    return suite.digest(
        {
            "files": {k: sha(v) for k, v in suite.contents().items()},
            "weights": WEIGHTS,
            "budget": BUDGET,
            "rubric": RUBRIC,
        }
    )


def decode(raw, limit=LIMIT):
    require(len(raw) <= limit, "Benchmark file exceeds the size limit.")

    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "Duplicate JSON keys are not accepted.")
        return obj

    try:
        result = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
        suite.canonical(result)  # Reject non-finite values even in optional fields.
    except (RecursionError, ValueError) as exc:
        raise ValueError("Use UTF-8 JSON with unique keys and finite numbers.") from exc
    require(isinstance(result, dict), "Expected a JSON object.")
    return result


def validate(entry):
    require(
        isinstance(entry, dict)
        and entry.keys() == suite.template().keys()
        and entry["suite"] == suite.VERSION,
        "Use this suite's submission.json template.",
    )
    require(len(suite.canonical(entry)) <= LIMIT, "Submission is too large.")
    for key in ("agent", "model", "skill", "trial"):
        value = entry[key]
        require(
            isinstance(value, str)
            and value.strip()
            and value.isprintable()
            and len(value) <= 100,
            f"Supply a short label for {key}.",
        )
    for key in ("seconds", "cost_usd"):
        n = entry[key]
        require(
            n is None
            or (grader.numeric(n) and (n > 0 if key == "seconds" else n >= 0)),
            f"Invalid {key}. Use null when unknown.",
        )
    for key in ("answers", "captions"):
        require(
            isinstance(entry[key], dict) and entry[key].keys() == suite.TASKS.keys(),
            "Keep all six challenges. Use null for an unanswered case.",
        )
    for caption in entry["captions"].values():
        require(
            isinstance(caption, str)
            and len(caption) <= 320
            and (not caption or caption.isprintable()),
            "Use plain single-line captions up to 320 characters.",
        )


def control():
    return {
        **suite.template(),
        "agent": "Reference",
        "model": "Workshop engine",
        "skill": "Built-in control",
        "trial": "Reference",
        "answers": deepcopy(suite.CONTROL),
    }


def rate(cases, entry, ratings):
    totals = {"accuracy": 0, "manufacturability": 0}
    passed = []
    scores = {}
    for k in suite.TASKS:
        checks = cases[k]["checks"]
        valid = bool(checks) and all(c["passed"] for c in checks)
        if valid:
            passed.append(k)
        values = {}
        for axis in totals:
            group = [c["passed"] for c in checks if c["axis"] == axis]
            ratio = sum(group) / len(group) if group else 0
            values[axis] = round(100 * ratio, 2)
            totals[axis] += ratio
        scores[k] = {**values, "passed": valid}
    points = {k: round(totals[k] * WEIGHTS[k] / len(cases), 3) for k in totals}
    points["visual"] = (
        None
        if ratings is None
        else round(WEIGHTS["visual"] * sum(ratings.values()) / (5 * len(cases)), 3)
    )
    for axis, field in (("time", "seconds"), ("cost", "cost_usd")):
        value = entry[field]
        points[axis] = (
            None
            if value is None
            else round(WEIGHTS[axis] * BUDGET[field] / max(BUDGET[field], value), 3)
        )
    complete = all(n is not None for n in points.values())
    return {
        "points": points,
        "scores": scores,
        "passed": passed,
        "technical": round(points["accuracy"] + points["manufacturability"], 3),
        "overall": round(sum(points.values()), 3) if complete else None,
        "qualified": complete and len(passed) == len(cases),
    }


def seal(run):
    body = {k: v for k, v in run.items() if k not in ("sha256", "summary")}
    body["summary"] = rate(body["cases"], body["entry"], body["ratings"])
    return {**body, "sha256": suite.digest(body)}


def evaluate(entry=None, *, _cache=None):
    reference = entry is None
    entry = control() if reference else deepcopy(entry)
    validate(entry)
    start = time.perf_counter()
    raw = None
    cases = {}
    for key in suite.TASKS:
        answer = entry["answers"][key]
        cache_key = (key, suite.canonical(answer)) if _cache is not None else None
        if cache_key is not None and cache_key in _cache:
            cases[key] = deepcopy(_cache[cache_key])
            continue
        if raw is None:
            raw = suite.sources()
        try:
            graded = grader.grade(key, answer, raw[key])
        except ValueError as exc:
            if reference:
                raise
            graded = {"error": str(exc)[:500], "checks": [], "drawing": ""}
        if cache_key is not None:
            _cache[cache_key] = deepcopy(graded)
        cases[key] = graded
    return seal(
        {
            "schema": 1,
            "protocol": protocol(),
            "entry": entry,
            "reference": reference,
            "created": datetime.now(UTC).isoformat(timespec="microseconds"),
            "engine": fleet.fingerprint(),
            "platform": platform.system() + "-" + platform.machine(),
            "release": core.read_toml(core.ROOT / "pyproject.toml")["project"][
                "version"
            ],
            "evaluation_seconds": round(time.perf_counter() - start, 3),
            "cases": cases,
            "ratings": None,
        }
    )


def verify(run):
    require(
        isinstance(run, dict)
        and run.get("schema") == 1
        and run.get("protocol") == protocol(),
        "Incompatible suite or scoring rules.",
    )
    require(
        suite.digest({k: v for k, v in run.items() if k != "sha256"})
        == run.get("sha256"),
        "The report has changed. Regenerate it from the original submission.",
    )
    try:
        validate(run["entry"])
        require(
            all(
                isinstance(run[k], str)
                for k in ("engine", "created", "platform", "release")
            )
            and grader.numeric(run["evaluation_seconds"]),
            "Missing run metadata.",
        )
        require(
            type(run["reference"]) is bool
            and (not run["reference"] or run["entry"] == control()),
            "Invalid reference entry.",
        )
        require(run["cases"].keys() == suite.TASKS.keys(), "Incomplete trial.")
        for case in run["cases"].values():
            require(
                isinstance(case["checks"], list)
                and isinstance(case["drawing"], str)
                and (bool(case["checks"]) == bool(case["drawing"])),
                "Missing case evidence.",
            )
            base64.b64decode(case["drawing"], validate=True)
            require(
                all(
                    isinstance(c["label"], str)
                    and type(c["passed"]) is bool
                    and c["axis"] in ("accuracy", "manufacturability")
                    and grader.matches(c["actual"], c["expected"]) == c["passed"]
                    for c in case["checks"]
                ),
                "Inconsistent evidence.",
            )
        if run["ratings"] is not None:
            validate_ratings(run, run["ratings"])
        require(seal(run) == run, "Scores disagree with checks.")
    except (AttributeError, KeyError, TypeError, binascii.Error) as exc:
        raise ValueError("Invalid benchmark report.") from exc


def validate_ratings(run, ratings):
    require(not run["reference"], "The reference is an unranked control.")
    require(
        isinstance(ratings, dict) and ratings.keys() == suite.TASKS.keys(),
        "Score all six drawings.",
    )
    for key, n in ratings.items():
        require(type(n) is int and 0 <= n <= 5, "Use whole visual scores from 0 to 5.")
        require(
            not n or run["cases"][key]["drawing"], "A missing drawing must score zero."
        )


def review(run, ratings):
    verify(run)
    validate_ratings(run, ratings)
    return seal({**run, "ratings": dict(ratings)})


def replay(run):
    verify(run)
    fresh = evaluate(None if run["reference"] else run["entry"])
    changed = [
        key
        for key in suite.TASKS
        if any(
            run["cases"][key].get(field) != fresh["cases"][key].get(field)
            for field in ("checks", "error", "source_sha256", "drawing")
        )
    ]
    return {
        "ok": not changed,
        "different_engine": run["engine"] != fresh["engine"],
        "changed_cases": changed,
        "original": run["sha256"],
        "engine": fresh["engine"],
    }


def compare(runs):
    require(2 <= len(runs) <= 32, "Compare between 2 and 32 reports.")
    for run in runs:
        verify(run)
    require(
        len({r["sha256"] for r in runs}) == len(runs),
        "Do not compare a report to itself.",
    )
    base = runs[0]
    rows = []
    for run in runs:
        summary = run["summary"]
        diff = {}
        for k in suite.TASKS:
            before = {c["label"]: c["passed"] for c in base["cases"][k]["checks"]}
            now = {c["label"]: c["passed"] for c in run["cases"][k]["checks"]}
            lost = [name for name, ok in before.items() if ok and not now.get(name)]
            fixed = [name for name, ok in now.items() if ok and not before.get(name)]
            if lost or fixed:
                diff[k] = {"regressed": lost, "improved": fixed}
        rows.append(
            {
                "agent": run["entry"]["agent"],
                "model": run["entry"]["model"],
                "skill": run["entry"]["skill"],
                "trial": run["entry"]["trial"],
                "seconds": run["entry"]["seconds"],
                "cost_usd": run["entry"]["cost_usd"],
                "sha256": run["sha256"],
                "reference": run["reference"],
                "engine": run["engine"],
                "release": run["release"],
                "different_engine": base["engine"] != run["engine"],
                "summary": summary,
                "changes": diff,
                "delta": round(summary["technical"] - base["summary"]["technical"], 3),
            }
        )
    ranked = sorted(
        (
            i
            for i, r in enumerate(rows)
            if r["summary"]["qualified"] and not r["reference"]
        ),
        key=lambda i: rows[i]["summary"]["overall"],
        reverse=True,
    )
    for i, row in enumerate(rows):
        row["rank"] = (
            1
            + sum(
                rows[j]["summary"]["overall"] > row["summary"]["overall"]
                for j in ranked
            )
            if i in ranked
            else None
        )
    return {
        "suite": suite.VERSION,
        "protocol": base["protocol"],
        "baseline": base["sha256"],
        "rows": rows,
        "ranked_indices": ranked,
        "regressions": any(
            c["regressed"] for row in rows for c in row["changes"].values()
        ),
    }
