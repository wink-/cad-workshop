"""Local, printable study notes with relative links and escaped project data."""

from html import escape
from urllib.parse import quote

TITLES = {
    "structural": "Stress and deflection",
    "optimization": "Plate thickness",
    "motion": "Door motion",
    "airflow": "Air through a bore",
    "thermal": "Heat through walls",
    "energy": "Heating and cooling",
    "solid_thermal": "3D solid heat transfer",
    "circuit": "Circuit & PCB power",
}


def page(folder, title, content, nav=""):
    css = """
*{box-sizing:border-box}body{margin:0;background:#f5f5ee;color:#122f36;font:16px/1.48 system-ui,sans-serif}
header{background:#102f35;color:white}header div,main{width:min(1160px,92%);margin:auto}header div,.row{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
header div{padding:18px 0;font-weight:650}header a{color:#98ecd3;margin-left:auto}
small,.tag,footer{font:600 12px/1.55 ui-monospace,monospace;letter-spacing:.09em;text-transform:uppercase;color:#216c61}
header small{color:#98ecd3}main{padding:44px 0}h1,h2,p{margin:0 0 12px}h1{font:normal clamp(36px,5vw,62px)/1.07 Georgia,serif;letter-spacing:-.026em;margin:10px 0 16px}
h2{font-size:21px;line-height:1.28;letter-spacing:-.02em}a{color:#136355;text-underline-offset:3px;overflow-wrap:anywhere}
p{max-width:80ch;color:#41565b}footer{border-top:1px solid #c4d2cd;margin-top:30px;padding-top:20px}
.grid,.split,.notes{display:grid;gap:18px;margin-top:24px;align-items:start}
.grid{grid-template-columns:repeat(auto-fit,minmax(min(340px,100%),1fr));align-items:stretch}
.split{grid-template-columns:minmax(0,1.6fr) minmax(300px,1fr)}.notes{grid-template-columns:1fr 1fr}
section,.card,aside{background:white;border:1px solid #d3ded8;border-radius:12px;padding:24px;min-width:0;overflow-wrap:anywhere}
.card{display:flex;flex-direction:column;gap:12px;color:inherit;text-decoration:none;transition:border-color .15s}
.card:hover,.card:focus-visible{border-color:#187364;box-shadow:0 5px 16px #1438330b}
.card h2,.card p{margin:0}.card p{font-size:14px;min-height:42px}.card img{height:162px;width:100%;object-fit:contain}
.card .go{color:#106252;font-weight:650;margin-top:auto;padding-top:12px;border-top:1px solid #dae3df}
img{max-width:100%;height:auto;display:block;margin:0 auto}aside{margin-top:20px;background:#fff3d8;border-color:#e5be7c;color:#734514}
ul{padding-left:19px;margin:8px 0}li+li{margin-top:8px}.check{color:#176554}
dl{margin:0}dl div{display:flex;align-items:baseline;justify-content:space-between;gap:12px;padding:10px 0;border-bottom:1px solid #e1e8e4}
dt{font-size:14px;color:#41565b}dd{margin:0;font:600 16px ui-monospace,monospace;text-align:right;white-space:nowrap}dl div:last-child{border:none}
.btn{display:inline-block;background:#136353;color:white;padding:11px 18px;border-radius:7px;font-weight:600;text-decoration:none}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#edf4f0;font:14px/1.5 ui-monospace,monospace;padding:14px}summary{cursor:pointer;font-weight:600;margin:10px 0}
.files{columns:2;list-style:none;padding:0;font-size:14px}.files li{break-inside:avoid}.tag{margin-left:auto}
@media(max-width:820px){.split,.notes{grid-template-columns:100%}.files{columns:1}main{padding-top:24px}section,.card{padding:16px}header div{gap:8px}}
@media print{body{background:white;font-size:11pt}header,.btn,summary,.files{display:none}section,img,.card{break-inside:avoid}main{width:100%;padding:0}}
"""
    logo = '<svg width="30" height="32" viewBox="0 0 30 32" fill="none" stroke="#8ce4c7" stroke-width="1.8" aria-hidden="true"><path d="M15 2 28 9v14l-13 7L2 23V9zM2 9l13 7 13-7M15 16v14M8 6l13 7v7l-6 3"/></svg>'
    (folder / "index.html").write_text(
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)} · CAD Workshop</title><style>{css}</style></head>"
        f"<body><header><div>{logo} CAD Workshop <small>Engineering</small>{nav}</div></header>"
        f"<main>{content}<footer>Concept study · Confirm loads, materials and boundary conditions with a qualified reviewer before fabrication.</footer></main></body></html>",
        encoding="utf8",
    )


def metrics(values):
    return (
        "<dl>"
        + "".join(
            f"<div><dt>{escape(k)}</dt><dd>{v:.6g}</dd></div>"
            for k, v in values.items()
        )
        + "</dl>"
    )


def bullets(lines):
    return "<ul>" + "".join(f"<li>{escape(line)}</li>" for line in lines) + "</ul>"


def overview(stage, rows):
    body = "<small>Reference designs &nbsp; / &nbsp; Simulation</small><h1>Engineering studies</h1>"
    body += (
        "<p>Explore the mounting plate, hinged door, spacer and garage envelope. Open a study to inspect the inputs, calculations and limits behind its results.</p>"
        if len(rows) > 1
        else "<p>Open the study for its inputs, calculations, checks and limitations.</p>"
    )
    cards = []
    featured = {
        "optimization": ("Candidate stock (mm)", "Mass reduction (%)"),
        "airflow": (
            "OpenFOAM flow (L/min)" if rows[0]["native"] else "Poiseuille flow (L/min)",
            "Pressure drop (Pa)",
        ),
        "thermal": ("Outward heat flow (W)", "Area-weighted U-value (W/m²K)"),
        "energy": ("Winter heating (kWh/day)", "Summer cooling (kWh/day)"),
        "solid_thermal": ("Peak temperature (°C)", "Thermal resistance (K/W)"),
        "circuit": ("Total heat load (W)", "Peak node voltage (V)"),
    }
    for i, row in enumerate(rows, 1):
        key = row["study"]
        values = row["metrics"]
        selection = featured.get(key, ())
        if selection and all(m in values for m in selection):
            values = {m: values[m] for m in selection}
        image = (
            f'<img src="{key}/plot.svg" alt="">'
            if (stage / key / "plot.svg").exists()
            else ""
        )
        status = (
            f"{len(row['warnings'])} to review"
            if row["warnings"]
            else f"{len(row['checks'])} checks"
        )
        cards.append(
            f'<a class="card" href="{key}/index.html"><div class="row"><small>{i:02} / {escape(row["project"])}</small><span class="tag">{status}</span></div>'
            f"<h2>{TITLES[key]}</h2><p>{escape(row['engine'])}</p>{image}"
            f'{metrics(dict(list(values.items())[:2]))}<div class="go">View study &nbsp; →</div></a>'
        )
    page(
        stage,
        "Engineering studies",
        body + '<div class="grid">' + "".join(cards) + "</div>",
    )


def detail(stage, meta, result):
    source = meta["source"]
    title = TITLES[meta["study"]]
    method = "Native solver" if meta["native"] else "Screening model"
    body = f'<small>{escape(source["project"])} &nbsp; / &nbsp; {method}</small><h1>{title}</h1><div class="row"><p>{escape(result["engine"])}</p>'
    for file, label in (
        ("model.html", "Inspect in 3D"),
        ("baseline/model.html", "Original in 3D"),
        ("trial/model.html", "Trial in 3D"),
    ):
        if (stage / file).is_file():
            body += f'<a class="btn" href="{file}">{label} &nbsp; ↗</a>'
    body += "</div>"
    if result.get("warnings"):
        body += (
            "<aside><h2>Review before proceeding</h2>"
            + bullets(result["warnings"])
            + "</aside>"
        )
    body += '<div class="split"><section>'
    if (stage / "plot.svg").is_file():
        body += f'<a href="plot.svg"><img src="plot.svg" alt="{title} chart. Open full size."></a>'
    body += (
        '<h2 class="check">Calculation checks</h2>'
        + bullets(result["checks"])
        + "</section>"
    )
    body += (
        "<section><h2>Results</h2>" + metrics(result["metrics"]) + "</section></div>"
    )
    body += (
        '<div class="notes"><section><h2>Assumptions</h2>'
        + bullets(result["assumptions"])
        + "</section>"
    )
    body += (
        "<section><h2>Limits of this model</h2>"
        + bullets(result["limitations"])
        + "</section></div>"
    )
    paths = [
        p.relative_to(stage).as_posix()
        for p in sorted(stage.rglob("*"))
        if p.is_file() and p not in (stage / "checks.json", stage / "index.html")
    ] + ["checks.json"]
    files = "".join(
        f'<li><a href="{quote(f)}" download>{escape(f)}</a></li>' for f in paths
    )
    raw = escape((stage / "study.toml").read_text(encoding="utf-8-sig"))
    body += f'<div class="notes"><section><h2>Study inputs</h2><pre>{raw}</pre></section><section><h2>Study files</h2><p>CAD Workshop {meta["workshop"]} · {meta["created_utc"]}<br>{escape(source["revision"])}</p><ul class="files">{files}</ul></section></div>'
    page(
        stage,
        title,
        body,
        '<a href="../index.html">← All studies</a>' if meta["example"] else "",
    )
