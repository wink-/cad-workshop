"""Offline reports. Render agent strings as text and drawings only as images."""

import json
from html import escape
from pathlib import Path

from . import results, suite


def text(value):
    if value is None:
        return "—"
    return escape(
        value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    )


def page(title, body):
    css = Path(__file__).with_name("report.css").read_text(encoding="utf8")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{text(title)} · CAD Workshop</title><style>{css}</style></head><body>
<header><div><b>CAD Workshop</b><span>Benchmark / {suite.VERSION}</span></div></header>
<main><h1>{text(title)}</h1>{body}</main></body></html>"""


def table(head, rows):
    return (
        '<div class="scroll"><table><thead><tr>'
        + "".join(f"<th>{text(k)}</th>" for k in head)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join(f"<td>{text(v)}</td>" for v in row) + "</tr>"
            for row in rows
        )
        + "</tbody></table></div>"
    )


def identity(entry):
    return " · ".join(text(entry[k]) for k in ("agent", "model", "skill", "trial"))


def drawing(run, key):
    case = run["cases"][key]
    if not case["drawing"]:
        return '<div class="missing">No validated preview</div>'
    return f'<img alt="{text(suite.TASKS[key][0])}" src="data:image/svg+xml;base64,{text(case["drawing"])}">'


def card(run, blind=False):
    s = run["summary"]
    if blind:
        body = f"""<p>Give each sheet one point per criterion met. Use 0 for missing drawings.
Record the totals in ratings.json. This review belongs to {text(run["sha256"][:12])}.</p>
<ol>{"".join(f"<li>{text(r)}</li>" for r in results.RUBRIC)}</ol>"""
    else:
        total = sum(len(case["checks"]) for case in run["cases"].values())
        passed = sum(
            c["passed"] for case in run["cases"].values() for c in case["checks"]
        )
        body = f"""<p>{identity(run["entry"])} · v{text(run["release"])} · {text(run["platform"])}</p>
        <div class="summary"><div><small>Technical</small><b>{s["technical"]} / 70</b></div>
        <div><small>Challenges passed</small><b>{len(s["passed"])} / 6</b></div>
        <div><small>Checks passed</small><b>{passed} / {total}</b></div>
        <div><small>Overall</small><b>{text(s["overall"])} / 100</b></div></div>"""
        if run["reference"]:
            body += "<p>Unranked positive control. This checks the engine and scoring rules. No agent participated.</p>"
        elif not s["qualified"]:
            body += "<p>Unranked. All six cases must pass and all five scores must be present.</p>"
        body += table(
            ["Criterion", "Points", "Maximum"],
            [
                (axis.title(), s["points"][axis], cap)
                for axis, cap in results.WEIGHTS.items()
            ],
        )
        body += f"""<p>Reported time (s) · {text(run["entry"]["seconds"])} &nbsp; Cost (USD) · {text(run["entry"]["cost_usd"])}
        &nbsp; Separate evaluation time (s) · {text(run["evaluation_seconds"])}</p>
        <p class="code">Report SHA-256 · {text(run["sha256"])}</p>"""
    body += '<div class="grid">'
    for i, key in enumerate(suite.TASKS, 1):
        case = run["cases"][key]
        passed = s["scores"][key]["passed"]
        status = (
            ""
            if blind
            else '<span class="pass">Passed</span>'
            if passed
            else '<span class="fail">Review</span>'
        )
        body += f"""<article><div class="heading"><small>{i:02d} / {key}</small>{status}</div>
        <h2>{text(suite.TASKS[key][0])}</h2>{drawing(run, key)}
        <p>{text(run["entry"]["captions"][key]) or "No caption supplied."}</p>"""
        if blind:
            body += f"<p>{text(suite.TASKS[key][2])}</p>"
        else:
            if case.get("error"):
                body += f'<p class="fail">{text(case["error"])}</p>'
            elif case["checks"]:
                body += f"<details {'' if passed else 'open'}><summary>{len(case['checks'])} checks · {s['scores'][key]['accuracy']}% accuracy · {s['scores'][key]['manufacturability']}% fabrication</summary>"
                body += (
                    table(
                        ["Check", "Observed", "Expected", "Result"],
                        [
                            (
                                c["label"],
                                c["actual"],
                                c["expected"],
                                "Pass" if c["passed"] else "Fail",
                            )
                            for c in sorted(case["checks"], key=lambda c: c["passed"])
                        ],
                    )
                    + "</details>"
                )
        body += "</article>"
    return page(
        "Visual review"
        if blind
        else "Reference run"
        if run["reference"]
        else "Trial results",
        body
        + "</div><footer>Digital design checks only. Verify physical fit, safety and construction details independently.</footer>",
    )


def comparison(comp):
    rows = comp["rows"]
    body = f"<p>Baseline · {identity(rows[0])}</p>"
    body += table(
        [
            "Trial",
            "Agent / model",
            "Skill",
            "Passed",
            "Technical / 70",
            "Δ",
            "Visual / 15",
            "Seconds",
            "USD",
            "Overall / 100",
            "Rank",
        ],
        [
            (
                r["trial"],
                r["agent"] + " / " + r["model"],
                r["skill"],
                str(len(r["summary"]["passed"])) + "/6",
                r["summary"]["technical"],
                r["delta"],
                r["summary"]["points"]["visual"],
                r["seconds"],
                r["cost_usd"],
                r["summary"]["overall"],
                r["rank"],
            )
            for i, r in enumerate(rows)
        ],
    )
    body += "<p>Only complete trials with every technical check passing are ranked. Missing measurements are shown as dashes.</p>"
    for r in rows[1:]:
        body += f"<article><h2>{identity(r)}</h2>"
        if r["different_engine"]:
            body += "<p>Engine fingerprints differ. Treat the engine change as a possible cause.</p>"
        diffs = [
            (key, action, name)
            for key, diff in r["changes"].items()
            for action, labels in diff.items()
            for name in labels
        ]
        body += (
            table(["Challenge", "Change", "Check"], diffs)
            if diffs
            else "<p>No change in passed checks.</p>"
        ) + "</article>"
    return page("Trial comparison", body)
