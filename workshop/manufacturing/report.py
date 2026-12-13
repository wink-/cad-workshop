"""Offline review pages. Only packaged, fixed scripts run in the browser."""

from base64 import b64encode
from html import escape
from pathlib import Path
from urllib.parse import quote

from .. import evidence
from . import PROCESSES

ICONS = {
    "fdm": "M4 3H20L16 10H8ZM10 10V13L12 15L14 13V10M3 21H21M6 18H18",
    "multimaterial": "M12 3L22 8L12 13L2 8ZM2 12L12 17L22 12M2 16L12 21L22 16",
    "cnc": "M3 3H21M8 3V8L10 10V15L12 17L14 15V10L16 8V3M3 14V21H21V14H17M7 14H3",
    "laser": "M7 3H17L14 9H10ZM12 9V17M5 12L8 15M19 12L16 15M2 20H10M14 20H22",
    "sheetmetal": "M4 4L12 8V14L20 18L13 22L5 18L4 4ZM12 8L19 4V12L22 14L20 18M8 16L12 14",
    "router": "M3 4H21V20H3ZM7 9L9 7H15L17 9V15L15 17H9L7 15Z",
    "drawing": "M3 7H16V20H3ZM7 13H12M9.5 10.5V15.5M3 2V4M16 2V4M3 3H16M20 7V20M19 7H21M19 20H21",
}
LOGO = '<svg width="36" height="38" viewBox="0 0 36 38" fill="none" stroke="#fac65b" stroke-width="2" stroke-linejoin="round"><path d="M18 2 34 11V28L18 36 2 28V11ZM2 11 18 20 34 11M18 36V20M10 6 26 15V23L18 27 10 23V15L26 6"/></svg>'


def page(folder, title, body, keys=()):
    nav = "".join(
        f'<a href="#{key}" data-route="{key}"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="{ICONS[key]}"/></svg>{PROCESSES[key][1]}</a>'
        for key in keys
    )
    shell = Path(__file__).with_name("report.html").read_text(encoding="utf8")
    chrome = (
        f"<header>{LOGO}<div>CAD Workshop<small>Manufacturing</small></div></header>"
    )
    if nav:
        chrome = f'<aside>{chrome}<div class="menu-label">Process library</div><nav>{nav}</nav><p class="note">Reference designs<br>Local review &nbsp; / &nbsp; mm</p></aside>'
    markup = (
        shell.replace("{{TITLE}}", escape(title))
        .replace("{{MODE}}", "library" if keys else "single")
        .replace("{{CHROME}}", chrome)
        .replace("{{BODY}}", body)
    )
    (folder / "index.html").write_text(markup, encoding="utf8")


def bullets(lines):
    return "<ul>" + "".join(f"<li>{escape(text)}</li>" for text in lines) + "</ul>"


def docs(stage, prefix):
    links = []
    paths = sorted(
        p.relative_to(stage).as_posix()
        for p in stage.rglob("*")
        if p.is_file()
        and p.name not in ("package.zip", "index.html")
        and p != stage / "checks.json"
    )
    for path in sorted(
        paths + ["checks.json"], key=lambda p: (Path(p).suffix in {".json", ".toml"}, p)
    ):
        ext = Path(path).suffix[1:].upper()
        links.append(
            f'<a href="{prefix + quote(path)}" download><b>{escape(ext)}</b><span>{escape(path)}</span>↓</a>'
        )
    return '<div class="files">' + "".join(links) + "</div>"


def panel(stage, meta, result, prefix=""):
    key = meta["process"]
    source = meta["source"]
    title = PROCESSES[key][1]
    image = b64encode((stage / "preview.svg").read_bytes()).decode("ascii")
    settings = escape((stage / "settings.toml").read_text(encoding="utf-8-sig"))
    warning = ""
    if result.get("warnings"):
        warning = (
            '<div class="warn"><strong>Review required</strong>'
            + bullets(result["warnings"])
            + "</div>"
        )
    links = (
        '<a class="action" href="' + prefix + 'folded.html">Inspect in 3D</a>'
        if key == "sheetmetal"
        else ""
    )
    if prefix:
        links += f'<a class="action" href="{prefix}package.zip" download="{key}-package.zip">↓ &nbsp; Download ZIP</a>'
    metrics = "".join(
        f"<div><dt>{escape(label)}</dt><dd>{v:.6g}</dd></div>"
        for label, v in result["metrics"].items()
    )
    assumptions = (
        '<div class="cols"><div><h3>Assumptions</h3>'
        + bullets(result["assumptions"])
        + "</div><div><h3>Limits</h3>"
        + bullets(result["limitations"])
        + "</div></div>"
    )
    tabs = [
        ("Files", docs(stage, prefix)),
        (f"Checks ({len(result['checks'])})", bullets(result["checks"])),
        ("Assumptions", assumptions),
        ("Settings", f"<pre>{settings}</pre>"),
    ]
    names = "".join(
        f'<button type="button" data-tab="{n}" aria-pressed="{str(n == 0).lower()}">{label}</button>'
        for n, (label, _) in enumerate(tabs)
    )
    panes = "".join(
        f'<div class="pane" data-pane="{n}"><h3>{label}</h3>{content}</div>'
        for n, (label, content) in enumerate(tabs)
    )
    kind = source["kind"]
    project = escape(source["project"])
    caption = "Reference project" if meta["sample"] else "Project"
    return f"""<article id="{key}">
    <div class="heading"><div><small>{caption} &nbsp; / &nbsp; {project} &nbsp; / &nbsp; {kind}</small>
    <h1>{title}</h1></div><div class="actions">{links}</div></div>
    <div class="layout">
    <section class="drawing"><div class="bar"><h2>Geometry review</h2>
    <a class="zoom" href="{prefix}preview.svg">Enlarge &nbsp; ⤢</a></div>
    <a class="zoom" href="{prefix}preview.svg"><img src="data:image/svg+xml;base64,{image}" alt="{title} • {project}"></a></section>
    <section class="numbers"><div class="bar"><h2>Job summary</h2><span class="badge">✓ Files checked</span></div>
    <dl>{metrics}</dl></section></div>
    {warning}
    <section class="info"><div class="tabs">{names}</div>{panes}</section>
    <footer><p>Confirm dimensions, tolerances, materials and equipment setup before fabrication. Machine operation stays with the operator.</p>
    CAD Workshop {escape(meta["workshop"]["version"])} &nbsp; / &nbsp; {escape(source["revision"])} &nbsp; / &nbsp; {escape(meta["created_utc"])}</footer></article>"""


def write(stage, meta, result):
    page(stage, PROCESSES[meta["process"]][1], panel(stage, meta, result))


def overview(stage, rows):
    keys = [row["process"] for row in rows]
    body = []
    for key in keys:
        folder = stage / key
        body.append(
            panel(
                folder,
                evidence.read(folder / "source.json"),
                evidence.read(folder / "results.json"),
                key + "/",
            )
        )
    page(stage, "Manufacturing", "".join(body), keys)
