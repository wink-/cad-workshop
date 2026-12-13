"""Self-contained evidence for visual inspection and future regression checks."""

import csv
from base64 import b64encode
from html import escape
from io import StringIO
from pathlib import Path

from .. import intent
from ..parts.catalog import require
from . import fixtures, score, station

NAMES = {
    "enclosure": "Printed enclosure",
    "workbench": "Shop workbench",
    "shed": "Shed framing",
    "garage": "Garage and loft",
}
LABELS = {
    "startup": "Process startup",
    "preview": "Start to first image",
    "first_render": "First render",
    "warm_render": "Repeat render",
    "iteration": "Edit, save and render",
    "restore": "Restore camera",
    "inspect": "Read geometry",
    "rss_mib": "Peak sampled RSS",
    "wall": "Whole worker",
    "system_used_mib": "Peak system RAM in use",
    "used_mib": "Peak GPU memory",
    "busy_pct": "Peak GPU engine activity",
}


def changes(before, after):
    same = (
        before["device"] == after["device"]
        and before["gpu"] == after["gpu"]
        and before["candidate"]["protocol"] == after["candidate"]["protocol"]
    )
    regressions = []
    delta = {}
    if (
        before["passed_pairs"] * after["requested_pairs"]
        > after["passed_pairs"] * before["requested_pairs"]
    ):
        regressions.append("Lower pass rate")

    def passed(run, name):
        return sum(p["ok"] for p in run["pairs"] if p["case"] == name)

    for name in fixtures.CASES:
        if (
            passed(before, name) * after["requested_pairs"]
            > passed(after, name) * before["requested_pairs"]
        ):
            regressions.append("Lost " + name)
    for key in ("preview", "iteration", "rss_mib"):
        for arm in station.ENGINES:
            if not (before["summary"] and after["summary"]):
                continue
            a = before["summary"][key][arm]
            b = after["summary"][key][arm]
            require(a > 0, "Baseline value must be positive.")
            value = round(100 * (b / a - 1), 2)
            delta[arm + "_" + key] = value
            if same and value > 10:
                regressions.append(arm + " " + key + " increased by more than 10%")
    return {
        "before": before["manifest_sha256"],
        "after": after["manifest_sha256"],
        "same_device_profile": same,
        "median_change_pct": delta,
        "regressions": regressions,
        "note": "Check station, driver and workload before interpreting timing. Cross-device timings are descriptive only.",
    }


def csv_file(result):
    s = StringIO(newline="")
    out = csv.writer(s)
    out.writerow(
        [
            "scene",
            "round",
            "engine",
            "device",
            "passed",
            "objects",
            "error_mm",
            *[k if k == "rss_mib" else k + "_ms" for k in score.METRICS],
            "first_ssim",
            "warm_ssim",
            "first_mae",
            "warm_mae",
        ]
    )
    for pair in result["pairs"]:
        for arm in station.ENGINES:
            row = pair.get(arm, {})
            g = row.get("geometry", {})
            out.writerow(
                [
                    pair["case"],
                    pair["round"],
                    arm,
                    result["device"],
                    pair["ok"],
                    g.get("count"),
                    g.get("max_error_mm"),
                    *[row.get("metrics", {}).get(k) for k in score.METRICS],
                    *[
                        pair["images"].get(view, {}).get(m)
                        for m in ("ssim", "mae")
                        for view in ("first", "warm")
                    ],
                ]
            )
    return s.getvalue()


def metric(value, key):
    if value is None:
        return "—"
    if key == "busy_pct":
        return f"{value:.1f}%"
    return f"{value:.1f} MiB" if key.endswith("_mib") else f"{value / 1000:.3f} s"


def table(summary, full=True, arms=station.ENGINES):
    rows = ""
    first, second = arms
    labels = ("Blender", "Baku") if arms == station.ENGINES else arms
    for k, v in summary.items():
        if not full and k not in ("preview", "iteration", "rss_mib"):
            continue
        pct = v.get("paired_change_pct")
        change = (
            "—"
            if pct is None
            else f'<span class="{"more" if pct > 0 else "less"}">{pct:+.1f}%</span>'
        )
        rows += f"<tr><th>{LABELS[k]}</th><td>{metric(v[first], k)}</td><td>{metric(v[second], k)}</td><td>{change}</td></tr>"
    return (
        f'<div class="scroll"><table><thead><tr><th>Measurement</th><th>{escape(labels[0])}</th><th>{escape(labels[1])}</th><th>Paired Δ</th></tr></thead><tbody>'
        + rows
        + "</tbody></table></div>"
    )


def html(root, result):
    css = Path(__file__).with_name("lab.css").read_text("utf8")
    data = intent.read(root / "campaign.json")
    require(intent.digest(data) == result["manifest_sha256"], "Campaign changed.")
    receipts = {r["key"]: r["files"] for r in data["trials"]}
    pairs = result["pairs"]
    status = result["status"].replace("_", " ").title()
    ok = result["passed_pairs"]
    device = escape(result["device"])
    versions = [
        escape(
            next(
                (p[arm]["version"] for p in pairs if "version" in p.get(arm, {})),
                "unavailable",
            )
        )
        for arm in station.ENGINES
    ]
    body = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Blender and Baku · Workshop lab</title><style>{css}</style>
    <main><header>CAD WORKSHOP &nbsp; / &nbsp; 18 <span>RENDER LAB &nbsp; · &nbsp; {device}</span></header>
    <h1>Blender and Baku</h1>
    <p>Stock Blender {versions[0]} with the Workshop bridge &nbsp; / &nbsp; Baku 0.6.0 with Blender {versions[1]} over MCP</p>
    <div class="summary"><div><strong>{ok} / {result["requested_pairs"]}</strong>Pairs passed</div>
    <div><strong>{sum(s["objects"] for s in data["scenes"].values())}</strong>Scene components</div><div><strong>{status}</strong>Adoption review</div></div>
    <h2>{escape(result["recommendation"])}</h2>
    <p>Each pair starts two isolated processes with the same file. Each process renders one view, changes camera, saves and renders again. Then it restores the camera after a deliberate change and reopens the save.</p>"""
    if result["summary"]:
        body += table(result["summary"])
        body += """<p>Times and memory are medians across passing pairs. Paired Δ is the median of the individual Baku changes relative to Blender. Negative values indicate less time or memory. The two engine versions can also affect these numbers.</p>"""
    else:
        body += "<p>No complete passing pair. Performance comparison withheld.</p>"
    body += scenes(root, result, data, receipts, station.ENGINES)
    body += "<h2>Checks and limits</h2><ul>"
    for msg in result["blocked"] + result["pending"]:
        body += "<li>" + escape(msg) + "</li>"
    body += """</ul><p>Each saved scene is checked for IDs, vertex and face counts, material names, metric units and component bounds within 0.01 mm. Both images must have visible contrast, differ between cameras and match the other renderer at SSIM ≥ 0.95 and mean channel error ≤ 8. These tests do not certify solid geometry or artistic quality.</p>
    <p>Cycles · 640 × 400 · 24 samples · four render threads · fixed seed · no denoising. RSS is sampled every 50 ms across the worker processes and can include shared pages more than once. Restore uses a saved file in stock Blender and a snapshot in Baku. Setup of the common input file is excluded. No language model, tokens or provider fees were measured.</p>"""
    body += f"<footer>Review by {escape(result['review_by'])} &nbsp; / &nbsp; Workshop render 18.1 &nbsp; / &nbsp; {escape(result['manifest_sha256'][:12])}</footer></main></html>"
    return body


def scenes(root, result, data, receipts, arms):
    body = ""
    pairs = result["pairs"]
    for name in fixtures.CASES:
        items = [p for p in pairs if p["case"] == name]
        if not items:
            continue
        obj = data["scenes"][name]["objects"]
        body += f'<section><p class="meta">{obj} COMPONENT{"S" if obj != 1 else ""} &nbsp; / &nbsp; {sum(p["ok"] for p in items)} OF {len(items)} PAIRS PASSED</p><h2>{NAMES[name]}</h2>'
        choice = next((x for x in items if x["images"]), None)
        if choice:
            n = choice["round"]
            for view in ("first", "warm"):
                if view == "warm":
                    body += "<details><summary>Compare the second camera</summary>"
                body += '<div class="grid">'
                for arm in arms:
                    key = f"{name}/{n}-{arm}"
                    filename = view + ".png"
                    png = score.load(root / key, filename, receipts[key][filename])
                    img = b64encode(png).decode("ascii")
                    label = arm.title() if arms == station.ENGINES else arm
                    body += f'<figure><img alt="{arm} {view} view of {name}" src="data:image/png;base64,{img}"><figcaption>{label} · Round {n}</figcaption></figure>'
                measurement = choice["images"][view]
                body += f"</div><p>Structural similarity {measurement['ssim']:.5f} &nbsp; · &nbsp; Mean absolute channel error {measurement['mae']:.3f} / 255</p>"
                if view == "warm":
                    body += "</details>"
        if result["by_case"][name]:
            body += table(result["by_case"][name], arms != station.ENGINES, arms)
        body += "</section>"
    return body


def device_html(root, result):
    data = intent.read(root / "campaign.json")
    require(intent.digest(data) == result["manifest_sha256"], "Campaign changed.")
    css = Path(__file__).with_name("lab.css").read_text("utf8")
    receipts = {r["key"]: r["files"] for r in data["trials"]}
    device = result["device"]
    arms = ("CPU", device)
    pairs = result["pairs"]
    passed = [p for p in pairs if p["ok"]]
    body = f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Stock Blender · CPU and {device}</title><style>{css}</style>
    <main><header>CAD WORKSHOP &nbsp; / &nbsp; 18.1 <span>STOCK BLENDER</span></header>
    <h1>CPU and {device}</h1>
    <p>Blender {escape(result["version"] or "unavailable")} · Cycles · 640 × 400 · 24 samples · four threads · seed 18 · denoising off</p>
    <div class="summary"><div><strong>{len(passed)} / {result["requested_pairs"]}</strong>Pairs passed</div>
    <div><strong>{sum(s["objects"] for s in data["scenes"].values())}</strong>Scene components</div>
    <div><strong>{result["status"].title()}</strong>Device comparison</div></div>"""
    if passed:
        worst = max(p[a]["geometry"]["max_error_mm"] for p in passed for a in arms)
        similarity = min(v["ssim"] for p in passed for v in p["images"].values())
        error = max(v["mae"] for p in passed for v in p["images"].values())
        body += f"""<p>Passing pairs preserved component IDs, mesh counts, materials, units and bounds.
        Maximum bounds difference was {worst:.6f} mm. Minimum SSIM was {similarity:.6f} and maximum mean channel error was {error:.4f} / 255.
        Both processes rejected a missing camera, recovered the saved view and reopened the scene.</p>"""
        body += table(result["summary"], arms=arms)
        body += f"""<p>Each column gives the median over passing pairs. Paired Δ is the median percentage change from CPU to {device} within each pair.
        Negative time changes mean faster results. A dash means no measurement or no comparison.
        Memory and activity are per-run peaks. System RAM includes other applications.</p>"""
    for pair in pairs:
        if not pair["ok"]:
            body += f"<p>Inspect {NAMES[pair['case']]} round {pair['round']} in results.json.</p>"
    body += scenes(root, result, data, receipts, arms)
    body += f"""<p>Each process opens the same scene for its pair. The repeat render follows a camera edit and save.
    Device verification uses both Cycles path tracing reports. Preview timing excludes common scene preparation.
    These visual checks do not certify engineering accuracy.</p>
    <footer>Campaign SHA-256 &nbsp; / &nbsp; {result["manifest_sha256"][:12]}</footer></main></html>"""
    return body


def files(root, result):
    return {
        "index.html": html(root, result),
        "decision.json": result,
        "candidate.json": result["candidate"],
        "trials.csv": csv_file(result),
    }
