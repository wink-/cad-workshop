"""Local qualification of tool outputs. Never load or execute candidate software."""

import hashlib
import json
import re
from datetime import date, timedelta
from functools import lru_cache
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from . import core, intent
from ._vet_plugin import (
    CAPABILITY_KEYS,
    _format_plugin_report,
    _scrub,
    compare_with_workshop,
    inspect_plugin,
)
from .benchmark import results, suite, write
from .parts.catalog import require
from .review import records

TRACKS = ("step", "dxf", "benchmark")
QUESTIONS = {
    "source_verified": "Release origin and publisher checksum or signature independently verified",
    "license_verified": "License permits the intended use",
    "free_to_use": "No required paid subscription or metered service",
    "maintenance_reviewed": "Support status, advisories and dependency updates reviewed",
    "isolated": "Test used synthetic data in a disposable environment",
    "least_privilege": "Permissions restricted to the trial files",
    "offline": "No project or credential access, telemetry or provider upload",
    "rollback_tested": "Removal or rollback tested on the disposable station",
}
REVIEW_DAYS = 90


def fingerprint(path):
    with records.regular(path).open("rb") as stream:
        require(stream.read(1), "Select a nonempty tool artifact.")
        stream.seek(0)
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=4)
def _build_fixture(track):
    """Regenerate expected measurements independently of the candidate files."""
    from .parts.design import starter as part
    from .plans.starter import starter as plan
    from .variants import change

    name = "calibration"
    if track == "step":
        raw = change(part(name, "plate", "M4").encode(), "dimensions.width_mm", "94")
        filename = "model.step"
    else:
        require(track == "dxf", "Choose a measurement track.")
        raw = plan(name).encode()
        filename = "plan.dxf"
    with TemporaryDirectory() as root:
        folder = Path(root) / name
        folder.mkdir()
        (folder / "design.toml").write_bytes(raw)
        dest, built = core.workflow(records.kind_of(folder)).build(
            folder, *(["generic-pla"] if track == "step" else [])
        )
        rec = records.read(folder)
        require(
            dest == rec.directory and built == rec.report,
            "Build changed during validation.",
        )
        report = rec.report
        if track == "step":
            dims = report["envelope_mm"]
            holes = rec.table("bores.csv")
            goals = {
                "solids": report["checks"]["step"]["solids"],
                "x_mm": dims[0],
                "y_mm": dims[1],
                "z_mm": dims[2],
                "volume_mm3": report["checks"]["step"]["volume_mm3"],
                "through_bores": len(holes),
                "diameter_mm": float(holes[0]["target_mm"]),
            }
            for axis in ("x", "y"):
                vals = [float(row[axis + "_mm"]) for row in holes]
                goals[f"pitch_{axis}_mm"] = max(vals) - min(vals)
        else:
            checks = report["checks"]["dxf"]
            goals = {
                "millimeters_per_unit": 1,
                "wall_span_x_mm": report["size_mm"][0],
                "wall_span_y_mm": report["size_mm"][1],
                "dimensions": checks["dimensions"],
                "swing_arcs": checks["swings"],
                "D1_width_mm": next(
                    float(o["width_mm"])
                    for o in rec.table("openings.csv")
                    if o["id"] == "D1"
                ),
            }
        data = rec.files.get(filename)
        if data is None:
            data = (rec.directory / filename).read_bytes()
        return filename, data, tuple(goals.items())


def fixture(track):
    """Regenerate expected measurements independently of the candidate files."""
    filename, data, goals = _build_fixture(track)
    return filename, data, dict(goals)


def label(s):
    return isinstance(s, str) and bool(s.strip()) and s.isprintable() and len(s) <= 180


def issue(name, version, track, artifact):
    require(
        label(name) and label(version) and track in TRACKS,
        "Supply a tool name, version and supported track.",
    )
    card = {
        "schema": 1,
        "name": name,
        "version": version,
        "track": track,
        "artifact_sha256": fingerprint(artifact),
        "issued": date.today().isoformat(),
        "source": "",
        "license": "",
        "scope": "",
        "rollback": "",
        "evidence": "",
        "review": dict.fromkeys(QUESTIONS),
    }
    if track == "benchmark":
        card["protocol"] = results.protocol()
        card["participant"] = {"agent": "", "model": "", "skill": ""}
        files = {"challenges.zip": suite.pack()}
    else:
        filename, data, goals = fixture(track)
        card["fixture_sha256"] = records.sha(data)
        card["protocol"] = intent.digest(goals)
        files = {
            filename: data,
            "observations.json": {
                "artifact_sha256": card["artifact_sha256"],
                "fixture_sha256": card["fixture_sha256"],
                "trial": "",
                "measurements": dict.fromkeys(goals),
            },
        }
    notes = "\n".join(f"- {k} — {v}" for k, v in QUESTIONS.items())
    files.update(
        {
            "candidate.json": card,
            "READ-ME.md": f"""# Candidate review

Keep candidate.json on the evaluator side. Verify the publisher before running any candidate. Use a disposable machine without personal data, account sessions or workshop write access. The evaluator never launches a candidate.

For STEP or DXF, open the issued file in the tool. Measure the geometry and complete observations.json in a new file. Report the model-space wall outline span and D1 door width for DXF. Count native DIMENSION entities and door swings. For STEP use the nominal body and the through-bore center spacing. Use a distinct trial ID for every fresh run and keep the file digests unchanged.

For an agent or tool integration give the participant only challenges.zip. Copy the candidate agent, model and skill labels into candidate.json under participant. Return the actual completed submission.json from the isolated tool workflow. Use the same agent, model and skill labels across repeats, and a unique trial ID for each. Supply a known baseline submission separately.

Record an HTTPS source, license, intended scope, tested rollback method and review evidence in candidate.json. For each review flag use true for a documented pass, false for failure and null for pending. A checksum alone cannot prove origin.

{notes}

Use cad vet check with two or more independently collected files. Never edit a failed attempt. Review expires after {REVIEW_DAYS} days or when the artifact, permissions, environment or protocol changes.
""",
        }
    )
    return files


def policy(card, *, tracks=TRACKS):
    track = card.get("track")
    allowed = {
        "schema",
        "name",
        "version",
        "artifact_sha256",
        "track",
        "issued",
        "source",
        "license",
        "scope",
        "rollback",
        "evidence",
        "review",
        "protocol",
    }
    if track != "benchmark":
        allowed.add("fixture_sha256")
    else:
        allowed.add("participant")
    require(
        set(card) == allowed
        and type(card["schema"]) is int
        and card["schema"] == 1
        and track in tracks,
        "Invalid tool review card.",
    )
    require(
        all(label(card[k]) for k in ("name", "version"))
        and all(
            isinstance(card[k], str) and re.fullmatch("[0-9a-f]{64}", card[k])
            for k in allowed & {"artifact_sha256", "fixture_sha256", "protocol"}
        ),
        "Invalid tool identity.",
    )
    require(isinstance(card["issued"], str), "Invalid issue date.")
    issued = date.fromisoformat(card["issued"])
    require(issued <= date.today(), "Future issue date.")
    review = card["review"]
    require(
        isinstance(review, dict)
        and review.keys() == QUESTIONS.keys()
        and all(v is None or type(v) is bool for v in review.values()),
        "Keep every review flag and use true, false or null.",
    )
    blocked = [v for k, v in QUESTIONS.items() if review[k] is False]
    pending = [v for k, v in QUESTIONS.items() if review[k] is None]
    for k in ("license", "scope", "source", "rollback", "evidence"):
        require(
            isinstance(card[k], str)
            and len(card[k]) <= 2048
            and (not card[k] or card[k].isprintable()),
            "Invalid review text.",
        )
        if not card[k].strip():
            pending.append("Document " + k)
    if card["source"]:
        url = urlsplit(card["source"])
        require(
            url.scheme == "https"
            and url.hostname
            and not (url.username or url.password or url.query or url.fragment),
            "Use a public HTTPS source URL without credentials or query parameters.",
        )
    expires = issued + timedelta(days=REVIEW_DAYS)
    if date.today() >= expires:
        blocked.append("Review expired. Issue a new kit and retest.")
    return blocked, pending, expires.isoformat()


def measurements(card, entries, folder):
    filename, _, goals = fixture(card["track"])
    require(
        intent.digest(goals) == card["protocol"],
        "Measurement protocol changed. Issue a new kit.",
    )
    require(
        fingerprint(folder / filename) == card["fixture_sha256"],
        "Issued calibration file changed.",
    )
    trials = []
    for e in entries:
        require(
            set(e) == {"artifact_sha256", "fixture_sha256", "trial", "measurements"}
            and all(e[k] == card[k] for k in ("artifact_sha256", "fixture_sha256")),
            "Observations belong to another tool or fixture.",
        )
        values = e["measurements"]
        require(
            isinstance(values, dict) and values.keys() == goals.keys(),
            "Use the provided measurement fields.",
        )
        rules = {
            k: {
                "target": v,
                "tolerance": 0.01
                if k.endswith("_mm3")
                else 0.001
                if k.endswith("_mm")
                else 0,
            }
            for k, v in goals.items()
        }
        trials.append(
            {
                "trial": e["trial"],
                "input_sha256": intent.digest(e),
                **intent.assess(values, rules),
            }
        )
    return trials


def benchmarks(card, entries, baseline):
    require(card["protocol"] == results.protocol(), "Benchmark protocol changed.")
    require(baseline is not None, "Choose a baseline submission.")
    identity = card["participant"]
    require(
        isinstance(identity, dict)
        and set(identity) == {"agent", "model", "skill"}
        and all(label(v) for v in identity.values()),
        "Fill in the expected candidate agent, model and skill.",
    )
    for e in [baseline, *entries]:
        results.validate(e)
    require(
        all(all(e[key] == identity[key] for key in identity) for e in entries),
        "Use the same candidate across repeats.",
    )
    require(
        baseline["trial"] not in [e["trial"] for e in entries],
        "Use a distinct baseline trial.",
    )
    cache = {}
    base = results.evaluate(baseline, _cache=cache)
    trials = []
    for e in entries:
        run = results.evaluate(e, _cache=cache)
        change = results.compare([base, run])["rows"][1]
        missed = [k for k in suite.TASKS if k not in run["summary"]["passed"]]
        trials.append(
            {
                "trial": e["trial"],
                "input_sha256": intent.digest(e),
                "ok": not missed,
                "technical": run["summary"]["technical"],
                "delta": change["delta"],
                "changes": change["changes"],
                "corrections": ["Resolve " + k for k in missed],
            }
        )
    return trials


def evaluate(path, artifact, inputs, baseline=None):
    card = intent.read(path)
    blocked, pending, expires = policy(card)
    require(
        fingerprint(artifact) == card["artifact_sha256"],
        "Candidate bytes changed. Reissue and retest.",
    )
    require(1 <= len(inputs) <= 8, "Supply one to eight observations.")
    entries = [intent.read(p) for p in inputs]
    ids = [e.get("trial") for e in entries]
    require(
        all(label(k) for k in ids) and len(set(ids)) == len(ids),
        "Use distinct trial IDs.",
    )
    previous = intent.read(baseline) if baseline is not None else None
    if card["track"] == "benchmark":
        trials = benchmarks(card, entries, previous)
    else:
        require(previous is None, "File probes use a regenerated Workshop baseline.")
        trials = measurements(card, entries, path.parent)
    if len(trials) < 2:
        pending.append("Repeat on a fresh station or in a clean process.")
    for t in trials:
        if not t["ok"]:
            blocked.append("Failed acceptance checks in " + t["trial"])
        if any(v["regressed"] for v in t.get("changes", {}).values()):
            blocked.append("Lost baseline checks in " + t["trial"])
    require(
        fingerprint(artifact) == card["artifact_sha256"]
        and intent.digest(intent.read(path)) == intent.digest(card),
        "Tool or review card changed during testing.",
    )
    return {
        "status": "blocked"
        if blocked
        else "pending"
        if pending
        else "ready_for_review",
        "candidate": card,
        "review_by": expires,
        "blocked": blocked,
        "pending": pending,
        "baseline_sha256": intent.digest(previous) if previous else card["protocol"],
        "trials": trials,
        "scope": "Operator-supplied evidence. Requires independent review before use. No installation, trust grant or project change.",
    }


def register(sub):
    group = sub.add_parser(
        "vet", help="test a tool through synthetic files without launching it"
    )
    actions = group.add_subparsers(dest="action", required=True)
    for action in ("init", "check"):
        p = actions.add_parser(action)
        if action == "init":
            p.add_argument("name")
            p.add_argument("--version", required=True)
            p.add_argument("--track", choices=TRACKS, required=True)
        else:
            p.add_argument("card", type=Path)
            p.add_argument("observations", nargs="+", type=Path)
            p.add_argument("--baseline", type=Path)
        p.add_argument("--artifact", type=Path, required=True)
        p.add_argument("--output", type=Path)
        p.add_argument("--json", action="store_true")
    inspect = actions.add_parser(
        "inspect-plugin",
        help="statically inspect an agent plugin directory and compare capabilities",
    )
    inspect.add_argument("directory", type=Path)
    inspect.add_argument("--json", action="store_true")


def run(args):
    if args.action == "inspect-plugin":
        report = compare_with_workshop(inspect_plugin(args.directory))
        if args.json:
            print(json.dumps(report, indent=2, allow_nan=False))
        else:
            print(_format_plugin_report(report))
        return 0
    if args.action == "init":
        files = issue(args.name, args.version, args.track, args.artifact)
        data = files["candidate.json"]
        status = 0
    else:
        data = evaluate(args.card, args.artifact, args.observations, args.baseline)
        files = {"decision.json": data, "index.html": render(data)}
        status = {"blocked": 1, "pending": 2, "ready_for_review": 0}[data["status"]]
    dest = write(files, "vet-" + args.action, args.output)
    if args.json:
        print(json.dumps({"directory": str(dest), **data}, indent=2))
    else:
        print(data.get("status", "Test kit prepared"), dest)
        for item in data.get("blocked", []) + data.get("pending", []):
            print("-", item)
    return status


def render(data):
    from .benchmark import report

    c = data["candidate"]
    title = escape(c["name"] + " · " + c["version"])
    body = f"<h1>{title}</h1><p>{escape(c['track'].upper())} · Review by {data['review_by']}</p>"
    body += f"<h2>{escape(data['status'].replace('_', ' ').capitalize())}</h2><p>{escape(data['scope'])}</p>"
    for section in ("blocked", "pending"):
        if data[section]:
            body += (
                "<h3>"
                + section.title()
                + "</h3><ul>"
                + "".join("<li>" + escape(v) + "</li>" for v in data[section])
                + "</ul>"
            )
    for trial in data["trials"]:
        body += (
            "<section><h2>"
            + escape(trial["trial"])
            + (" · Pass" if trial["ok"] else " · Failed")
            + "</h2>"
        )
        if "checks" in trial:
            body += "<table><tr><th>Measurement</th><th>Observed</th><th>Expected</th><th>Result</th></tr>"
            for row in trial["checks"]:
                body += f"<tr><td>{escape(row['field'])}</td><td>{row['observed']}</td><td>{escape(row['expected'])}</td><td>{'Pass' if row['passed'] else 'Fail'}</td></tr>"
            body += "</table>"
        else:
            body += f"<p>Technical {trial['technical']} / 70 · Change {trial['delta']:+g}</p>"
            body += "<pre>" + escape(json.dumps(trial["changes"], indent=2)) + "</pre>"
            body += "<p>" + escape(" · ".join(trial["corrections"])) + "</p>"
        body += "</section>"
    body += (
        "<h2>Candidate record</h2><pre>" + escape(json.dumps(c, indent=2)) + "</pre>"
    )
    css = Path(report.__file__).with_name("report.css").read_text(encoding="utf8")
    return f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Tool review · {title}</title><style>{css} pre{{white-space:pre-wrap;overflow-wrap:anywhere}} table{{display:block;overflow:auto}}</style><header>CAD Workshop · Tool review</header><main>{body}</main></html>'
