"""Self-contained interactive HTML woodworking assembly guide with occlusion-tested vector SVG plates."""

from collections import Counter, defaultdict
from html import escape
import math
import re

from shapely import Point, union_all

from ..parts.catalog import require
from . import instructions, joints

_CSS = """
:root{--bg:#f4f7f6;--card:#ffffff;--ink:#173645;--muted:#4b6874;--rule:#cbdad8;--teal:#006e63;--amber:#ad4826;--pale:#f3f7f6;--warn:#fdf1dd}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{position:sticky;top:0;z-index:20;background:var(--ink);color:#fff;border-bottom:3px solid var(--teal);padding:10px 18px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;letter-spacing:.04em}
.brand small{font-weight:500;opacity:.8;letter-spacing:.06em;text-transform:uppercase;font-size:11px}
.nav{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.nav button,.tool-btn{background:rgba(255,255,255,.12);color:#fff;border:1px solid rgba(255,255,255,.22);border-radius:6px;padding:5px 10px;font:600 12px inherit;cursor:pointer}
.nav button:hover,.tool-btn:hover{background:rgba(255,255,255,.22)}
.nav button.active{background:var(--teal);border-color:var(--teal)}
.tool-btn[aria-pressed="true"]{background:var(--amber);border-color:var(--amber)}
.tools{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.table-wrap{overflow-x:auto;max-width:100%}
.wrap{max-width:1360px;margin:0 auto;padding:16px}
.plate{background:var(--card);border:1px solid var(--rule);border-radius:10px;margin-bottom:20px;overflow:hidden;box-shadow:0 2px 8px rgba(23,54,69,.05)}
.plate-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-end;gap:10px;padding:14px 18px;border-bottom:1px solid var(--rule);background:#fbfdfc}
.plate-head h2{margin:0;font-size:20px}
.plate-sub{color:var(--muted);font-size:13px;margin-top:2px}
.plate-meta{text-align:right;font-size:12px;color:var(--muted)}
.plate-meta strong{display:block;color:var(--teal);font-size:15px}
.plate-grid{display:grid;grid-template-columns:minmax(0,1.45fr) minmax(300px,1fr);gap:16px;padding:16px}
@media screen and (max-width:960px){.plate-grid{grid-template-columns:1fr}}
.diagram-col{display:flex;flex-direction:column;gap:12px;min-width:0}
.diagram-col h3{margin:0 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:.08em;color:var(--teal)}
.diagram-box{background:var(--pale);border:1px solid var(--rule);border-radius:8px;padding:8px;display:flex;flex-direction:column;gap:6px}
.diagram-box svg{width:100%;height:auto;display:block}
.diagram-note{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:11.5px;color:var(--muted);padding:0 4px}
.side{display:flex;flex-direction:column;gap:12px;min-width:0}
.side h3{margin:0 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:.08em;color:var(--teal)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);border-bottom:1px solid var(--rule);padding:5px 6px}
td{padding:6px;border-bottom:1px solid #e7efee;vertical-align:top}
tr.part-row{cursor:pointer;transition:background .12s}
tr.part-row:hover,tr.part-row.hl{background:#e2f1ed}
.badge{display:inline-flex;align-items:center;justify-content:center;min-width:22px;height:22px;padding:0 5px;border-radius:999px;background:var(--ink);color:#fff;font-weight:700;font-size:11px}
.mono{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.steps-list{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:8px}
.steps-list li{display:flex;gap:10px;align-items:flex-start;padding:8px 10px;background:var(--pale);border-radius:6px;border:1px solid #e2ecea}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{background:var(--pale);border:1px solid var(--rule);border-radius:6px;padding:4px 8px;font-size:12px}
.locator{background:var(--pale);border:1px solid var(--rule);border-radius:8px;padding:8px}
.locator svg{width:100%;height:auto;display:block}
.banner{margin:0 16px 16px;padding:10px 14px;border-radius:7px;background:#e2f1ed;border:1px solid #b5dcd2;display:flex;gap:10px;align-items:center;font-size:13px}
.banner.warn{background:var(--warn);border-color:#efd2a2}
.banner strong{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--teal);white-space:nowrap}
.banner.warn strong{color:var(--amber)}
.part-group{cursor:pointer;transition:opacity .12s}
.part-group.dim{opacity:.32}
.part-group.hl path{stroke:#006e63;stroke-width:2.2}
.progress-pill{display:inline-block;margin-left:6px;padding:1px 8px;border-radius:999px;background:#e2f1ed;color:var(--teal);font-size:11px;font-weight:700;text-transform:none;letter-spacing:0;vertical-align:middle}
.step-label{display:flex;gap:10px;align-items:flex-start;cursor:pointer;width:100%}
.step-chk,.part-chk{accent-color:var(--teal);width:15px;height:15px;margin-top:2px;cursor:pointer;flex:none}
.steps-list li.done .step-text{text-decoration:line-through;opacity:.65}
tr.part-row.done td:not(.chk-cell){opacity:.65}
.callout-joinery{background:#f8fbfa;border:1px solid var(--rule);border-left:4px solid var(--amber);border-radius:7px;padding:10px 12px}
.callout-joinery h3{color:var(--amber);margin:0 0 6px}
.callout-joinery ul{margin:0;padding-left:18px;font-size:12.5px;display:flex;flex-direction:column;gap:4px}
@page{margin:0.45in}
@media print{header,.nav,.chk-col,.chk-cell,.step-chk,.part-chk,.progress-pill{display:none}.interactive-hint{display:none}html,body{background:#fff;-webkit-print-color-adjust:exact;print-color-adjust:exact;font-size:11.5px;line-height:1.38}.wrap{padding:0;max-width:none}.plate{break-before:page;page-break-before:always;break-inside:avoid;page-break-inside:avoid;box-shadow:none;margin:0 0 10px}.plate:first-child{break-before:auto;page-break-before:auto}.plate-head{padding:8px 12px}.plate-head h2{font-size:15px}.plate-sub,.plate-meta{font-size:10.5px}.plate-meta strong{font-size:12.5px}.plate-grid{grid-template-columns:minmax(0,1.08fr) minmax(0,1fr);gap:10px;padding:10px 12px}.diagram-col{gap:8px}.diagram-box{padding:6px}.diagram-box svg{max-height:4.1in;width:100%;height:auto}.diagram-note{font-size:9.5px}.side{gap:7px}.side h3,.diagram-col h3{font-size:10px;margin:0 0 3px;break-after:avoid}table{font-size:10px}th{font-size:9.5px;padding:3px 4px}td{padding:3px 4px}.mono{font-size:9.8px}.badge{background:#fff !important;color:var(--ink) !important;border:1.5px solid var(--ink);min-width:19px;height:19px;font-size:9.5px}.steps-list{gap:5px}.steps-list li{padding:5px 7px;font-size:10.5px}.chips{gap:4px}.chip{padding:2px 6px;font-size:10px}.callout-joinery{padding:6px 9px;break-inside:avoid}.callout-joinery ul{font-size:10px;gap:2px;padding-left:15px}.locator{padding:6px;break-inside:avoid}.locator svg{max-height:1.45in;width:auto;margin:0 auto}.banner{margin:0 12px 10px;padding:7px 10px;font-size:10.5px;break-inside:avoid}}
"""

_JS = r"""
(() => {
  const plates = [...document.querySelectorAll('.plate')];
  const btns = [...document.querySelectorAll('[data-jump]')];
  btns.forEach(btn => btn.addEventListener('click', () => {
    const id = btn.dataset.jump;
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    btns.forEach(b => b.classList.toggle('active', b === btn));
  }));
  function highlight(partId) {
    document.querySelectorAll('[data-part]').forEach(el => {
      const match = partId && el.dataset.part === partId;
      el.classList.toggle('hl', !!match);
      if (el.classList.contains('part-group')) {
        el.classList.toggle('dim', !!(partId && !match));
      }
    });
  }
  document.addEventListener('mouseover', e => {
    const t = e.target.closest('[data-part]');
    if (t) highlight(t.dataset.part);
  });
  document.addEventListener('mouseout', e => {
    if (e.target.closest('[data-part]')) highlight(null);
  });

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

  const mainWrap = document.querySelector('[data-asm-project]');
  const unitKey = mainWrap && mainWrap.dataset.asmProject ? ('cad_workshop_units:' + mainWrap.dataset.asmProject) : 'cad_workshop_units';
  let currentUnits = (mainWrap && mainWrap.dataset.defaultUnits === 'mm') ? 'mm' : 'in';
  try {
    const saved = localStorage.getItem(unitKey);
    if (saved === 'in' || saved === 'mm') currentUnits = saved;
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
    document.querySelectorAll('[data-unit-label]').forEach(el => {
      el.textContent = imp ? 'in' : 'mm';
    });
    document.querySelectorAll('[data-mm-size]').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      const nums = el.dataset.mmSize.split(',').map(Number);
      if (imp) {
        el.textContent = nums.map(n => fmtIn(n, false)).join(' × ') + ' in';
        el.title = nums.map(fmtHint).join(' × ');
      } else {
        el.textContent = el.dataset.origText;
        el.title = '';
      }
    });
    document.querySelectorAll('[data-mm-vec]').forEach(el => {
      if (!el.dataset.origText) el.dataset.origText = el.textContent;
      const nums = el.dataset.mmVec.split(',').map(Number);
      if (imp) {
        el.textContent = nums.map(n => fmtIn(n, true)).join(' × ');
        el.title = nums.map(fmtHint).join(' × ');
      } else {
        el.textContent = el.dataset.origText;
        el.title = '';
      }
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

  const projEl = document.querySelector('[data-asm-project]');
  const asmKey = projEl ? 'cad_asm_checks_' + projEl.dataset.asmProject : null;
  let savedChecks = {};
  if (asmKey) {
    try {
      const raw = localStorage.getItem(asmKey);
      if (raw) savedChecks = JSON.parse(raw) || {};
    } catch (_) {}
  }
  function updateProgress() {
    const stepChks = [...document.querySelectorAll('.step-chk')];
    const stepProg = document.getElementById('steps-progress');
    if (stepProg && stepChks.length) {
      const done = stepChks.filter(c => c.checked).length;
      stepProg.textContent = `${done} / ${stepChks.length} done`;
    }
    document.querySelectorAll('.plate-progress').forEach(badge => {
      const plate = badge.closest('.plate');
      if (!plate) return;
      const chks = [...plate.querySelectorAll('.part-chk')];
      const done = chks.filter(c => c.checked).length;
      badge.textContent = `${done} / ${chks.length} placed`;
    });
  }
  function syncCheckDom(chk) {
    const row = chk.closest('li, tr');
    if (row) row.classList.toggle('done', chk.checked);
  }
  document.querySelectorAll('.step-chk, .part-chk').forEach(chk => {
    const id = chk.dataset.chkId;
    if (id && savedChecks[id]) chk.checked = true;
    syncCheckDom(chk);
    chk.addEventListener('change', () => {
      if (id) {
        if (chk.checked) savedChecks[id] = true;
        else delete savedChecks[id];
        if (asmKey) {
          try { localStorage.setItem(asmKey, JSON.stringify(savedChecks)); } catch (_) {}
        }
      }
      syncCheckDom(chk);
      updateProgress();
    });
  });
  updateProgress();
})();
"""


def _path_d(polygon, plot):
    parts = []
    for ring in (polygon.exterior, *polygon.interiors):
        coords = [plot(pt) for pt in ring.coords]
        if not coords:
            continue
        segs = [f"M{coords[0][0]:.2f},{coords[0][1]:.2f}"]
        segs.extend(f"L{x:.2f},{y:.2f}" for x, y in coords[1:])
        segs.append("Z")
        parts.append("".join(segs))
    return " ".join(parts)


def _place_badges(anchors, width, height, dots, clearance):
    occupied = []
    placed = []
    for key, (_, anchor, room) in anchors.items():
        a, b = anchor
        candidates = [anchor] if room >= 12.0 else []
        for r in (26, 40, 56, 76, 100, 130):
            candidates.extend(
                (a + r * math.cos(i * math.pi / 8), b + r * math.sin(i * math.pi / 8))
                for i in (4, 12, 0, 8, 2, 6, 10, 14, 1, 3, 5, 7, 9, 11, 13, 15)
            )
        allowed = [
            p
            for p in candidates
            if 18 < p[0] < width - 18
            and 18 < p[1] < height - 18
            and all(math.dist(p, q) > 25.0 for q in occupied)
        ]
        if not allowed:
            cx = min(max(a, 20.0), width - 20.0)
            cy = min(max(b, 20.0), height - 20.0)
            point = (cx, cy)
        else:
            point = next(
                (
                    p
                    for p in allowed
                    if (p == anchor or room >= 12.0 or clearance(p) >= 12.0)
                    and all(math.dist(p, q) > 13.0 + rad for q, rad in dots)
                    and all(
                        math.dist(p, q) > 16.0
                        for k, (_, q, _) in anchors.items()
                        if k != key
                    )
                ),
                allowed[0],
            )
        occupied.append(point)
        placed.append((key, point, anchor))
    return placed


def _diagram_svg(job, data, plate, labels):
    width, height, pad = 880.0, 540.0, 38.0
    active = plate.pieces if plate else job.pieces
    context = plate.context if plate else []
    pieces = active + context
    offsets = instructions._offsets(plate, data) if plate else {}
    pieces_by_id = {p.id: p for p in pieces}
    ops = defaultdict(list)
    for op in job.operations:
        ops[op.piece].append(op)
    faces = instructions._faces(pieces, ops, offsets)
    keepouts = tuple(getattr(job, "keepouts", ()) or ()) if not plate else ()
    u = min(f.shape.bounds[0] for f in faces)
    v = min(f.shape.bounds[1] for f in faces)
    s = max(f.shape.bounds[2] for f in faces)
    t = max(f.shape.bounds[3] for f in faces)
    for k in keepouts:
        ox, oy, oz = k.origin
        sx, sy, sz = k.size
        for dx in (0.0, sx):
            for dy in (0.0, sy):
                for dz in (0.0, sz):
                    px, py = instructions._project(ox + dx, oy + dy, oz + dz)
                    u = min(u, px)
                    v = min(v, py)
                    s = max(s, px)
                    t = max(t, py)
    scale = min(
        (width - 2 * pad) / max(1e-6, s - u),
        (height - 2 * pad) / max(1e-6, t - v),
    )

    def plot(point):
        return (
            width / 2 + (point[0] - (s + u) / 2) * scale,
            height / 2 - (point[1] - (t + v) / 2) * scale,
        )

    out = [
        f'<svg class="diagram-svg" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:g} {height:g}" overflow="hidden" role="img" aria-label="{escape(plate.title if plate else "Assembled view")}">'
    ]
    if plate:
        clip_id = "diag-clip-" + re.sub(r"[^a-zA-Z0-9_-]", "-", plate.title)
        out.append(
            f'<defs><clipPath id="{clip_id}"><rect x="0" y="0" width="{width:g}" height="{height:g}"/></clipPath></defs>'
            f'<g clip-path="url(#{clip_id})" stroke="#8fa5a8" stroke-width="1" stroke-dasharray="4 3">'
        )
        for p in active:
            center = instructions._add(p.origin, [val / 2 for val in p.size])
            if data["family"] in ("mortise-tenon", "dado", "rabbet"):
                center = (p.origin[0], center[1], center[2])
            x1, y1 = plot(instructions._project(*center))
            x2, y2 = plot(
                instructions._project(*instructions._add(center, offsets[p.id]))
            )
            out.append(
                f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}"/>'
            )
        out.append("</g>")

    dots = []
    anchors = {}
    grouped = defaultdict(list)
    bore_shapes = defaultdict(list)

    for face, polygon in instructions._visible(faces):
        piece = pieces_by_id[face.part]
        palette = instructions._palette(job, piece, context)
        stroke = "#95abae" if piece in context else instructions.INK
        sw = "0.8" if not plate else "1.05"
        d_str = _path_d(polygon, plot)
        grouped[(face.part, piece in context)].append(
            f'<path d="{d_str}" fill="{palette[face.axis]}" stroke="{stroke}" stroke-width="{sw}" fill-rule="evenodd"/>'
        )
        if not plate or piece in context:
            continue
        if face.part not in anchors or polygon.area > anchors[face.part][0]:
            pt = polygon.representative_point()
            anchors[face.part] = (
                polygon.area,
                plot((pt.x, pt.y)),
                polygon.boundary.distance(pt) * scale,
            )
        for op in ops[face.part]:
            if len(op.size) != 1 or op.face != ("x+", "y-", "z+")[face.axis]:
                continue
            q = list(op.uv)
            q.insert(face.axis, piece.size[face.axis] if op.face[1] == "+" else 0)
            center = instructions._add(
                instructions._add(q, piece.origin), offsets[face.part]
            )
            uv = instructions._project(*center)
            if polygon.covers(Point(uv)):
                radius = op.size[0] / 2
                px, py = plot(uv)
                dots.append(((px, py), max(2.2, scale * radius)))
                if scale * radius < 2.6:
                    bore_shapes[face.part].append(
                        f'<circle cx="{px:.2f}" cy="{py:.2f}" r="2.6" fill="{instructions.AMBER}" stroke="#fff" stroke-width="0.6"/>'
                    )
                else:
                    bd = _path_d(
                        instructions._round_face(center, radius, face.axis), plot
                    )
                    bore_shapes[face.part].append(
                        f'<path d="{bd}" fill="{instructions.AMBER}" stroke="{instructions.INK}" stroke-width="0.5"/>'
                    )

    for (pid, is_ctx), paths in grouped.items():
        if is_ctx:
            out.append(f'<g class="ctx-group">{"".join(paths)}</g>')
        else:
            out.append(
                f'<g class="part-group" data-part="{escape(pid)}">{"".join(paths)}{"".join(bore_shapes[pid])}</g>'
            )

    for k in keepouts:
        lo_k = k.origin
        hi_k = tuple(a + b for a, b in zip(k.origin, k.size))
        k_paths = []
        for axis, at in enumerate((hi_k[0], lo_k[1], hi_k[2])):
            spans = [(a, b) for i, (a, b) in enumerate(zip(lo_k, hi_k)) if i != axis]
            pts = []
            for ui, vi in ((0, 0), (1, 0), (1, 1), (0, 1)):
                pt = [spans[0][ui], spans[1][vi]]
                pt.insert(axis, at)
                pts.append(plot(instructions._project(*pt)))
            d_k = (
                f"M{pts[0][0]:.2f},{pts[0][1]:.2f}"
                + "".join(f"L{px:.2f},{py:.2f}" for px, py in pts[1:])
                + "Z"
            )
            k_paths.append(
                f'<path d="{d_k}" fill="#d97706" fill-opacity="0.10" stroke="#b54708" stroke-width="1.2" stroke-dasharray="6,4"/>'
            )
        out.append(
            f'<g class="keepout-group" data-keepout="{escape(k.id)}">{"".join(k_paths)}</g>'
        )

    if plate:
        if data["family"] == "dowel":
            for fitting in job.hardware:
                x, y, z = fitting.at
                half = data["dowel_length_mm"] / 2
                radius = data["dowel_diameter_mm"] / 2
                front = instructions._round_face((x, y - half, z), radius, 1)
                rear = instructions._round_face((x, y + half, z), radius, 1)
                hull_d = _path_d(union_all([front, rear]).convex_hull, plot)
                front_d = _path_d(front, plot)
                out.append(
                    f'<path d="{hull_d}" fill="#dfa94e" stroke="{instructions.INK}" stroke-width="0.8"/>'
                    f'<path d="{front_d}" fill="#ffe1a5" stroke="{instructions.INK}" stroke-width="0.8"/>'
                )
        outline = union_all([f.shape for f in faces])
        ox, oy = plot((0, 0))

        def clearance(pt):
            return scale * outline.distance(
                Point((pt[0] - ox) / scale, -(pt[1] - oy) / scale)
            )

        for key, pt, anchor in _place_badges(anchors, width, height, dots, clearance):
            bx, by = pt
            ax, ay = anchor
            leader = ""
            if pt != anchor:
                leader = (
                    f'<line x1="{bx:.2f}" y1="{by:.2f}" x2="{ax:.2f}" y2="{ay:.2f}" stroke="#fff" stroke-width="2.4"/>'
                    f'<line x1="{bx:.2f}" y1="{by:.2f}" x2="{ax:.2f}" y2="{ay:.2f}" stroke="{instructions.INK}" stroke-width="1"/>'
                    f'<circle cx="{ax:.2f}" cy="{ay:.2f}" r="2.2" fill="{instructions.INK}"/>'
                )
            out.append(
                f'<g class="part-group" data-part="{escape(key)}">{leader}'
                f'<circle cx="{bx:.2f}" cy="{by:.2f}" r="13.5" fill="#ffffff" stroke="{instructions.INK}" stroke-width="2.2"/>'
                f'<text x="{bx:.2f}" y="{by + 4.5:.2f}" text-anchor="middle" fill="{instructions.INK}" font-size="13" font-weight="700" font-family="system-ui,sans-serif">{escape(labels[key])}</text></g>'
            )
        hidden = set(pieces_by_id) - set(anchors) - {p.id for p in context}
    else:
        hidden = set()
    out.append("</svg>")
    return "".join(out), hidden


def _locator_svg(job, keys):
    w_svg, h_svg, pad = 380.0, 140.0, 12.0
    low, high = instructions._bounds(job.pieces)
    w = max(1e-6, high[0] - low[0])
    h = max(1e-6, high[2] - low[2])
    scale = min((w_svg - 2 * pad) / w, (h_svg - 2 * pad) / h)
    x0 = (w_svg - w * scale) / 2
    y1 = h_svg - (h_svg - h * scale) / 2
    rects = []
    for p in sorted(job.pieces, key=lambda p: (p.id in keys, -p.origin[1])):
        active = p.id in keys
        fill = "#80c9b9" if active else "#d8e1e3"
        if active and getattr(job, "appearance", None):
            fill = instructions._palette(job, p, ())[2]
        stroke = instructions.TEAL if active else "#a5b6b9"
        rx = x0 + (p.origin[0] - low[0]) * scale
        ry = y1 - (p.origin[2] - low[2] + p.size[2]) * scale
        rw = max(1.0, p.size[0] * scale)
        rh = max(1.0, p.size[2] * scale)
        rects.append(
            f'<rect x="{rx:.2f}" y="{ry:.2f}" width="{rw:.2f}" height="{rh:.2f}" fill="{fill}" stroke="{stroke}" stroke-width="0.7"/>'
        )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w_svg:g} {h_svg:g}" role="img" aria-label="Front elevation locator">'
        + "".join(rects)
        + "</svg>"
    )


def _fitting_labels(fittings):
    counts = Counter((f.kind, f.length_mm or 0) for f in fittings)
    for (kind, length), qty in sorted(counts.items()):
        label = f"{qty} × {escape(kind)}"
        if length:
            label += f' (<span data-mm-val="{length:g}">{length:g} mm</span>)'
        yield label


def _connection_lines(rows, keys):
    """Compact only identical patterns. An irregular row keeps its exact set of receivers."""
    mates = defaultdict(list)
    for row in rows:
        if row["piece"] in keys:
            signature = tuple(row.get(k) for k in (
                "kind", "basis", "face", "count", "length_mm", "diameter_mm", "quantity_unknown"))
            mates[signature, row["piece"]].append(row["mate"])
    groups = defaultdict(list)
    for (signature, piece), receiving in mates.items():
        groups[signature, tuple(receiving)].append(piece)

    def names(ids):
        return escape(", ".join(ids))

    def dim(value):
        return f'<span data-mm-val="{value:g}">{value:g} mm</span>'

    for (signature, receiving), owners in groups.items():
        kind, basis, face, count, length, diameter, pending = signature
        pairs = len(owners) * len(receiving)
        note = "Proposed · " if basis == "proposed" else ""
        if kind == "glue":
            label = "Glue joint"
        else:
            size = dim(length) if length else "length to confirm"
            if diameter:
                size = "Ø" + dim(diameter) + " × " + size
            where = "paired bores" if kind == "dowel" else f"entry {face.upper()}"
            qty = "Quantity to confirm ·" if pending else f"{count * pairs} ×"
            label = f"{qty} {escape(kind)} · {size} · {where}"
            if pairs > 1 and not pending:
                label += f" · {count} per contact"
        yield f"<strong>{names(owners)} → {names(receiving)}</strong> · {note}{label}"


def _joinery_callout(job, plate, ops, fittings, data=None):
    items = []
    round_counts = Counter(
        (o.kind, o.face.upper(), o.size[0], o.depth)
        for o in ops
        if len(o.size) == 1 and o.kind != "pocket-hole"
    )
    for (kind, face, diam, depth), qty in sorted(round_counts.items()):
        items.append(
            f'<strong>Drilling:</strong> {qty} × {escape(kind)} on {escape(face)} '
            f'@ Ø <span data-mm-val="{diam:g}">{diam:g} mm</span> × '
            f'<span data-mm-val="{depth:g}">{depth:g} mm</span> deep'
        )
    rect_counts = Counter(
        (o.kind, o.face.upper(), o.size[0], o.size[1], o.depth)
        for o in ops
        if len(o.size) == 2
    )
    for (kind, face, su, sv, depth), qty in sorted(rect_counts.items()):
        items.append(
            f'<strong>Milling:</strong> {qty} × {escape(kind)} on {escape(face)} '
            f'@ <span data-mm-vec="{su:g},{sv:g}">{su:g} × {sv:g} mm</span> × '
            f'<span data-mm-val="{depth:g}">{depth:g} mm</span> deep'
        )

    pocket_by_depth = defaultdict(list)
    for o in ops:
        if o.kind == "pocket-hole":
            pocket_by_depth[o.depth].append(o.face.upper())
    for depth, faces in sorted(pocket_by_depth.items()):
        face_counts = Counter(faces)
        face_summary = ", ".join(
            f"{qty} on {escape(face)}" for face, qty in sorted(face_counts.items())
        )
        items.append(
            f'<strong>Pocket holes:</strong> {len(faces)} × Ø <span data-mm-val="9.525">9.525 mm</span> '
            f'jig bores ({face_summary}; <span data-mm-val="{depth:g}">{depth:g} mm</span> entry depth) — '
            "clamp flush and drive matching pocket screws into the mating piece."
        )

    plate_profs = [
        pr
        for pr in getattr(job, "edge_profiles", ())
        if pr.piece in {p.id for p in plate.pieces}
    ]
    for pr in plate_profs:
        edges_txt = ", ".join(pr.edges)
        items.append(
            f'<strong>Edge routing:</strong> {escape(pr.kind)} '
            f'(<span data-mm-val="{pr.size_mm:g}">{pr.size_mm:g} mm</span>) '
            f'on {escape(pr.piece)} {escape(pr.face.upper())} ({escape(edges_txt)}).'
        )

    roles = {p.role for p in plate.pieces}
    keys = {p.id for p in plate.pieces}
    has_heavy_frame = bool(roles & {"riser-post", "wing-apron"}) or (
        (data or {}).get("family") in ("workbench", "garage", "workshop")
        and any(p.role == "leg" and min(p.size) >= 30.0 for p in plate.pieces)
    ) or any(
        p.role in ("rail", "apron") and min(p.size) >= 30.0 for p in job.pieces
    )
    connections = getattr(job, "connections", ())
    items.extend(_connection_lines(connections, keys))
    if (data or {}).get("requirements", {}).get("joints") and any(
        row["kind"] == "dowel" and row["piece"] in keys for row in connections
    ):
        items.append(
            "<strong>Matched drilling</strong> &middot; Match each station ID in hardware.csv to the "
            "two operations ending in -a and -b in operations.csv. Use the marked face and local "
            "origin of each part. Test depth and fit on scrap before clamping the dry assembly."
        )
    if has_heavy_frame and not connections and (data or {}).get("frame") != "explicit":
        items.append(
            "<strong>Frame joints:</strong> Fasten rail/post junctions with structural 2×4 face/pocket screws "
            'or 5/16" × 3" lag/carriage bolts; check flush-square alignment across diagonals before tightening.'
        )
    elif "leg" in roles:
        items.append(
            "<strong>Leg &amp; frame joints:</strong> Select straight leg stock, check squareness across diagonals when joining rails and aprons, and sand any seams flush before finishing."
        )

    if "caster-block" in roles:
        plate_info = ""
        if job.casters and "plate_mm" in job.casters:
            pm = job.casters["plate_mm"]
            p_vec = ",".join(f"{float(v):g}" for v in pm)
            p_txt = instructions._xyz(pm)
            plate_info = (
                f' (plate centers <span data-mm-vec="{p_vec}">{escape(p_txt)} mm</span>)'
            )
        items.append(
            "<strong>Caster mounting:</strong> Glue and drive 4× 1-1/4&quot; wood screws per block into lower rails/post bottoms; "
            f"pre-drill M6/1/4&quot; caster plate centers{plate_info}."
        )

    plate_wings = [
        w
        for w in getattr(job, "wings", ())
        if w.piece in keys or (w.cleat and w.cleat in keys)
    ]
    if plate_wings or (roles & {"wing", "wing-cleat"}):
        for w in plate_wings:
            pos_str = ""
            b_positions = getattr(w, "bracket_positions", ()) or ()
            if b_positions:
                pos_spans = ", ".join(
                    f'<span data-mm-val="{pos:g}">{pos:g} mm</span>'
                    for pos in b_positions
                )
                pos_str = f" at offsets {pos_spans} along {escape(w.hinge_edge)} hinge edge"
            else:
                b_hw = [f for f in fittings if f.piece == w.piece]
                if b_hw:
                    axis_idx = 1 if w.hinge_edge in ("x-", "x+") else 0
                    offsets = sorted(
                        f.at[axis_idx] - w.hinge_origin[axis_idx] for f in b_hw
                    )
                    pos_spans = ", ".join(
                        f'<span data-mm-val="{off:g}">{off:g} mm</span>'
                        for off in offsets
                    )
                    pos_str = f" at offsets {pos_spans} along {escape(w.hinge_edge)} hinge edge"
            arm_h = getattr(w, "bracket_arm_height_mm", None)
            arm_str = ""
            if arm_h is not None:
                arm_str = (
                    f'; verify solid wood backing across the '
                    f'<span data-mm-val="{arm_h:g}">{arm_h:g} mm</span> '
                    "vertical bracket arm"
                )
            items.append(
                f"<strong>Wing {escape(w.id)}:</strong> Anchor folding brackets{pos_str}{arm_str}. "
                "Add dowel pins or registration cleats for vertical shear alignment when using toggle latches."
            )
        if not plate_wings:
            items.append(
                "<strong>Folding wing:</strong> Anchor brackets into solid framing and add dowel pins or registration cleats "
                "for vertical shear alignment when using toggle latches."
            )

    fixtures = [f for f in fittings if not f.is_mounting_fastener]
    clip_hw = [f for f in fixtures if "figure-8" in f.kind.lower() or "clip" in f.kind.lower()]
    if clip_hw:
        pos_list = ", ".join(
            f'<span data-mm-vec="{f.at[0]:g},{f.at[1]:g}">{escape(instructions._xyz(f.at[:2]))} mm</span>'
            for f in clip_hw[:6]
        )
        if len(clip_hw) > 6:
            pos_list += f" (+{len(clip_hw) - 6} more)"
        items.append(
            f"<strong>Tabletop/shelf clips:</strong> Mark {len(clip_hw)} mounting "
            f"{'position' if len(clip_hw) == 1 else 'positions'} at XY {pos_list}. "
            "Check the clip template against the actual edge thickness before cutting. "
            "Test the fit and allow for seasonal movement."
        )

    has_slide_or_hinge = bool(roles & {"drawer-side", "door"}) or any(
        "slide" in f.kind.lower() or "hinge" in f.kind.lower() for f in fixtures
    ) or any(o.kind in ("hinge-cup", "slide-pilot") for o in ops)
    if has_slide_or_hinge:
        items.append(
            '<strong>Slides &amp; hinges:</strong> Pre-drill <span data-mm-val="2.5">2.5 mm</span> (~3/32") '
            "pilots for slide/hinge plates, confirm screws are included in the pack, and clamp reveals before driving screws."
        )
    elif "drawer-front" in roles:
        items.append(
            "<strong>Drawer front &amp; pull:</strong> Confirm pull hole spacing on scrap, shim even reveals around the opening, and fasten from inside the drawer box."
        )

    if not items:
        return ""
    lis = "".join(f"<li>{item}</li>" for item in items)
    return f'<div class="callout-joinery"><h3>Fasteners &amp; Joinery</h3><ul>{lis}</ul></div>'


def _render_plate(job, data, plate, labels, page, total):
    keys = {p.id for p in plate.pieces}
    ops = [o for o in job.operations if o.piece in keys]
    fittings = [o for o in job.hardware if o.piece in keys]
    plate_profs = [pr for pr in getattr(job, "edge_profiles", ()) if pr.piece in keys]
    subtitle = instructions._summary(len(keys), len(ops), len(fittings))
    if plate_profs:
        noun = "edge profile" if len(plate_profs) == 1 else "edge profiles"
        subtitle += f" / {len(plate_profs)} {noun}"
    svg, hidden = _diagram_svg(job, data, plate, labels)
    has_bores = any(len(o.size) == 1 for o in ops)
    legend_html = (
        "<span>Amber marks visible bores (small dots enlarged).</span>"
        if has_bores
        else '<span class="interactive-hint">Hover or tap a badge or row to highlight parts.</span>'
    )
    if hidden:
        legend_html = "<span>Hidden in projection / " + escape(
            ", ".join(labels[k] for k in sorted(hidden))
        ) + "</span>"
    rows = []
    for p in plate.pieces:
        s_vec = ",".join(f"{v:g}" for v in p.size)
        o_vec = ",".join(f"{v:g}" for v in p.origin)
        chk_id = f"plate-{page}-{p.id}"
        rows.append(
            f'<tr class="part-row" data-part="{escape(p.id)}">'
            f'<td class="chk-cell"><input type="checkbox" class="part-chk" data-chk-id="{escape(chk_id)}" aria-label="Mark {escape(p.id)} placed"></td>'
            f'<td><span class="badge">{escape(labels[p.id])}</span></td>'
            f'<td><strong class="mono">{escape(p.id)}</strong><br><span class="mono" style="color:var(--muted)">{escape(p.material)}</span></td>'
            f'<td class="num mono"><span data-mm-vec="{s_vec}">{escape(instructions._xyz(p.size))}</span><br><span style="color:var(--muted)">@ <span data-mm-vec="{o_vec}">{escape(instructions._xyz(p.origin))}</span></span></td>'
            f"</tr>"
        )
    extra_sections = []
    dup_counts = Counter(
        (p.material, tuple(round(v, 2) for v in p.size))
        for p in plate.pieces
    )
    dup_chips = []
    for (mat, sz), qty in sorted(dup_counts.items()):
        if qty >= 2:
            sz_attr = ",".join(f"{v:g}" for v in sz)
            sz_txt = instructions._xyz(sz)
            dup_chips.append(
                f'<span class="chip">{qty} × <span data-mm-vec="{sz_attr}">{escape(sz_txt)} mm</span> ({escape(mat)})</span>'
            )
    if dup_chips:
        extra_sections.append(
            f'<div><h3>Identical cuts</h3><div class="chips">{"".join(dup_chips)}</div></div>'
        )
    joinery_box = _joinery_callout(job, plate, ops, fittings, data)
    if joinery_box:
        extra_sections.append(joinery_box)
    locator_html = ""
    if data["family"] in joints.FAMILIES:
        op_rows = []
        for op in ops[:6]:
            uv_vec = ",".join(f"{v:g}" for v in op.uv)
            sz_vec = ",".join(f"{v:g}" for v in op.size)
            op_rows.append(
                f'<tr><td class="mono"><strong>{escape(op.id)}</strong></td>'
                f'<td class="num mono">{escape(op.face.upper())} / <span data-mm-vec="{uv_vec}">{escape(instructions._xyz(op.uv))}</span> / <span data-mm-vec="{sz_vec}">{escape(instructions._xyz(op.size))}</span> / <span data-mm-val="{op.depth:g}">{op.depth:g}</span></td></tr>'
            )
        extra_sections.append(
            f"<div><h3>Joint machining</h3><div class='table-wrap'><table><thead><tr><th>Operation</th><th class='num'>Face / UV / Size / Depth</th></tr></thead><tbody>{''.join(op_rows)}</tbody></table></div></div>"
        )
    else:
        if fittings:
            f_chips = "".join(
                f'<span class="chip">{label}</span>' for label in _fitting_labels(fittings)
            )
            extra_sections.append(f'<div><h3>Fittings</h3><div class="chips">{f_chips}</div></div>')
        locator_html = (
            f'<div class="locator"><h3>Front Elevation / XZ (Active in teal)</h3>{_locator_svg(job, keys)}</div>'
        )
    step_label = f"Step {instructions._id(plate.step)}" if plate.step else "Dry Fit"
    step_msg = job.steps[plate.step - 1] if plate.step else job.steps[-1]
    ctx_note = "<span>Gray parts show mounting context.</span>" if plate.context else ""
    size_attr = ",".join(f"{data[k + '_mm']:g}" for k in ("width", "depth", "height"))
    return (
        f'<section class="plate" id="plate-{page}">'
        f'<div class="plate-head"><div><h2>{escape(plate.title)}</h2><div class="plate-sub">{escape(subtitle)}</div></div>'
        f'<div class="plate-meta"><span>ASSEMBLY {instructions._id(page)} / {instructions._id(total)}</span><strong data-mm-size="{size_attr}">{escape(instructions._size(data))}</strong></div></div>'
        f'<div class="plate-grid"><div class="diagram-col"><div class="diagram-box">{svg}<div class="diagram-note">{legend_html}{ctx_note}</div></div>{locator_html}</div>'
        f'<div class="side"><div><h3>Part positions (<span data-unit-label>mm</span>) <span class="progress-pill plate-progress" data-plate-id="plate-{page}">0 / {len(plate.pieces)} placed</span></h3>'
        f'<div class="table-wrap"><table><thead><tr><th class="chk-col" aria-label="Placed">✓</th><th>#</th><th>ID / Material</th><th class="num">Size / Corner XYZ</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></div>'
        f'{"".join(extra_sections)}</div></div>'
        f'<div class="banner"><strong>{escape(step_label)}</strong><span>{escape(step_msg)}</span></div>'
        f"</section>"
    )


def render(job, data):
    """Render a deterministic, offline-viewable HTML assembly packet."""
    plates = instructions._groups(job, data)
    labels = {p.id: instructions._id(i) for i, p in enumerate(job.pieces, 1)}
    require(plates and job.steps, "An assembly needs parts and steps")
    require(
        all(g.step <= len(job.steps) for g in plates), "Assembly step does not exist"
    )
    total = len(plates) + 1
    title = data["family"].replace("-", " ").capitalize() + " assembly"
    cover_svg, _ = _diagram_svg(job, data, None, labels)
    step_items = "".join(
        f'<li><label class="step-label"><input type="checkbox" class="step-chk" data-chk-id="step-{i}">'
        f'<span class="badge">{instructions._id(i)}</span><span class="step-text">{escape(step)}</span></label></li>'
        for i, step in enumerate(job.steps, 1)
    )
    locator_html = (
        f'<div class="locator"><h3>Front Elevation / XZ</h3>{_locator_svg(job, {p.id for p in job.pieces})}</div>'
        if data["family"] not in joints.FAMILIES
        else ""
    )
    size_attr = ",".join(f"{data[k + '_mm']:g}" for k in ("width", "depth", "height"))
    cover = (
        f'<section class="plate" id="plate-1">'
        f'<div class="plate-head"><div><h2>{escape(title)}</h2><div class="plate-sub">{escape(instructions._totals(job))}</div></div>'
        f'<div class="plate-meta"><span>ASSEMBLY 01 / {instructions._id(total)}</span><strong data-mm-size="{size_attr}">{escape(instructions._size(data))}</strong></div></div>'
        f'<div class="plate-grid"><div class="diagram-col"><div class="diagram-box">{cover_svg}'
        f'<div class="diagram-note"><span>Match IDs to panels.csv or cut-list.csv. Refer to operations.csv and hardware.csv for exact locations.</span><span>Not to scale · <span data-unit-label>mm</span></span></div></div>{locator_html}</div>'
        f'<div class="side"><div><h3>Assembly sequence <span class="progress-pill" id="steps-progress">0 / {len(job.steps)} done</span></h3><ol class="steps-list">{step_items}</ol></div></div></div>'
        f'<div class="banner warn"><strong>Before use</strong><span>Verify fit and movement on a dry assembly. Confirm connections, bracing, anchorage and load capacity with a qualified person. The drawings show part locations and do not certify structural performance.</span></div>'
        f"</section>"
    )
    nav_btns = [f'<button type="button" class="active" data-jump="plate-1">01 Overview</button>']
    plate_html = [cover]
    for index, plate in enumerate(plates, 2):
        nav_btns.append(
            f'<button type="button" data-jump="plate-{index}">{instructions._id(index)} {escape(plate.title)}</button>'
        )
        plate_html.append(_render_plate(job, data, plate, labels, index, total))
    default_units = "in" if instructions._is_imperial(data) else "mm"
    imp_default = default_units == "in"
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{escape(data['name'])} · Assembly Guide</title>"
        f"<style>{_CSS}</style></head><body>"
        f"<header><div class='brand'><span>CAD WORKSHOP</span><small>{escape(data['name'])} · {escape(data['family'])}</small></div>"
        f"<nav class='nav' aria-label='Assembly steps'>{''.join(nav_btns)}</nav>"
        f"<div class='tools'><button type='button' id='unit-toggle' class='tool-btn' aria-pressed='{'true' if imp_default else 'false'}'>{'Units: Imperial (in)' if imp_default else 'Units: Metric (mm)'}</button>"
        f"<button type='button' id='print-btn' class='tool-btn'>Print / PDF</button></div></header>"
        f"<main class='wrap' data-asm-project='{escape(data['name'])}' data-default-units='{default_units}'>{''.join(plate_html)}</main>"
        f"<script>{_JS}</script></body></html>"
    )


def write(path, job, data):
    path.write_text(render(job, data), encoding="utf8")


def verify(path, job, data):
    """Reopen assembly.html and verify project metadata, parts, steps, and vector SVG plates."""
    plates = instructions._groups(job, data)
    html = path.read_text(encoding="utf8")
    require(data["name"] in html, "Missing project name in assembly.html")
    require(instructions._size(data) in html, "Missing overall size in assembly.html")
    require(instructions._totals(job) in html, "Missing assembly totals in assembly.html")
    for step in job.steps:
        require(escape(step) in html, "Missing assembly step in assembly.html")
    for plate in plates:
        require(escape(plate.title) in html, f"Missing plate title {plate.title} in assembly.html")
    for p in job.pieces:
        require(f'data-part="{escape(p.id)}"' in html, f"Missing part {p.id} in assembly.html")
    if data["family"] in joints.FAMILIES:
        for op in job.operations[:6]:
            require(escape(op.id) in html, f"Missing joint operation {op.id} in assembly.html")
    svgs = re.findall(r'<svg class="diagram-svg"[^>]*>.*?</svg>', html, flags=re.DOTALL)
    require(len(svgs) == len(plates) + 1, "Missing vector SVG assembly plates in assembly.html")
    require(all("<path" in svg for svg in svgs), "Missing SVG path geometry in assembly.html")
    return {"assembly_html_plates": len(plates) + 1}
