"""Offline design index. Only link fixed names from a checked revision."""

import base64
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from html import escape
from tempfile import TemporaryDirectory

from . import core, cutting, layout
from .parts.catalog import require
from .review import records

EXTRAS = {
    "cutting": ("Stock plan", set(cutting.FILES), set()),
    "templates": ("1:1 templates", {"templates.pdf"}, set()),
    "layout": ("Room layout", set(layout.FILES), set()),
    "ifc": ("IFC4", {"model.ifc", "elements.csv"}, {"framing.ifc"}),
    "miniature": (
        "Scale model",
        {"body.step", "body.stl", "body.3mf", "model.html", "review.svg"},
        {"roof.step", "roof.stl", "roof.3mf"},
    ),
}
LINKS = {
    "model.html": "Explore 3D",
    "templates.pdf": "Templates",
    "assembly.html": "Assembly HTML",
    "assembly.pdf": "Instructions",
    "drawings.pdf": "Drawing set",
    "plan.pdf": "Floor plan",
    "print.3mf": "3MF",
    "model.step": "STEP",
    "panels.dxf": "Panel DXF",
    "layout.pdf": "Layout PDF",
    "cutting.html": "Cut map",
    "model.ifc": "IFC model",
    "body.3mf": "Body 3MF",
    "roof.3mf": "Roof 3MF",
    "building.step": "Shell STEP",
    "plan.dxf": "Plan DXF",
}
ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError)


def outputs(dest, group, hashes, name, stage):
    files = {}
    blobs = {}
    for key, digest in hashes.items():
        path = records.regular(dest / key)
        blob = path.read_bytes()
        require(records.sha(blob) == digest, "Changed export")
        blobs[key] = blob
    for key, blob in blobs.items():
        if stage:
            file = stage / "exports" / name / group / key
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(blob)
            files[key] = file.relative_to(stage).as_posix()
        else:
            files[key] = f"../../projects/{name}/out/{dest.name}/{key}"
    return files


def extra(rec, group, directory, stage):
    label, required, optional = EXTRAS[group]
    if group == "cutting" and rec.kind == "wood":
        required = set(cutting.WOOD_FILES)
    raw = records.regular(records.regular(directory, True) / "checks.json").read_bytes()
    report = json.loads(raw)
    origin = report.get("source", report)
    require(
        all(origin.get(k) == v for k, v in rec.identity().items()), "Different source"
    )
    hashes = report["sha256"]
    require(
        isinstance(hashes, dict) and required <= set(hashes) <= required | optional,
        "Unexpected output files",
    )
    if group == "layout":
        src = records.regular(rec.folder / "src", True)
        require(
            records.sha(records.regular(src / "layout.toml").read_bytes())
            == hashes["layout.toml"],
            "Layout changed",
        )
    if group == "cutting":
        # The stock price file may have changed since the layout was saved.
        _, checked = cutting.validate(rec.folder)
        require(checked == report, "Stock settings changed")
    subtitle = {
        "cutting": f"{report['stock_count']} {report['format']}s · {report['currency']} {report['estimated_cost']:.2f}"
        if group == "cutting"
        else "",
        "layout": f"{report.get('items')} items · {len(report.get('findings', []))} conflicts",
        "miniature": str(report.get("scale")),
        "ifc": "mm",
        "templates": f"{report.get('paper', '').upper()} · full size",
    }[group]
    if group == "cutting" and rec.kind == "wood":
        subtitle = f"{report['boards']['stock_count']} boards · {report['sheets']['stock_count']} sheets · {report['currency']} {report['estimated_cost']:.2f}"
    files = outputs(
        directory,
        group,
        {**hashes, "checks.json": records.sha(raw)},
        rec.folder.name,
        stage,
    )
    return dict(
        title=label,
        subtitle=subtitle,
        files=files,
        revision=directory.name,
        warning=report.get("passed") is False,
    )


def snapshot(name, stage, previews, root):
    row = {
        "name": name,
        "kind": "unknown",
        "state": "Check files",
        "count": 0,
        "warnings": [],
        "groups": [],
    }
    try:
        folder = records.regular(root / name, True)
        row["kind"] = records.kind_of(folder)
        design = core.read_toml(folder / "design.toml")
        require(design.get("name") == name, "Project identity mismatch")
        try:
            revisions = records.history(folder)
        except ValueError as exc:
            if "Run cad build" in str(exc):
                row["state"] = "Unbuilt"
                return row
            raise
        row["count"] = len(revisions)
        rev = records.regular(folder / "out" / revisions[-1], True)
        if (
            records.regular(rev / "design.toml").read_bytes()
            != (folder / "design.toml").read_bytes()
        ):
            row["state"] = "Rebuild"
            return row
        rec = records.read(folder)
        info = records.describe(rec)
        main = outputs(
            rec.directory,
            "design",
            {**rec.report["sha256"], "checks.json": rec.digest},
            name,
            stage,
        )
        row["groups"].append(
            dict(title="Design", subtitle="", files=main, revision=rec.directory.name)
        )
        previews[name] = rec.files["review.svg"]
        row["revision"] = rec.directory.name
        row["metrics"] = info["metrics"]
        blocking_findings = [
            item for item in info["findings"] if item.get("code") != "CONCEPT_ONLY"
        ]
        row["warnings"].extend(
            f"{e['location']} · {e['action']}" for e in blocking_findings
        )
        dirs = list((folder / "out").iterdir())
        for group in EXTRAS:
            latest = max(
                (
                    p
                    for p in dirs
                    if re.fullmatch(group + r"-\d{8}-\d{6}-\d{6}Z", p.name)
                ),
                key=lambda p: p.name,
                default=None,
            )
            if latest is not None:
                try:
                    details = extra(rec, group, latest, stage)
                    row["groups"].append(details)
                    if details["warning"]:
                        row["warnings"].append("Check layout conflicts.")
                except ERRORS:
                    row["warnings"].append(
                        f"Refresh {EXTRAS[group][0].lower()} before use."
                    )
        row["state"] = "Review" if row["warnings"] else "Current"
        return row
    except ERRORS:
        row["groups"] = []
        return row


def links(group):
    anchors = []
    for key, url in group["files"].items():
        anchors.append(f'<a href="{escape(url)}">{escape(key)}</a>')
    subtitle = escape(group["subtitle"])
    return f'<details><summary>{escape(group["title"])} <span>{subtitle}</span></summary><div class="links">{"".join(anchors)}</div></details>'


def card(row, stage, previews):
    name = escape(row["name"])
    kind = escape(row["kind"])
    state = escape(row["state"])
    groups = row["groups"]
    count = row["count"]
    tag = "ok" if state == "Current" else "attention"
    top = f"""<article data-kind="{kind}" data-state="{state}" data-name="{name}">
    <div class="pad"><div class="line"><b>{kind}</b><span class="tag {tag}">{state}</span></div>
    <h2>{name}</h2>"""
    if not groups:
        return (
            top
            + f"<p>Check design.toml and run</p><code>cad build {name}</code></div></article>"
        )
    files = groups[0]["files"]
    url = files["review.svg"]
    src = (
        url
        if stage
        else "data:image/svg+xml;base64,"
        + base64.b64encode(previews[name]).decode("ascii")
    )
    m = row["metrics"]
    size = " × ".join(
        f"{float(v):g}" for v in (m.get("envelope_mm") or m.get("size_mm", []))
    )
    if kind in ("plan", "building"):
        spec = (
            f"{m['net_m2']:.2f} m² net · {m['rooms']} room"
            + ("s" if m["rooms"] != 1 else "")
            + f" · 1:{m['scale']}"
        )
    elif kind == "architecture":
        spec = f"{m['storeys']} storeys · {m['net_m2']:.2f} m² net · {m['drawing_pages']} sheets"
    elif kind == "wood":
        spec = f"{escape(m['family'])} · {m['pieces']} pieces · {m['operations']} operations"
    elif kind == "cabinet":
        spec = f"{m['panels']} panels · {m['shelves']} shelves · {m['estimated_mass_kg']:.1f} kg"
    elif kind == "profile":
        spec = (
            f"{m['holes']} bores · {m['thickness_mm']:g} mm thick · {m['scale']:g}× XY"
        )
    elif kind == "custom":
        spec = f"{m['filament_g']:g} g · {m['time_min']:g} min · {escape(str(m['currency']))} {m['total_cost']:.2f} est."
    else:
        spec = f"{escape(m['part'])} · {escape(m['hardware'])} · {m['min_wall_mm']:.2f} mm min. wall"
    buttons = []
    for group in groups:
        for key, title in LINKS.items():
            if key in group["files"]:
                if key == "model.html" and group is not groups[0]:
                    title = "Scale model"
                buttons.append(f'<a href="{escape(group["files"][key])}">{title}</a>')
                break
    if kind == "architecture":
        buttons.extend(
            [
                f'<a href="{files["drawings.pdf"]}">Sheets</a>',
                f'<a href="{files["model.ifc"]}">IFC4</a>',
            ]
        )
    if kind == "wood":
        buttons.insert(1, f'<a href="{files["assembly.pdf"]}">Instructions</a>')
        if "assembly.html" in files:
            buttons.insert(1, f'<a href="{files["assembly.html"]}">Assembly HTML</a>')
    alerts = "".join(f'<p class="warn">{escape(s)}</p>' for s in row["warnings"])
    return (
        top
        + f"""<p>{size} mm</p></div>
    <a class="drawing" href="{url}"><img alt="{name} drawing" src="{src}"></a>
    <div class="pad"><strong>{spec}</strong>
    <nav>{"".join(buttons)}</nav>{alerts}
    {"".join(links(g) for g in groups)}
    <small>{count} build{"s" if count != 1 else ""} &nbsp; / &nbsp; {row["revision"]}</small></div></article>"""
    )


SCRIPT = """const find=document.querySelector('input'), kind=document.querySelector('#kind'), attention=document.querySelector('#state');
function refresh(){
 let n=0;
 for(const card of document.querySelectorAll('article')){
   const data=card.dataset;
   card.hidden=!(data.name.includes(find.value.trim().toLowerCase())&&(!kind.value||data.kind===kind.value)&&(!attention.checked||data.state!=='Current'));
   if(!card.hidden)n++;
 }
 document.querySelector('output').textContent=n+' shown';
 document.querySelector('#empty').hidden=!!n;
}
for(const control of [find,kind,attention]) control.addEventListener('input',refresh);
refresh();"""


def render(rows, created, stage, previews):
    style = Path(__file__).with_name("desk.css").read_text(encoding="utf8")
    key = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode("ascii")
    options = "".join(
        f'<option value="{kind}">{kind.title()}</option>'
        for kind in sorted({r["kind"] for r in rows})
    )
    checked = sum(r["state"] == "Current" for r in rows)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' data: file:; style-src 'unsafe-inline'; script-src 'sha256-{key}'">
<title>Project index · CAD Workshop</title><style>{style}</style>
<header><div class="wrap line"><div><i>◩</i> CAD WORKSHOP</div><span>{"PORTABLE" if stage else "LOCAL"} &nbsp; / &nbsp; {created}</span></div></header>
<main class="wrap"><h1>Project index</h1>
<p>{checked} current &nbsp; · &nbsp; {len(rows) - checked} need attention &nbsp; · &nbsp; Snapshot of saved builds. Check fit, stock and site conditions before use.</p>
<div class="tools"><input type="search" aria-label="Find a project" placeholder="Find a project…">
<select id="kind" aria-label="Project type"><option value="">All project types</option>{options}</select>
<label><input id="state" type="checkbox"> Needs attention</label><output aria-live="polite"></output></div>
<section class="grid">{"".join(card(r, stage, previews) for r in rows)}</section>
<p id="empty" hidden>No matching projects.</p>
<footer>Click a drawing to open it at full size. Expand a file group to see every export. Verify the latest design with <code>cad validate NAME</code> before handoff.</footer></main><script>{SCRIPT}</script></html>"""


def build(names=(), portable=False, *, sample_root=None):
    require(names or not portable, "Name the projects to include in a portable index")
    require(sample_root is None or portable, "Samples require copied outputs")
    home = core.ROOT if sample_root else core.data_root()
    root = records.regular(sample_root or home / "projects", True)
    if not names:
        names = []
        for p in root.iterdir():
            try:
                core.valid_name(p.name)
                if records.regular(p, True).joinpath("design.toml").exists():
                    names.append(p.name)
            except (OSError, ValueError):
                continue
        names.sort()
    for name in names:
        core.valid_name(name)
    require(len(set(names)) == len(names), "Duplicate project")
    out = home / "out"
    out.mkdir(exist_ok=True)
    records.regular(out, True)
    now = datetime.now(UTC)
    dest = out / now.strftime("dashboard-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / "index"
        stage.mkdir()
        export = stage if portable else None
        previews = {}
        rows = [snapshot(name, export, previews, root) for name in names]
        if portable:
            require(
                all(r["groups"] for r in rows),
                "Build and check each selected project before copying exports",
            )
        page = render(rows, now.strftime("%d %b %Y · %H:%M UTC"), export, previews)
        (stage / "index.html").write_text(page, encoding="utf8")
        stage.rename(dest)
    return dest, rows


def register(sub):
    p = sub.add_parser("dashboard", help="build a private project index")
    p.add_argument("projects", nargs="*")
    p.add_argument(
        "--portable",
        action="store_true",
        help="include checked design files and exports for named projects",
    )
    p.add_argument("--json", action="store_true")


def run(args):
    dest, rows = build(args.projects, args.portable)
    if args.json:
        print(json.dumps(dict(directory=str(dest), projects=rows), indent=2))
    else:
        print(f"{len(rows)} local projects")
        print(dest / "index.html")
    return 0


def showcase():
    """Build disposable examples. Keep only the portable portfolio."""
    from . import bim, miniature
    from .parts.catalog import DEFAULT_PROFILE

    examples = {
        "garden-shop": "building",
        "bookcase": "cabinet",
        "enclosure": "custom",
        "corner-office": "plan",
        "mounting-plate": "part",
    }
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "samples"
        for name, kind in examples.items():
            folder = core.new_project(
                kind, name, base=root, part="plate" if kind == "part" else None
            )
            engine = core.workflow(kind)
            if kind == "part":
                engine.build(folder, DEFAULT_PROFILE)
            else:
                engine.build(folder)
            engine.validate(folder)
            if kind in ("cabinet", "building"):
                cutting.build(folder)
            if kind in ("plan", "building"):
                layout.build(folder, True)
                bim.export(folder)
                miniature.build(folder, profile_name=DEFAULT_PROFILE)
        dest, rows = build(list(examples), portable=True, sample_root=root)
        require(all(r["state"] == "Current" for r in rows), "Example check failed")
    return dest / "index.html"
