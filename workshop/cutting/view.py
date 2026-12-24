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
.cut-toolbar{grid-column:1/-1;display:flex;justify-content:flex-end;align-items:center;gap:8px;margin-bottom:10px}
.cut-btn{background:#fff;color:#163843;border:1px solid #b8d3cc;border-radius:6px;padding:5px 10px;font:600 12px inherit;cursor:pointer}
.cut-btn:hover{border-color:#19665b;background:#f0f6f5}
.cut-btn[aria-pressed="true"]{background:#19665b;border-color:#19665b;color:#fff}
.cut-chk{accent-color:#19665b;cursor:pointer;vertical-align:middle}
tr.checked td,article.checked{text-decoration:line-through;opacity:.55}
@media(max-width:540px){body{font-size:13px;padding:10px}header,section{padding:10px}td,th{padding:4px 2px}}
@media print{body{font-size:11px;background:white;padding:0}section,header{break-inside:avoid}.cut-toolbar,.cut-chk{display:none}*{print-color-adjust:exact}}
</style><body>"""

_CUT_JS = r"""
(() => {
  function gcd(a, b) { return b ? gcd(b, a % b) : a; }
  function fmtIn(mm, withQuote) {
    const inches = mm / 25.4;
    if (Math.abs(inches) < 1e-6) return withQuote ? '0"' : '0';
    const neg = inches < 0 ? '-' : '';
    const absIn = Math.abs(inches);
    let text = null;
    for (const denom of [16, 32]) {
      const ticks = Math.round(absIn * denom);
      if (Math.abs(absIn - ticks / denom) <= 1e-4) {
        const whole = Math.floor(ticks / denom);
        const rem = ticks % denom;
        if (rem === 0) {
          text = `${neg}${whole}`;
        } else {
          const g = gcd(rem, denom);
          const frac = `${rem / g}/${denom / g}`;
          text = whole > 0 ? `${neg}${whole}-${frac}` : `${neg}${frac}`;
        }
        break;
      }
    }
    if (text === null) text = `${neg}${absIn.toFixed(3).replace(/0+$/, "").replace(/\.$/, "")}`;
    return withQuote ? `${text}"` : text;
  }
  function fmtHint(mm) {
    return `${mm} mm (${(mm / 25.4).toFixed(3)}")`;
  }
  const GROUP_MM_RE = /^(.*?\S)\s+(\d+(?:\.\d+)?)(?:\s+x\s+(\d+(?:\.\d+)?))?\s+mm$/;
  const OFFCUT_MM_RE = /^Offcut\s+(\d+(?:\.\d+)?)(?:\s*×\s*(\d+(?:\.\d+)?))?\s+mm$/;
  const NOMINAL_SECTIONS = {
    '3/4" × 1-1/2"': '1×2', '3/4" × 2-1/2"': '1×3', '3/4" × 3-1/2"': '1×4',
    '3/4" × 5-1/2"': '1×6', '3/4" × 7-1/4"': '1×8', '3/4" × 9-1/4"': '1×10', '3/4" × 11-1/4"': '1×12',
    '1-1/2" × 1-1/2"': '2×2', '1-1/2" × 2-1/2"': '2×3', '1-1/2" × 3-1/2"': '2×4',
    '1-1/2" × 5-1/2"': '2×6', '1-1/2" × 7-1/4"': '2×8', '1-1/2" × 9-1/4"': '2×10', '1-1/2" × 11-1/4"': '2×12',
    '3-1/2" × 3-1/2"': '4×4',
  };
  function fmtGroupIn(text) {
    const m = GROUP_MM_RE.exec(text.trim());
    if (!m) return null;
    if (m[3]) {
      const a = fmtIn(Number(m[2]), true);
      const b = fmtIn(Number(m[3]), true);
      const dims = `${a} × ${b}`;
      const nom = NOMINAL_SECTIONS[dims];
      return nom ? `${m[1]} ${nom} (${dims})` : `${m[1]} ${dims}`;
    }
    return `${m[1]} ${fmtIn(Number(m[2]), true)}`;
  }
  function fmtOffcutIn(text) {
    const m = OFFCUT_MM_RE.exec(text.trim());
    if (!m) return null;
    const dims = m[2] ? `${fmtIn(Number(m[1]), true)} × ${fmtIn(Number(m[2]), true)}` : fmtIn(Number(m[1]), true);
    return `Offcut ${dims}`;
  }

  const tbEl = document.querySelector('.cut-toolbar');
  const unitKey = tbEl && tbEl.dataset.cutProject ? ('cad_workshop_units:' + tbEl.dataset.cutProject) : 'cad_workshop_units';
  let currentUnits = (tbEl && tbEl.dataset.defaultUnits === 'mm') ? 'mm' : 'in';
  try {
    const saved = localStorage.getItem(unitKey);
    if (saved === 'in' || saved === 'mm') currentUnits = saved;
    else if (!tbEl || !tbEl.dataset.defaultUnits) {
      if (localStorage.getItem('cad_workshop_units') === 'mm') currentUnits = 'mm';
    }
  } catch (_) {}

  const unitBtn = document.getElementById('unit-toggle');
  const printBtn = document.getElementById('print-btn');
  if (printBtn) printBtn.addEventListener('click', () => window.print());

  function applyUnits(units) {
    currentUnits = units === 'mm' ? 'mm' : 'in';
    const imp = currentUnits === 'in';
    if (unitBtn) {
      unitBtn.setAttribute('aria-pressed', imp ? 'true' : 'false');
      unitBtn.textContent = imp ? 'Units: Imperial (in)' : 'Units: Metric (mm)';
    }
    document.querySelectorAll('[data-unit-note]').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      el.textContent = imp ? 'Dimensions in inches (1/16")' : el.dataset.origText;
    });
    document.querySelectorAll('[data-col-mm]').forEach(el => {
      const orig = el.dataset.colMm;
      el.textContent = imp ? orig.replace('(mm)', '(in)') : orig;
    });
    document.querySelectorAll('[data-mm-val]').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      const n = Number(el.dataset.mmVal);
      if (imp) {
        el.textContent = fmtIn(n, true);
        el.title = fmtHint(n);
      } else {
        el.textContent = el.dataset.origText;
        el.title = '';
      }
    });
    document.querySelectorAll('[data-mm-size]').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      const nums = el.dataset.mmSize.split(',').map(Number);
      if (imp) {
        if (el.dataset.mmUnit === 'in') {
          el.textContent = nums.map(n => fmtIn(n, false)).join(' × ') + ' in';
        } else {
          el.textContent = nums.map(n => fmtIn(n, true)).join(' × ');
        }
        el.title = nums.map(fmtHint).join(' × ');
      } else {
        el.textContent = el.dataset.origText;
        el.title = '';
      }
    });
    document.querySelectorAll('[data-mm-pos]').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      const nums = el.dataset.mmPos.split(',').map(Number);
      if (imp) {
        el.textContent = nums.map(n => fmtIn(n, true)).join(', ');
        el.title = nums.map(fmtHint).join(', ');
      } else {
        el.textContent = el.dataset.origText;
        el.title = '';
      }
    });
    document.querySelectorAll('[data-m-val]').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      const n = Number(el.dataset.mVal);
      if (imp) {
        el.textContent = `${(n / 0.3048).toFixed(2)} ft`;
        el.title = el.dataset.origText;
      } else {
        el.textContent = el.dataset.origText;
        el.title = '';
      }
    });
    document.querySelectorAll('[data-m2-val]').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      const n = Number(el.dataset.m2Val);
      if (imp) {
        el.textContent = `${(n / 0.09290304).toFixed(2)} ft²`;
        el.title = el.dataset.origText;
      } else {
        el.textContent = el.dataset.origText;
        el.title = '';
      }
    });
    document.querySelectorAll('[data-mm-group]').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      if (imp) {
        const converted = fmtGroupIn(el.dataset.mmGroup);
        if (converted) {
          el.textContent = converted;
          el.title = el.dataset.origText;
        }
      } else {
        el.textContent = el.dataset.origText;
        el.title = '';
      }
    });
    document.querySelectorAll('svg title').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      if (imp) {
        const converted = fmtOffcutIn(el.dataset.origText);
        if (converted) el.textContent = converted;
      } else {
        el.textContent = el.dataset.origText;
      }
    });
  }

  if (unitBtn) {
    unitBtn.addEventListener('click', () => {
      const next = currentUnits === 'in' ? 'mm' : 'in';
      try { localStorage.setItem(unitKey, next); } catch (_) {}
      applyUnits(next);
    });
  }
  window.addEventListener('message', e => {
    if (e.data && e.data.type === 'cad-units') applyUnits(e.data.units);
  });
  applyUnits(currentUnits);

  const revEl = document.querySelector('[data-cut-rev]');
  const chkKey = 'cad_cut_checks_' + (revEl && revEl.dataset.cutRev ? revEl.dataset.cutRev : 'default');
  let checked = {};
  try {
    const raw = localStorage.getItem(chkKey);
    if (raw) checked = JSON.parse(raw) || {};
  } catch (_) {}
  function syncCheck(chk) {
    const host = chk.closest('tr,article');
    if (host) host.classList.toggle('checked', chk.checked);
  }
  document.querySelectorAll('.cut-chk').forEach(chk => {
    const id = chk.dataset.cutId;
    if (id && checked[id]) chk.checked = true;
    syncCheck(chk);
    chk.addEventListener('change', () => {
      if (id) {
        if (chk.checked) checked[id] = 1;
        else delete checked[id];
        try { localStorage.setItem(chkKey, JSON.stringify(checked)); } catch (_) {}
      }
      syncCheck(chk);
    });
  });
})();
"""


def _toolbar(print_label, revision, *, project="", default_units=None):
    imp = default_units != "mm"
    attrs = f' data-cut-rev="{escape(str(revision), quote=True)}"'
    if project:
        attrs += f' data-cut-project="{escape(str(project), quote=True)}"'
    if default_units in ("in", "mm"):
        attrs += f' data-default-units="{default_units}"'
    return (
        f'<div class="cut-toolbar"{attrs}>'
        f'<button type="button" id="unit-toggle" class="cut-btn" aria-pressed="{"true" if imp else "false"}">{"Units: Imperial (in)" if imp else "Units: Metric (mm)"}</button>'
        f'<button type="button" id="print-btn" class="cut-btn">{escape(print_label)}</button>'
        "</div>"
    )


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
                f'<text x="{x + w / 2:g}" y="{y + h / 2:g}" text-anchor="middle" dy=".35em" fill="#fff" style="fill:#ffffff" font-size="{min(17, h * 0.83, w / len(number)):g}" font-weight="bold">{number}</text>'
            )

    paint(stock.inner, "#fff", "Usable stock")
    for r in stock.offcuts:
        dims = dim(r.w) + (f" × {dim(r.h)}" if sheet else "")
        paint(r, f"url(#h{label})", f"Offcut {dims} mm")
    for i, (uid, r, turn) in enumerate(stock.layouts, 1):
        paint(r, ("#167368", "#245170")[int(turn)], f"{i} · {uid}", str(i))
    return "".join(parts) + "</svg>"


def render(name, report, stocks, rows, items, *, default_units=None):
    sheet = report["format"] == "sheet"
    unit = "m²" if sheet else "m"
    m_attr = "data-m2-val" if sheet else "data-m-val"
    code = report["currency"]
    bits = [
        HEAD,
        _toolbar("Print", report.get("revision", ""), project=name, default_units=default_units),
        f"""<header><b>CAD Workshop &nbsp; / &nbsp; Cut plan</b><h1>{escape(name)}</h1>
    <small>{escape(report["revision"])} · <span data-unit-note="1">Dimensions in millimetres</span> · Diagrams for reference</small>
    <aside><span>Pieces<strong>{report["pieces"]}</strong></span>
    <span>{"Sheets" if sheet else "Boards"}<strong>{len(stocks)}</strong></span>
    <span>Utilization<strong>{report["utilization_percent"]:.2f}%</strong></span>
    <span>Estimated stock cost<strong>{code} {report["estimated_cost"]:,.2f}</strong></span></aside>
    <p>Of <span {m_attr}="{report["gross"]:.6f}">{report["gross"]:.3f} {unit}</span> purchased, <span {m_attr}="{report["used"]:.6f}">{report["used"]:.3f} {unit}</span> goes into parts and <span {m_attr}="{report["offcuts"]:.6f}">{report["offcuts"]:.3f} {unit}</span> remains as offcuts.
    Trim consumes <span {m_attr}="{report["trim_loss"]:.6f}">{report["trim_loss"]:.3f} {unit}</span> and kerf consumes <span {m_attr}="{report["kerf_loss"]:.6f}">{report["kerf_loss"]:.3f} {unit}</span>.</p>
    <p><span data-mm-val="{report["trim_mm"]}">{report["trim_mm"]} mm</span> trim per edge · <span data-mm-val="{report["kerf_mm"]}">{report["kerf_mm"]} mm</span> kerf · Hatching shows offcuts.</p>""",
    ]
    if sheet:
        bits.append(
            "<p>Grain runs left to right. Blue panels turn 90°. Read placed dimensions and X, Y from the top left of each untrimmed sheet.</p>"
        )
    else:
        bits.append(
            f'<p>Read X from the untrimmed left end. Square blanks include an extra <span data-m-val="{report["plumb_allowance"]:.6f}">{report["plumb_allowance"]:.3f} m</span> for rafter plumb cuts. See shop.csv for finished lengths. Review bevels, joints and structural requirements separately.</p>'
        )
    bits.append(
        f"<small>{report['assumptions']} Match slot numbers with shop.csv. See stock.csv for rates and offcuts.csv for remnants. <a href='labels.html'>Print piece labels</a>.</small></header>"
    )
    counts = Counter(
        (s.group, s.w, s.h, r["cost"]) for s, r in zip(stocks, rows, strict=True)
    )
    bits.append(
        f'<section><h2>Stock to buy</h2><table><thead><tr><th>Material</th><th data-col-mm="Size (mm)">Size (mm)</th><th>Qty</th><th>Each</th><th>Total ({code})</th></tr></thead><tbody>'
    )
    for (group, w, h, cost), qty in sorted(counts.items()):
        size = dim(w) + (f" × {dim(h)}" if sheet else "")
        size_attr = dim(w) + (f",{dim(h)}" if sheet else "")
        bits.append(
            f'<tr><td><span data-mm-group="{escape(group, quote=True)}">{escape(group)}</span></td><td><span data-mm-size="{size_attr}">{size}</span></td><td>{qty}</td><td>{cost:.2f}</td><td>{cost * qty:.2f}</td></tr>'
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
        size_attr = dim(stock.w) + (f",{dim(stock.h)}" if sheet else "")
        anchor = f' id="{label}"' if report["format"] == "mixed" else ""
        bits.extend(
            [
                f'<section{anchor}><h2>{label} &nbsp; <span data-mm-group="{escape(stock.group, quote=True)}">{escape(stock.group)}</span></h2>',
                f'<small><span data-mm-size="{size_attr}" data-mm-unit="in">{size} mm</span> &nbsp; · &nbsp; {code} {row["cost"]:.2f}</small>',
                _diagram(stock, label, sheet),
                "<table><thead><tr><th>Done</th><th>Slot</th><th>Piece</th>",
                "<th>Grain</th>" if sheet else "<th>Role</th>",
                '<th data-col-mm="X, Y">X, Y</th><th data-col-mm="Placed size">Placed size</th></tr></thead><tbody>'
                if sheet
                else '<th data-col-mm="X">X</th><th data-col-mm="Blank length">Blank length</th></tr></thead><tbody>',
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
            pos_attr = dim(r.x) + (f",{dim(r.y)}" if sheet else "")
            if sheet:
                size_html = f'<span data-mm-size="{dim(r.w)},{dim(r.h)}">{size}</span>'
            else:
                size_html = f'<span data-mm-val="{dim(r.w)}">{size}</span>'
            chk_id = escape(f"{label}:{i}:{uid}", quote=True)
            bits.append(
                f'<tr><td><input type="checkbox" class="cut-chk" data-cut-id="{chk_id}" aria-label="Mark slot {i} {escape(uid, quote=True)} done"></td>'
                f"<td>{i}</td><td>{escape(uid)}</td><td>{escape(desc)}</td>"
                f'<td><span data-mm-pos="{pos_attr}">{pos}</span></td>'
                f"<td>{'90° · ' if turn else ''}{size_html}</td></tr>"
            )
        bits.append("</tbody></table></section>")
    bits.append(
        f"<footer>Source SHA-256 &nbsp; {report['source_sha256']}</footer><script>{_CUT_JS}</script></body></html>"
    )
    return bits


def labels(name, report, stocks, rows, items, *, default_units=None):
    """A separate cut-apart print sheet, safe to use without an internet connection."""
    bits = [
        HEAD,
        """<style>
    body{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,77mm),1fr));gap:6px}
    article{overflow-wrap:anywhere;break-inside:avoid;min-height:40mm;border:1px dashed #67888c;
    padding:3mm;font-size:10pt;background:#fff}article strong{font-size:14pt}article span{float:right;font-weight:bold}
    article span[data-mm-size],article span[data-mm-val],article span[data-mm-group]{float:none;font-weight:inherit}
    @media print{body{grid-template-columns:repeat(2,1fr)}}
    </style>""",
        _toolbar("Print labels", report.get("revision", ""), project=name, default_units=default_units),
    ]
    for s, row in zip(stocks, rows, strict=True):
        for i, (uid, r, turn) in enumerate(s.layouts, 1):
            src = items[uid]
            if row["unit"] == "m2":
                w_mm = escape(str(src["width_mm"]))
                h_mm = escape(str(src["height_mm"]))
                spec = (
                    f'<span data-mm-size="{w_mm},{h_mm}" data-mm-unit="in">{w_mm} × {h_mm} mm</span>'
                    f" · grain {escape(src['grain'])}"
                )
                detail = "Rotate 90° on sheet" if turn else "As drawn on sheet"
            elif report["kind"] == "wood":
                w_mm = dim(r.w)
                spec = f'<span data-mm-val="{w_mm}">{w_mm} mm</span> long · square ends'
                if float(w_mm) > float(src["long_mm"]) + .001:
                    final = escape(str(src["long_mm"]))
                    spec = (f'<span data-mm-val="{w_mm}">{w_mm} mm</span> rough · '
                            f'<span data-mm-val="{final}">{final} mm</span> finished')
                detail = escape(src["role"])
            else:
                w_mm = dim(r.w)
                long_mm = escape(str(src["long_mm"]))
                spec = (
                    f'<span data-mm-val="{w_mm}">{w_mm} mm</span> blank · '
                    f'<span data-mm-val="{long_mm}">{long_mm} mm</span> long'
                )
                angle = f"{src['start_off_square_deg']}° / {src['end_off_square_deg']}°"
                detail = escape(
                    " · ".join(filter(None, [src["host"], src["opening"], angle]))
                )
            chk_id = escape(f"{row['stock']}:{i}:{uid}", quote=True)
            bits.append(
                f'<article><span><input type="checkbox" class="cut-chk" data-cut-id="{chk_id}" aria-label="Mark {escape(uid, quote=True)} done"> {row["stock"]} / {i}</span><strong>{escape(uid)}</strong><br>'
                f'<span data-mm-group="{escape(s.group, quote=True)}">{escape(s.group)}</span><br>{spec}<br>{detail}<br>'
                f"<small>{escape(name)} · {report['source_sha256'][:12]}</small></article>"
            )
    return "\n".join(bits) + f"<script>{_CUT_JS}</script></body></html>"


def render_mixed(name, report, stocks, rows, items, shopping, *, default_units=None, legacy=False):
    code = report["currency"]
    unpriced = 0 if legacy else report.get("unpriced_hardware", 0)
    heading = "Partial estimate" if unpriced else "Estimated total"
    bits = [
        HEAD,
        """<style>
        nav{display:flex;gap:6px;flex-wrap:wrap;margin-top:16px}
        nav a{padding:6px 10px;border:1px solid #b8d3cc;border-radius:4px;text-decoration:none}
        a{color:#19665b;font-weight:600}nav a:first-child,nav a:hover{background:#19665b;color:white}
        section:target{outline:2px solid #19665b}section{scroll-margin-top:16px}
        @media print{nav{display:none}a{color:inherit;text-decoration:none}}
        </style>""",
        _toolbar("Print", report.get("revision", ""), project=name, default_units=default_units),
        f"""<header><b>CAD Workshop &nbsp; / &nbsp; Woodworking</b><h1>{escape(name)}</h1>
    <small>{escape(report["revision"])} · <span data-unit-note="1">Dimensions in millimetres</span> · Diagrams for reference</small>
    <aside><span>{heading}<strong>{code} {report["estimated_cost"]:,.2f}</strong></span>""",
    ]
    for key, title, qty in (
        ("board", "Boards", report["boards"]["stock_count"]),
        ("sheet", "Sheets", report["sheets"]["stock_count"]),
        ("hardware", "Hardware", report["hardware_count"]),
    ):
        value = f"{report['costs'][key]:,.2f}"
        if key == "hardware" and unpriced:
            value = f"{unpriced} unpriced"
        bits.append(f"<span>{title} · {qty}<strong>{value}</strong></span>")
    bits.append(f"""</aside><p>{report["assumptions"]}</p>
    <nav><a href="shopping.csv">Shopping list</a><a href="labels.html">Print {report["pieces"]} labels</a>
    <a href="shop.csv">Cut schedule</a><a href="stock.csv">Stock rates</a><a href="offcuts.csv">Offcuts</a></nav>
    </header><section><h2>What to buy</h2><table><thead><tr><th>Item</th><th data-col-mm="Size (mm)">Size (mm)</th>
    <th>Qty</th><th>Each</th><th>Total ({code})</th></tr></thead><tbody>""")
    for row in shopping:
        dims_mm = [
            f"{row[key]:.5f}".rstrip("0").rstrip(".")
            for key in ("x_mm", "y_mm")
            if row[key]
        ]
        size = " × ".join(dims_mm)
        size_cell = (
            f'<span data-mm-size="{",".join(dims_mm)}">{size}</span>'
            if dims_mm
            else "—"
        )
        rate = row["unit_cost"]
        displayed = f"{rate:.2f}" if rate == round(rate, 2) else str(rate)
        amount = f"{row['cost']:.2f}"
        if row["rate_source"] == "unpriced":
            displayed, amount = "Unpriced", "—"
        caption = row["category"]
        if row["rate_source"] in ("board_per_m3", "sheet_each"):
            caption += " · fallback rate"
        if row["category"] != "hardware":
            caption += " · " + " ".join(
                f'<a href="#{stock}">{stock}</a>' for stock in row["ids"].split()
            )
        group_html = (
            f'<span data-mm-group="{escape(row["group"], quote=True)}">{escape(row["group"])}</span>'
            if row["category"] != "hardware"
            else escape(row["group"])
        )
        bits.append(
            f"<tr><td>{group_html}<br><small>{caption}</small></td>"
            f"<td>{size_cell}</td><td>{row['quantity']}</td><td>{displayed}</td><td>{amount}</td></tr>"
        )
    bits.append(f"""</tbody></table></section><section><h2>Material balance</h2>
    <small><span data-mm-val="{report["trim_mm"]}">{report["trim_mm"]} mm</span> trim per edge or end · <span data-mm-val="{report["kerf_mm"]}">{report["kerf_mm"]} mm</span> kerf · Hatching shows offcuts.</small>""")
    for key, unit in (("boards", "m"), ("sheets", "m²")):
        part = report[key]
        if part["pieces"]:
            m_attr = "data-m2-val" if key == "sheets" else "data-m-val"
            piece_word = "piece" if part["pieces"] == 1 else "pieces"
            bits.append(f"""<p><b>{key.title()} · {part["pieces"]} {piece_word} · {part["utilization_percent"]:.2f}% utilization</b><br>
            <span {m_attr}="{part["gross"]:.6f}">{part["gross"]:.3f} {unit}</span> purchased · <span {m_attr}="{part["used"]:.6f}">{part["used"]:.3f} {unit}</span> used · <span {m_attr}="{part["trim_loss"]:.6f}">{part["trim_loss"]:.3f} {unit}</span> trim ·
            <span {m_attr}="{part["kerf_loss"]:.6f}">{part["kerf_loss"]:.3f} {unit}</span> kerf · <span {m_attr}="{part["offcuts"]:.6f}">{part["offcuts"]:.3f} {unit}</span> offcuts</p>""")
    note = "Use the original left edge for X. "
    if report["sheets"]["pieces"]:
        note += "Use the top edge for Y. Grain runs left to right on sheets. Blue panels turn 90°. "
    bits.append(
        f"<small>{note}Match each stock number and slot to its label.</small></section>"
    )
    bits.extend(_diagrams(report, stocks, rows, items))
    return "\n".join(bits)
