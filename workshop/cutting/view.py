"""Offline, printable layout maps with the same slot IDs as the shop schedule."""

from collections import Counter
from html import escape

from .packing import mm

HEAD = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>CAD Workshop | Cut plan</title>
<style>
*{box-sizing:border-box}body{margin:0 auto;max-width:960px;padding:32px 16px;
font:15px/1.45 system-ui,sans-serif;color:#163843;background:#f6f5ee;font-variant-numeric:tabular-nums}
h1,h2,p{margin:.4em 0}h1{font-size:2em}h2{font-size:1.12em}h1,h2,td{overflow-wrap:anywhere}
small{color:#45646c}header,section{background:white;padding:20px;border:1px solid #c4d3d0;margin-bottom:18px}
header{border-top:5px solid #19665b}header>b{font-size:12px;text-transform:uppercase;letter-spacing:.16em;color:#19665b}
aside{display:flex;gap:12px 32px;flex-wrap:wrap;border-block:1px solid #c4d3d0;padding:10px 0;margin:14px 0}
aside strong{display:block;font-size:1.36em}aside span{font-size:13px}
svg{display:block;width:100%;margin:16px 0}
table{width:100%;font-size:.91em;border-collapse:collapse;text-align:left}
td,th{border-bottom:1px solid #d2dedb;padding:5px 4px}
th{color:#425d61;font-weight:600}td:last-child,th:last-child{text-align:right}
footer{font-size:12px;overflow-wrap:anywhere}
@media(max-width:540px){body{font-size:13px;padding:10px}header,section{padding:10px}td,th{padding:4px 2px}}
@media print{body{font-size:11px;background:white;padding:0}section,header{break-inside:avoid}*{print-color-adjust:exact}}
</style><body>"""


def dim(n):
    return f"{mm(n):.5f}".rstrip("0").rstrip(".")


def _diagram(stock, label, sheet):
    # SVG coordinates in view-box units, with Y exaggerated on boards.
    width = 850
    height = width * stock.h / stock.w if sheet else 42
    sx = width / stock.w
    sy = height / stock.h
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{label}" viewBox="0 0 850 {height:g}">',
        f'<defs><pattern id="h{label}" width="7" height="7" patternUnits="userSpaceOnUse">',
        '<path d="M0 7L7 0" stroke="#b2c6ca" stroke-width="1"/></pattern></defs>',
        '<rect width="100%" height="100%" fill="#d6d7cb"/>',
    ]

    def paint(r, fill, title, number=None):
        x, y, w, h = r.x * sx, r.y * sy, r.w * sx, r.h * sy
        parts.append(
            f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" fill="{fill}"><title>{escape(title)}</title></rect>'
        )
        if number and min(h, w / len(number)) >= 12:
            parts.append(
                f'<text x="{x + w / 2:g}" y="{y + h / 2:g}" text-anchor="middle" dy=".35em" fill="#fff" font-size="{min(17, h * 0.83, w / len(number)):g}" font-weight="bold">{number}</text>'
            )

    paint(stock.inner, "#fff", "Usable stock")
    for r in stock.offcuts:
        dims = dim(r.w) + (f" × {dim(r.h)}" if sheet else "")
        paint(r, f"url(#h{label})", f"Offcut {dims} mm")
    for i, (uid, r, turn) in enumerate(stock.layouts, 1):
        paint(r, ("#167368", "#245170")[int(turn)], f"{i} · {uid}", str(i))
    return "".join(parts) + "</svg>"


def render(name, report, stocks, rows, items):
    sheet = report["format"] == "sheet"
    unit = "m²" if sheet else "m"
    code = report["currency"]
    bits = [
        HEAD,
        f"""<header><b>CAD Workshop &nbsp; / &nbsp; Cut plan</b><h1>{escape(name)}</h1>
    <small>{escape(report["revision"])} · Dimensions in millimetres · Diagrams for reference</small>
    <aside><span>Pieces<strong>{report["pieces"]}</strong></span>
    <span>{"Sheets" if sheet else "Boards"}<strong>{len(stocks)}</strong></span>
    <span>Utilization<strong>{report["utilization_percent"]:.2f}%</strong></span>
    <span>Estimated stock cost<strong>{code} {report["estimated_cost"]:,.2f}</strong></span></aside>
    <p>Of {report["gross"]:.3f} {unit} purchased, {report["used"]:.3f} {unit} goes into parts and {report["offcuts"]:.3f} {unit} remains as offcuts.
    Trim consumes {report["trim_loss"]:.3f} {unit} and kerf consumes {report["kerf_loss"]:.3f} {unit}.</p>
    <p>{report["trim_mm"]} mm trim per edge · {report["kerf_mm"]} mm kerf · Hatching shows offcuts.</p>""",
    ]
    if sheet:
        bits.append(
            "<p>Grain runs left to right. Blue panels turn 90°. Read placed dimensions and X, Y from the top left of each untrimmed sheet.</p>"
        )
    else:
        bits.append(
            f"<p>Read X from the untrimmed left end. Square blanks include an extra {report['plumb_allowance']:.3f} m for rafter plumb cuts. See shop.csv for finished lengths. Review bevels, joints and structural requirements separately.</p>"
        )
    bits.append(
        f"<small>{report['assumptions']} Match slot numbers with shop.csv. See stock.csv for rates and offcuts.csv for remnants. <a href='labels.html'>Print piece labels</a>.</small></header>"
    )
    counts = Counter(
        (s.group, s.w, s.h, r["cost"]) for s, r in zip(stocks, rows, strict=True)
    )
    bits.append(
        f"<section><h2>Stock to buy</h2><table><thead><tr><th>Material</th><th>Size (mm)</th><th>Qty</th><th>Each</th><th>Total ({code})</th></tr></thead><tbody>"
    )
    for (group, w, h, cost), qty in sorted(counts.items()):
        size = dim(w) + (f" × {dim(h)}" if sheet else "")
        bits.append(
            f"<tr><td>{escape(group)}</td><td>{size}</td><td>{qty}</td><td>{cost:.2f}</td><td>{cost * qty:.2f}</td></tr>"
        )
    bits.append("</tbody></table></section>")
    bits.extend(_diagrams(report, stocks, rows, items))
    return "\n".join(bits)


def _diagrams(report, stocks, rows, items):
    bits = []
    code = report["currency"]
    for stock, row in zip(stocks, rows, strict=True):
        sheet = row["unit"] == "m2"
        label = row["stock"]
        size = dim(stock.w) + (f" × {dim(stock.h)}" if sheet else "")
        anchor = f' id="{label}"' if report["format"] == "mixed" else ""
        bits.extend(
            [
                f"<section{anchor}><h2>{label} &nbsp; {escape(stock.group)}</h2>",
                f"<small>{size} mm &nbsp; · &nbsp; {code} {row['cost']:.2f}</small>",
                _diagram(stock, label, sheet),
                "<table><thead><tr><th>Slot</th><th>Piece</th>",
                "<th>Grain</th>" if sheet else "<th>Role</th>",
                "<th>X, Y</th><th>Placed size</th></tr></thead><tbody>"
                if sheet
                else "<th>X</th><th>Blank length</th></tr></thead><tbody>",
            ]
        )
        for i, (uid, r, turn) in enumerate(stock.layouts, 1):
            src = items[uid]
            desc = (
                src["grain"]
                if sheet
                else " · ".join(filter(None, [src.get("host"), src.get("role")]))
            )
            size = dim(r.w) + (f" × {dim(r.h)}" if sheet else "")
            pos = dim(r.x) + (f", {dim(r.y)}" if sheet else "")
            bits.append(
                f"<tr><td>{i}</td><td>{escape(uid)}</td><td>{escape(desc)}</td><td>{pos}</td><td>{'90° · ' if turn else ''}{size}</td></tr>"
            )
        bits.append("</tbody></table></section>")
    bits.append(
        f"<footer>Source SHA-256 &nbsp; {report['source_sha256']}</footer></body></html>"
    )
    return bits


def labels(name, report, stocks, rows, items):
    """A separate cut-apart print sheet, safe to use without an internet connection."""
    bits = [
        HEAD,
        """<style>
    body{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,77mm),1fr));gap:6px}
    article{overflow-wrap:anywhere;break-inside:avoid;min-height:40mm;border:1px dashed #67888c;
    padding:3mm;font-size:10pt;background:#fff}article strong{font-size:14pt}article span{float:right;font-weight:bold}
    @media print{body{grid-template-columns:repeat(2,1fr)}}
    </style>""",
    ]
    for s, row in zip(stocks, rows, strict=True):
        for i, (uid, r, turn) in enumerate(s.layouts, 1):
            src = items[uid]
            if row["unit"] == "m2":
                spec = f"{escape(src['width_mm'])} × {escape(src['height_mm'])} mm · grain {escape(src['grain'])}"
                detail = "Rotate 90° on sheet" if turn else "As drawn on sheet"
            elif report["kind"] == "wood":
                spec = f"{dim(r.w)} mm long · square ends"
                detail = escape(src["role"])
            else:
                spec = f"{dim(r.w)} mm blank · {escape(src['long_mm'])} mm long"
                angle = f"{src['start_off_square_deg']}° / {src['end_off_square_deg']}°"
                detail = escape(
                    " · ".join(filter(None, [src["host"], src["opening"], angle]))
                )
            bits.append(
                f"<article><span>{row['stock']} / {i}</span><strong>{escape(uid)}</strong><br>"
                f"{escape(s.group)}<br>{spec}<br>{detail}<br>"
                f"<small>{escape(name)} · {report['source_sha256'][:12]}</small></article>"
            )
    return "\n".join(bits) + "</body></html>"


def render_mixed(name, report, stocks, rows, items, shopping):
    code = report["currency"]
    bits = [
        HEAD,
        """<style>
        nav{display:flex;gap:6px;flex-wrap:wrap;margin-top:16px}
        nav a{padding:6px 10px;border:1px solid #b8d3cc;border-radius:4px;text-decoration:none}
        a{color:#19665b;font-weight:600}nav a:first-child,nav a:hover{background:#19665b;color:white}
        section:target{outline:2px solid #19665b}section{scroll-margin-top:16px}
        @media print{nav{display:none}a{color:inherit;text-decoration:none}}
        </style>""",
        f"""<header><b>CAD Workshop &nbsp; / &nbsp; Woodworking</b><h1>{escape(name)}</h1>
    <small>{escape(report["revision"])} · Dimensions in millimetres · Diagrams for reference</small>
    <aside><span>Estimated total<strong>{code} {report["estimated_cost"]:,.2f}</strong></span>""",
    ]
    for key, title, qty in (
        ("board", "Boards", report["boards"]["stock_count"]),
        ("sheet", "Sheets", report["sheets"]["stock_count"]),
        ("hardware", "Hardware", report["hardware_count"]),
    ):
        bits.append(
            f"<span>{title} · {qty}<strong>{report['costs'][key]:,.2f}</strong></span>"
        )
    bits.append(f"""</aside><p>{report["assumptions"]}</p>
    <nav><a href="shopping.csv">Shopping list</a><a href="labels.html">Print {report["pieces"]} labels</a>
    <a href="shop.csv">Cut schedule</a><a href="stock.csv">Stock rates</a><a href="offcuts.csv">Offcuts</a></nav>
    </header><section><h2>What to buy</h2><table><thead><tr><th>Item</th><th>Size (mm)</th>
    <th>Qty</th><th>Each</th><th>Total ({code})</th></tr></thead><tbody>""")
    for row in shopping:
        size = " × ".join(
            f"{row[key]:.5f}".rstrip("0").rstrip(".")
            for key in ("x_mm", "y_mm")
            if row[key]
        )
        rate = row["unit_cost"]
        displayed = f"{rate:.2f}" if rate == round(rate, 2) else str(rate)
        caption = row["category"]
        if row["rate_source"] in ("board_per_m3", "sheet_each"):
            caption += " · fallback rate"
        if row["category"] != "hardware":
            caption += " · " + " ".join(
                f'<a href="#{stock}">{stock}</a>' for stock in row["ids"].split()
            )
        bits.append(
            f"<tr><td>{escape(row['group'])}<br><small>{caption}</small></td>"
            f"<td>{size or '—'}</td><td>{row['quantity']}</td><td>{displayed}</td><td>{row['cost']:.2f}</td></tr>"
        )
    bits.append(f"""</tbody></table></section><section><h2>Material balance</h2>
    <small>{report["trim_mm"]} mm trim per edge or end · {report["kerf_mm"]} mm kerf · Hatching shows offcuts.</small>""")
    for key, unit in (("boards", "m"), ("sheets", "m²")):
        part = report[key]
        if part["pieces"]:
            bits.append(f"""<p><b>{key.title()} · {part["pieces"]} pieces · {part["utilization_percent"]:.2f}% utilization</b><br>
            {part["gross"]:.3f} {unit} purchased · {part["used"]:.3f} {unit} used · {part["trim_loss"]:.3f} {unit} trim ·
            {part["kerf_loss"]:.3f} {unit} kerf · {part["offcuts"]:.3f} {unit} offcuts</p>""")
    note = "Use the original left edge for X. "
    if report["sheets"]["pieces"]:
        note += "Use the top edge for Y. Grain runs left to right on sheets. Blue panels turn 90°. "
    bits.append(
        f"<small>{note}Match each stock number and slot to its label.</small></section>"
    )
    bits.extend(_diagrams(report, stocks, rows, items))
    return "\n".join(bits)
