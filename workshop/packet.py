"""Unified HTML build packet generator and loopback viewer server (`cad view`)."""

import base64
import csv
import io
import json
import re
import secrets
import threading
import webbrowser
from collections import deque
from datetime import UTC, datetime
from html import escape, unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from . import core, intent, packet_params
from . import cutting as cut_engine
from .parts.catalog import require
from .review import records

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".toml": "text/plain; charset=utf-8",
    ".pdf": "application/pdf",
    ".step": "application/step",
    ".stp": "application/step",
    ".dxf": "application/dxf",
    ".3mf": "model/3mf",
    ".stl": "model/stl",
    ".glb": "model/gltf-binary",
}

PACKET_HTML_VIEWS = (
    "model.html",
    "assembly.html",
    "cutting.html",
    "labels.html",
    "shop-packet.html",
)

_PACKET_CSS = """
:root{--bg:#f4f7f6;--panel:#ffffff;--ink:#163036;--muted:#526a73;--line:#d1dde0;--teal:#006e63;--amber:#b54708;--pale:#eef4f2;--warn:#fef3c7}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
#app{display:grid;grid-template-rows:auto 1fr;grid-template-columns:minmax(0,1fr);min-height:100vh}
header{position:sticky;top:0;z-index:30;background:var(--ink);color:#fff;border-bottom:3px solid var(--teal);padding:10px 18px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px}
.brand{display:flex;flex-direction:column;gap:2px}
.brand-top{display:flex;align-items:center;gap:8px;font-weight:700;letter-spacing:.03em;font-size:16px}
.pill{font-size:10px;text-transform:uppercase;letter-spacing:.1em;padding:2px 7px;border-radius:4px;background:var(--teal);color:#fff;font-weight:700}
.meta{font-size:12px;color:#c7d8dc;font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
.tabs{display:flex;flex-wrap:wrap;gap:6px}
.tabs button,.unit-btn{display:inline-flex;align-items:center;gap:5px;text-decoration:none;background:rgba(255,255,255,.11);color:#fff;border:1px solid rgba(255,255,255,.22);border-radius:6px;padding:6px 12px;font:600 13px inherit;cursor:pointer}
.tabs button:hover,.unit-btn:hover{background:rgba(255,255,255,.22)}
.tabs button[aria-selected="true"]{background:var(--teal);border-color:var(--teal)}
.unit-btn[aria-pressed="true"]{background:var(--amber);border-color:var(--amber)}
.unit-btn[aria-expanded="true"]{background:var(--teal);border-color:var(--teal)}
.header-right{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.drawer{background:var(--panel);border-bottom:2px solid var(--teal);padding:14px 18px;box-shadow:0 4px 14px rgba(22,48,54,.08)}
.drawer[hidden]{display:none}
.drawer-inner{max-width:1420px;margin:0 auto;display:flex;flex-direction:column;gap:12px}
.drawer-head{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
.drawer-head h2{margin:0;font-size:15px;color:var(--teal);text-transform:uppercase;letter-spacing:.05em}
.drawer-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px}
.param-field{display:flex;flex-direction:column;gap:4px;font-size:12px}
.param-field span{font-weight:600;color:var(--muted);font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
.param-field input,.drawer select{padding:6px 9px;border:1px solid var(--line);border-radius:6px;font:inherit;background:#fff;color:var(--ink)}
.drawer-actions{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.btn-primary{background:var(--teal);color:#fff;border:1px solid var(--teal);border-radius:6px;padding:7px 14px;font:600 13px inherit;cursor:pointer}
.btn-primary:hover{opacity:.92}
.btn-primary:disabled{opacity:.55;cursor:wait}
.derived-list{display:flex;flex-wrap:wrap;gap:8px;font-size:12px;color:var(--muted)}
.derived-chip{background:var(--pale);border:1px solid var(--line);border-radius:6px;padding:3px 8px;font-family:ui-monospace,SFMono-Regular,Consolas,monospace}
.chk-counter{font-size:11.5px;font-weight:700;padding:2px 8px;border-radius:999px;background:#e2f1ed;color:var(--teal)}
.chk-col{width:28px;text-align:center}
.chk-cell{text-align:center;vertical-align:middle}
.shop-chk{accent-color:var(--teal);width:15px;height:15px;cursor:pointer}
tr.row-done td:not(.chk-cell){opacity:.62;text-decoration:line-through}
@media print{.chk-col,.chk-cell,.chk-counter,.drawer,.header-right,.no-print{display:none !important}}
main{padding:16px;max-width:1420px;width:100%;margin:0 auto;min-width:0}
.tab-panel{min-width:0}
.tab-panel[hidden]{display:none}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-bottom:16px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:12px 14px}
.card small{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);margin-bottom:4px}
.card strong{font-size:18px;font-variant-numeric:tabular-nums}
.card > span{display:block;font-size:12px;color:var(--muted);margin-top:2px}
.split{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(320px,1fr);gap:16px;align-items:start}
@media (max-width:980px){.split{grid-template-columns:1fr}}
.box{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden;margin-bottom:16px}
.box-head{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:10px 14px;background:#fafcfb;border-bottom:1px solid var(--line)}
.box-head h2{margin:0;font-size:14px;text-transform:uppercase;letter-spacing:.06em;color:var(--teal)}
.box-body{padding:14px}
.btn-link{display:inline-flex;align-items:center;gap:5px;text-decoration:none;font:600 12px inherit;color:var(--teal);border:1px solid var(--line);background:#fff;padding:4px 10px;border-radius:6px;cursor:pointer}
.btn-link:hover{background:var(--pale)}
.svg-wrap img,.svg-wrap svg{display:block;width:100%;height:auto;border-radius:6px}
.frame-wrap{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.frame-bar{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding:8px 14px;background:#fafcfb;border-bottom:1px solid var(--line);font-size:12.5px;color:var(--muted)}
.frame-bar .actions{display:flex;gap:8px;flex-wrap:wrap}
iframe.viewer-frame{display:block;width:100%;height:calc(100vh - 180px);min-height:560px;border:0;background:#fff}
.md h1,.md h2,.md h3{margin:14px 0 6px;color:var(--ink)}
.md h1{font-size:18px}.md h2{font-size:15px;border-bottom:1px solid var(--line);padding-bottom:3px}.md h3{font-size:13.5px}
.md p{margin:6px 0}.md ul,.md ol{margin:6px 0;padding-left:20px}.md li{margin:3px 0}
.md blockquote{margin:8px 0;padding:8px 12px;background:var(--warn);border-left:3px solid var(--amber);border-radius:4px;font-size:13px}
.md code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px;background:var(--pale);padding:1px 4px;border-radius:4px}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);border-bottom:1px solid var(--line);padding:6px 8px;white-space:nowrap}
td{padding:6px 8px;border-bottom:1px solid #e9f0ef;vertical-align:top}
.search-bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.search-bar input{flex:1;min-width:220px;padding:7px 10px;border:1px solid var(--line);border-radius:6px;font:inherit}
.exports-grid{display:flex;flex-wrap:wrap;gap:8px}
.alert{padding:10px 14px;border-radius:8px;border:1px solid #f2cf8d;background:var(--warn);font-size:13px;margin-bottom:14px}
"""

_UNIT_HELPERS_JS = r"""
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
  function convertDimExpr(text) {
    return text.replace(/-?\d+(?:\.\d+)?(?!°|\d)/g, m => fmtIn(Number(m), true));
  }
  function syncCuttingDoc(doc, imp) {
    if (!doc) return;
    doc.querySelectorAll('header > small, section > small, section > p').forEach(el => {
      if (!el.dataset.origHtml) el.dataset.origHtml = el.innerHTML;
      if (!imp) { el.innerHTML = el.dataset.origHtml; return; }
      let s = el.dataset.origHtml;
      s = s.replace(/Dimensions in millimetres/g, 'Dimensions in inches');
      s = s.replace(/(\d+(?:\.\d+)?)\s*m²/g, (_, n) => `${(Number(n) / 0.09290304).toFixed(2)} ft²`);
      s = s.replace(/(\d+(?:\.\d+)?)\s*m(?=\s|[·.,<]|$)/g, (_, n) => `${(Number(n) / 0.3048).toFixed(2)} ft`);
      s = s.replace(/(\d+(?:\.\d+)?(?:\s*×\s*\d+(?:\.\d+)?)*)\s*mm(?=\s|[·.,<]|$)/g, (_, nums) =>
        nums.split(/\s*×\s*/).map(v => fmtIn(Number(v), true)).join(' × ')
      );
      el.innerHTML = s;
    });
    doc.querySelectorAll('table').forEach(tbl => {
      const ths = [...tbl.querySelectorAll('thead th')];
      const dimCols = new Set();
      ths.forEach((th, idx) => {
        if (!th.dataset.origText) th.dataset.origText = th.textContent;
        const orig = th.dataset.origText.trim();
        if (/^(Size \(mm\)|X, Y|Placed size|X|Blank length)$/.test(orig)) {
          dimCols.add(idx);
          th.textContent = imp ? orig.replace('(mm)', '(in)') : orig;
        }
      });
      tbl.querySelectorAll('tbody tr').forEach(tr => {
        [...tr.children].forEach((td, idx) => {
          if (!dimCols.has(idx)) return;
          if (!td.dataset.origText) td.dataset.origText = td.textContent;
          const orig = td.dataset.origText.trim();
          if (!imp) { td.textContent = td.dataset.origText; td.title = ''; return; }
          if (!orig || orig === '—') return;
          td.textContent = convertDimExpr(orig);
          td.title = orig + ' mm';
        });
      });
    });
  }
"""

_PACKET_SHARED_JS = _UNIT_HELPERS_JS + r"""
  const unitBtn = document.getElementById('unit-toggle');
  const appEl = document.getElementById('app');
  const unitStorageKey = appEl && appEl.dataset.project ? ('cad_workshop_units:' + appEl.dataset.project) : 'cad_workshop_units';
  let currentUnits = (appEl && appEl.dataset.defaultUnits === 'mm') ? 'mm' : 'in';
  try {
    const saved = localStorage.getItem(unitStorageKey);
    if (saved === 'in' || saved === 'mm') currentUnits = saved;
  } catch (_) {}

  function applyUnits(units, afterApply) {
    currentUnits = units === 'mm' ? 'mm' : 'in';
    const imp = currentUnits === 'in';
    if (unitBtn) {
      unitBtn.setAttribute('aria-pressed', imp ? 'true' : 'false');
      unitBtn.textContent = imp ? 'Units: Imperial (in)' : 'Units: Metric (mm)';
    }
    const getAttr = (el, k) => el.getAttribute(k);
    const setAttr = (el, k, v) => el.setAttribute(k, v);
    const withOrig = (el, fn) => {
      let orig = getAttr(el, 'data-orig-text');
      if (orig === null) { orig = el.textContent; setAttr(el, 'data-orig-text', orig); }
      fn(orig);
    };
    const fmtMmNum = n => (Number.isFinite(n) ? String(Number(n.toFixed(3))) : '');
    const isImpText = s => /(?:\bin\b|")/.test(s);
    document.querySelectorAll('[data-unit-label]').forEach(el => {
      withOrig(el, orig => {
        if (orig === 'mm' || orig === 'in') el.textContent = imp ? 'in' : 'mm';
        else if (imp) el.textContent = orig.replace(/\bMM\b/g, 'IN').replace(/\bmm\b/g, 'in');
        else el.textContent = orig.replace(/\bIN\b/g, 'MM').replace(/\bin\b/g, 'mm');
      });
    });
    document.querySelectorAll('[data-mm-size]').forEach(el => {
      withOrig(el, orig => {
        const nums = getAttr(el, 'data-mm-size').split(',').map(Number);
        if (imp) {
          if (el.closest('#shop-cutting') && getAttr(el, 'data-mm-unit') !== 'in') {
            el.textContent = nums.map(n => fmtIn(n, true)).join(' × ');
          } else {
            el.textContent = nums.map(n => fmtIn(n, false)).join(' × ') + ' in';
          }
          if ('title' in el) el.title = nums.map(fmtHint).join(' × ');
        } else {
          if (isImpText(orig)) {
            const suffix = getAttr(el, 'data-mm-unit') === 'in' ? ' mm' : '';
            el.textContent = nums.map(fmtMmNum).join(' × ') + suffix;
          } else {
            el.textContent = orig;
          }
          if ('title' in el) el.title = '';
        }
      });
    });
    for (const [attr, sep] of [['data-mm-pos', ', '], ['data-mm-vec', ' × ']]) {
      document.querySelectorAll(`[${attr}]`).forEach(el => {
        withOrig(el, orig => {
          const nums = getAttr(el, attr).split(',').map(Number);
          if (imp) {
            el.textContent = nums.map(n => fmtIn(n, true)).join(sep);
            if ('title' in el) el.title = nums.map(fmtHint).join(sep);
          } else { el.textContent = orig; if ('title' in el) el.title = ''; }
        });
      });
    }
    document.querySelectorAll('[data-col-mm]').forEach(th => {
      const orig = getAttr(th, 'data-col-mm');
      th.textContent = imp ? orig.replace(/(?:_mm|\s*\(mm\))$/i, ' (in)') : orig;
    });
    document.querySelectorAll('[data-mm-val]').forEach(el => {
      withOrig(el, orig => {
        const n = Number(getAttr(el, 'data-mm-val'));
        if (imp) {
          const suffix = getAttr(el, 'data-mm-unit') === 'in' ? ' in' : '';
          el.textContent = fmtIn(n, !suffix) + suffix;
          if ('title' in el) el.title = fmtHint(n);
        } else {
          if (isImpText(orig)) {
            const suffix = getAttr(el, 'data-mm-unit') === 'in' ? ' mm' : '';
            el.textContent = fmtMmNum(n) + suffix;
          } else {
            el.textContent = orig;
          }
          if ('title' in el) el.title = '';
        }
      });
    });
    document.querySelectorAll('[data-kgf-val]').forEach(el => {
      withOrig(el, orig => {
        el.textContent = imp ? `${(Number(getAttr(el, 'data-kgf-val')) * 2.2046226).toFixed(1)} lbf` : orig;
      });
    });
    document.querySelectorAll('[data-m-val]').forEach(el => {
      withOrig(el, orig => {
        el.textContent = imp ? `${(Number(getAttr(el, 'data-m-val')) / 0.3048).toFixed(2)} ft` : orig;
      });
    });
    document.querySelectorAll('[data-m2-val]').forEach(el => {
      withOrig(el, orig => {
        el.textContent = imp ? `${(Number(getAttr(el, 'data-m2-val')) / 0.09290304).toFixed(2)} ft²` : orig;
      });
    });
    document.querySelectorAll('[data-mm-group]').forEach(el => {
      withOrig(el, orig => {
        if (imp) {
          const converted = fmtGroupIn(getAttr(el, 'data-mm-group'));
          if (converted) { el.textContent = converted; if ('title' in el) el.title = orig; }
        } else { el.textContent = orig; if ('title' in el) el.title = ''; }
      });
    });
    document.querySelectorAll('#shop-cutting svg title').forEach(el => {
      withOrig(el, orig => {
        if (imp) {
          const converted = fmtOffcutIn(orig);
          if (converted) el.textContent = converted;
        } else { el.textContent = orig; }
      });
    });
    if (afterApply) afterApply(imp);
  }

  function initUnits(afterApply) {
    if (unitBtn) {
      unitBtn.addEventListener('click', () => {
        const next = currentUnits === 'in' ? 'mm' : 'in';
        try { localStorage.setItem(unitStorageKey, next); } catch (_) {}
        applyUnits(next, afterApply);
      });
    }
    applyUnits(currentUnits, afterApply);
  }

  function initShopChecks(syncDuplicates) {
    const shopKey = appEl && appEl.dataset.shopKey ? 'cad_shop_checks_' + appEl.dataset.shopKey : null;
    let savedShopChecks = {};
    if (shopKey) {
      try {
        const raw = localStorage.getItem(shopKey);
        if (raw) savedShopChecks = JSON.parse(raw) || {};
      } catch (_) {}
    }
    function updateShopCounters() {
      document.querySelectorAll('.chk-counter[data-chk-group]').forEach(badge => {
        const box = badge.closest('.box');
        if (!box) return;
        const chks = [...box.querySelectorAll('.shop-chk')];
        badge.textContent = `${chks.filter(c => c.checked).length} / ${chks.length} checked`;
      });
    }
    function syncShopRow(chk) {
      const tr = chk.closest('tr');
      if (tr) tr.classList.toggle('row-done', chk.checked);
    }
    document.querySelectorAll('.shop-chk').forEach(chk => {
      const id = chk.dataset.chkId;
      if (id && savedShopChecks[id]) chk.checked = true;
      syncShopRow(chk);
      chk.addEventListener('change', () => {
        if (id) {
          if (chk.checked) savedShopChecks[id] = true;
          else delete savedShopChecks[id];
          if (shopKey) {
            try { localStorage.setItem(shopKey, JSON.stringify(savedShopChecks)); } catch (_) {}
          }
          if (syncDuplicates) {
            document.querySelectorAll('.shop-chk').forEach(other => {
              if (other.dataset.chkId === id) {
                other.checked = chk.checked;
                syncShopRow(other);
              }
            });
          } else {
            syncShopRow(chk);
          }
        } else {
          syncShopRow(chk);
        }
        updateShopCounters();
      });
    });
    updateShopCounters();
  }
"""

_PACKET_JS = r"""
(() => {
  const tabs = [...document.querySelectorAll('[role="tab"]')];
  const panels = [...document.querySelectorAll('.tab-panel')];
  function activate(id) {
    tabs.forEach(t => {
      const on = t.dataset.tab === id;
      t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    panels.forEach(p => {
      p.hidden = p.id !== 'tab-' + id;
    });
    if (location.hash !== '#' + id) {
      history.replaceState(null, '', '#' + id);
    }
  }
  tabs.forEach(t => t.addEventListener('click', () => activate(t.dataset.tab)));
  const init = location.hash.replace('#', '');
  if (init && document.getElementById('tab-' + init)) activate(init);
  const filter = document.getElementById('schedule-filter');
  if (filter) {
    filter.addEventListener('input', () => {
      const q = filter.value.trim().toLowerCase();
      document.querySelectorAll('#tab-schedules tbody tr').forEach(tr => {
        tr.hidden = q && !tr.textContent.toLowerCase().includes(q);
      });
    });
  }
""" + _PACKET_SHARED_JS + r"""
  function syncFrames() {
    for (const sel of ['iframe[src="assembly.html"]', 'iframe[src="model.html"]', 'iframe[src="cutting.html"]']) {
      const fr = document.querySelector(sel);
      if (fr && fr.contentWindow) {
        try { fr.contentWindow.postMessage({ type: 'cad-units', units: currentUnits }, location.origin); } catch (_) {}
      }
    }
    const cut = document.querySelector('iframe[src="cutting.html"]');
    if (cut && cut.contentDocument && !cut.contentDocument.querySelector('[data-mm-val], [data-mm-size]')) {
      try { syncCuttingDoc(cut.contentDocument, currentUnits === 'in'); } catch (_) {}
    }
  }

  document.querySelectorAll('iframe.viewer-frame').forEach(f => {
    f.addEventListener('load', syncFrames);
  });
  document.querySelectorAll('[data-print-frame]').forEach(btn => {
    btn.addEventListener('click', () => {
      const frame = btn.closest('.frame-wrap')?.querySelector('iframe');
      if (frame && frame.contentWindow) {
        frame.contentWindow.focus();
        frame.contentWindow.print();
      } else {
        window.print();
      }
    });
  });
  initUnits(() => syncFrames());
  initShopChecks(true);

  const measBtn = document.getElementById('measurements-btn');
  const measDrawer = document.getElementById('measurements-drawer');
  if (measBtn && measDrawer) {
    measBtn.addEventListener('click', () => {
      const open = measDrawer.hidden;
      measDrawer.hidden = !open;
      measBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }
  const rebuildBtn = document.getElementById('rebuild-btn');
  const rebuildStatus = document.getElementById('rebuild-status');
  if (rebuildBtn && measDrawer) {
    rebuildBtn.addEventListener('click', async () => {
      const token = measDrawer.dataset.csrf || '';
      const updates = {};
      measDrawer.querySelectorAll('.param-input[data-param-key]').forEach(inp => {
        updates[inp.dataset.paramKey] = inp.value;
      });
      const presetEl = document.getElementById('stock-preset-select');
      const body = { updates, packet: appEl.dataset.packet };
      if (presetEl) body.stock_preset = presetEl.value;
      rebuildBtn.disabled = true;
      if (rebuildStatus) rebuildStatus.textContent = 'Rebuilding project…';
      try {
        const res = await fetch('/api/rebuild', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CAD-Token': token,
          },
          body: JSON.stringify(body),
        });
        const payload = await res.json().catch(() => ({}));
        if (!res.ok || !payload.ok) {
          if (rebuildStatus) rebuildStatus.textContent = 'Error: ' + (payload.error || res.statusText);
          rebuildBtn.disabled = false;
          return;
        }
        if (rebuildStatus) rebuildStatus.textContent = 'Rebuilt ' + (payload.revision || '') + '. Reloading…';
        location.reload();
      } catch (err) {
        if (rebuildStatus) rebuildStatus.textContent = 'Error: ' + (err && err.message ? err.message : 'Request failed');
        rebuildBtn.disabled = false;
      }
    });
  }

})();
"""


def _inline_md(escaped_text):
    # Protect inline code spans from emphasis parsing.
    code_spans = []

    def _stash(match):
        code_spans.append(f"<code>{match.group(1)}</code>")
        return f"\x00CODE{len(code_spans) - 1}\x00"

    text = re.sub(r"`([^`]+)`", _stash, escaped_text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*\s][^*]*?[^*\s]|[^*\s])\*(?!\*)", r"<em>\1</em>", text)
    for idx, span in enumerate(code_spans):
        text = text.replace(f"\x00CODE{idx}\x00", span)
    return text


def _render_brief(md_text):
    """Safely render Markdown brief text after escaping all raw HTML."""
    lines = escape(md_text).splitlines()
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("### "):
            out.append(f"<h3>{_inline_md(stripped[4:])}</h3>")
            i += 1
        elif stripped.startswith("## "):
            out.append(f"<h2>{_inline_md(stripped[3:])}</h2>")
            i += 1
        elif stripped.startswith("# "):
            out.append(f"<h1>{_inline_md(stripped[2:])}</h1>")
            i += 1
        elif stripped.startswith("&gt; "):
            quotes = []
            while i < len(lines) and lines[i].strip().startswith("&gt; "):
                quotes.append(_inline_md(lines[i].strip()[5:]))
                i += 1
            out.append(f"<blockquote>{'<br>'.join(quotes)}</blockquote>")
        elif "|" in stripped and i + 1 < len(lines) and re.fullmatch(r"\|?[\s:\-|]+\|?", lines[i + 1].strip()):
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and "|" in lines[i]:
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                rows.append(cells)
                i += 1
            ths = "".join(f"<th>{_inline_md(h)}</th>" for h in headers)
            trs = "".join(
                "<tr>" + "".join(f"<td>{_inline_md(c)}</td>" for c in r) + "</tr>"
                for r in rows
            )
            out.append(
                f"<div class='table-wrap'><table><thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table></div>"
            )
        elif stripped.startswith("- "):
            items = []
            while i < len(lines) and lines[i].lstrip().startswith("- "):
                items.append(f"<li>{_inline_md(lines[i].lstrip()[2:])}</li>")
                i += 1
            out.append(f"<ul>{''.join(items)}</ul>")
        elif re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < len(lines) and re.match(r"^\d+\.\s+", lines[i].strip()):
                items.append(
                    f"<li>{_inline_md(re.sub(r'^\d+\.\s+', '', lines[i].strip()))}</li>"
                )
                i += 1
            out.append(f"<ol>{''.join(items)}</ol>")
        else:
            para = []
            while (
                i < len(lines)
                and lines[i].strip()
                and not lines[i].strip().startswith(("#", "- ", "&gt; "))
                and not re.match(r"^\d+\.\s+", lines[i].strip())
            ):
                para.append(_inline_md(lines[i].strip()))
                i += 1
            out.append(f"<p>{' '.join(para)}</p>")
    return "".join(out)


_verified = deque(maxlen=32)
_verified_lock = threading.Lock()


def _fingerprint(value):
    # Preserve term order for weighted intent rules, including floating-point sums.
    return records.sha(json.dumps(value, allow_nan=False).encode())


def _check_once(key, check, *args):
    """Remember successful computations only. Never cache file contents or errors."""
    digest = _fingerprint(key)
    with _verified_lock:
        for token, result in _verified:
            if digest == token:
                return result
    result = check(*args)
    with _verified_lock:
        _verified.append((digest, result))
    return result


def _wood_cutting(rec, dest):
    """Replay on changed inputs. Even on a hit verify every published artifact."""
    dest = records.regular(dest, True)
    report, cfg = cut_engine.plan_inputs(rec, dest)

    def replay():
        passes = []
        cut_engine.verify_plan(rec, dest, report, cfg, passes=passes)
        return tuple(passes)

    passes = _check_once(("cut", rec.folder.name, rec.identity(), dest.name, report, cfg), replay)
    files = {}
    for name in cut_engine.WOOD_FILES:
        path = records.regular(dest / name)
        require(records.sha(path.read_bytes()) == report["sha256"][name],
                f"Cutting file changed: {name}")
        files[name] = path
    return {"directory": dest, "report": report, "files": files, "passes": passes}


def _latest_cutting(folder, rec):
    out = records.regular(folder / "out", True) if (folder / "out").exists() else None
    if out is None:
        return None
    dirs = sorted((p for p in out.iterdir() if _CUT_DIR_RE.fullmatch(p.name)), reverse=True)
    if rec.kind == "wood" and dirs:
        # A bad or stale newest run must never select a previous cutting job.
        return _wood_cutting(rec, dirs[0])
    identity = rec.identity()
    for d in dirs:
        try:
            dir_reg = records.regular(d, True)
            raw = records.regular(dir_reg / "checks.json").read_bytes()
            report = json.loads(raw)
            origin = report.get("source", report)
            if not all(origin.get(k) == v for k, v in identity.items()):
                continue
            hashes = report.get("sha256")
            if not isinstance(hashes, dict):
                continue
            files = {}
            for key, digest in hashes.items():
                path = records.regular(dir_reg / key)
                if records.sha(path.read_bytes()) != digest:
                    raise ValueError(f"Modified cutting file {key}")
                files[key] = path
            return {"directory": dir_reg, "report": report, "files": files}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def collect(folder, revision=None):
    """Gather hash-verified exports, optional matching cut plan, and optional brief.md."""
    folder = records.regular(folder, True)
    rec = records.read(folder, revision)
    spec = intent.current(folder) if rec.kind == "wood" else None
    intent_digest = _fingerprint(spec)
    if spec is not None:
        _check_once(("intent", folder.name, rec.identity(), intent_digest), intent.enforce, rec, spec)
    info = records.describe(rec)
    allowed = {}
    for name in rec.report["sha256"]:
        allowed[name] = records.regular(rec.directory / name)
    allowed["checks.json"] = records.regular(rec.directory / "checks.json")
    cutting = _latest_cutting(folder, rec)
    if cutting:
        for name, path in cutting["files"].items():
            if name not in allowed:
                allowed[name] = path
    brief_md = None
    brief_path = folder / "brief.md"
    if brief_path.exists() or brief_path.is_symlink():
        brief_md = records.regular(brief_path).read_text(encoding="utf-8-sig")
    if rec.kind == "wood":
        require(_fingerprint(intent.current(folder)) == intent_digest,
                "Requirements changed during validation. Refresh the packet.")
    return {
        "project": folder.name,
        "rec": rec,
        "info": info,
        "intent_digest": intent_digest,
        "cutting": cutting,
        "brief_md": brief_md,
        "allowed_files": allowed,
    }


def _is_number(val):
    if not val:
        return False
    try:
        float(val)
        return True
    except ValueError:
        return False


_GROUP_MM_RE = re.compile(r"^.*?\S\s+\d+(?:\.\d+)?(?:\s+x\s+\d+(?:\.\d+)?)?\s+mm$")


def _csv_table(title, raw_bytes, *, checklist_key=None):
    rows = list(csv.reader(io.StringIO(raw_bytes.decode("utf-8-sig"))))
    if not rows:
        return ""
    header, body = rows[0], rows[1:]
    mm_cols = {i for i, h in enumerate(header) if h.endswith("_mm")}
    money_cols = {i for i, h in enumerate(header) if h in ("unit_cost", "cost")}
    ids_cols = {i for i, h in enumerate(header) if h == "ids"}
    chk_th = '<th class="chk-col" aria-label="Done">✓</th>' if checklist_key else ""
    ths = chk_th + "".join(
        f'<th data-col-mm="{escape(h)}">{escape(h)}</th>' if i in mm_cols else f"<th>{escape(h)}</th>"
        for i, h in enumerate(header)
    )
    trs = []
    for row_idx, r in enumerate(body, 1):
        cells = []
        if checklist_key:
            row_id = r[0].strip() if r else ""
            chk_id = f"{checklist_key}:{row_idx}:{row_id}"
            cells.append(
                f'<td class="chk-cell"><input type="checkbox" class="shop-chk" '
                f'data-chk-id="{escape(chk_id)}" aria-label="Check {escape(row_id or str(row_idx))}"></td>'
            )
        for i, c in enumerate(r):
            stripped = c.strip()
            if i in mm_cols and _is_number(stripped):
                cells.append(f'<td data-mm-val="{escape(stripped)}">{escape(c)}</td>')
            elif _GROUP_MM_RE.match(stripped):
                cells.append(f'<td data-mm-group="{escape(stripped, quote=True)}">{escape(c)}</td>')
            elif i in money_cols and _is_number(stripped):
                val = float(stripped)
                fmt = f"{val:.2f}" if abs(val - round(val, 2)) < 1e-6 else stripped
                cells.append(f'<td class="num">{escape(fmt)}</td>')
            elif i in ids_cols:
                tokens = stripped.split()
                if len(tokens) > 6:
                    preview = ", ".join(tokens[:2]) + f" … ({len(tokens)} total)"
                    cells.append(
                        f'<td class="ids-cell"><details><summary>{escape(preview)}</summary>'
                        f'<span class="mono">{escape(", ".join(tokens))}</span></details></td>'
                    )
                else:
                    cells.append(f'<td class="ids-cell mono">{escape(", ".join(tokens))}</td>')
            else:
                cells.append(f"<td>{escape(c)}</td>")
        trs.append("<tr>" + "".join(cells) + "</tr>")
    counter = (
        f'<span class="chk-counter" data-chk-group="{escape(checklist_key)}">0 / {len(body)} checked</span>'
        if checklist_key
        else ""
    )
    return (
        f'<div class="box"><div class="box-head"><h2>{escape(title)} ({len(body)})</h2>{counter}</div>'
        f'<div class="box-body table-wrap"><table><thead><tr>{ths}</tr></thead><tbody>{"".join(trs)}</tbody></table></div></div>'
    )


def _overview_parts(bundle):
    rec = bundle["rec"]
    info = bundle["info"]
    allowed = bundle["allowed_files"]
    cutting = bundle["cutting"]
    metrics = info["metrics"]
    findings = info["findings"]

    dims = metrics.get("size_mm") or metrics.get("envelope_mm") or []
    dims_attr = ",".join(f"{float(v):g}" for v in dims)
    dims_str = " × ".join(f"{float(v):g}" for v in dims) + (" mm" if dims else "")
    cards = []
    if dims_str:
        cards.append(
            (
                "Envelope",
                f'<strong data-mm-size="{dims_attr}">{escape(dims_str)}</strong>',
                escape(f"{rec.kind} · {metrics.get('family', rec.kind)}"),
            )
        )
    def _plural(count, singular, plural=None):
        return f"{count} {singular if count == 1 else (plural or singular + 's')}"

    if "pieces" in metrics:
        cards.append(
            (
                "Wood & Operations",
                f"<strong>{_plural(metrics['pieces'], 'piece')}</strong>",
                escape(
                    f"{_plural(metrics.get('panels', 0), 'panel')} · {_plural(metrics.get('boards', 0), 'board')} · {_plural(metrics.get('operations', 0), 'op')}"
                ),
            )
        )
    if "hardware_count" in metrics:
        hw_sub = str(metrics.get("currency", ""))
        if cutting and isinstance(cutting["report"].get("costs"), dict):
            hw_cost = cutting["report"]["costs"].get("hardware")
            if missing := cutting["report"].get("unpriced_hardware"):
                hw_sub = f"{missing} unpriced"
            elif hw_cost is not None:
                hw_sub = f"{cutting['report'].get('currency', hw_sub)} {float(hw_cost):.2f} est."
        cards.append(
            (
                "Hardware",
                f"<strong>{_plural(metrics['hardware_count'], 'item')}</strong>",
                escape(hw_sub),
            )
        )
    if "finished_elevation_mm" in metrics:
        elev = metrics["finished_elevation_mm"]
        tip_kgf = metrics.get("tipping_horizontal_force_kgf", 0)
        cards.append(
            (
                "Mobility & Elevation",
                f'<strong data-mm-val="{elev:g}" data-mm-unit="in">{elev:g} mm</strong>',
                f"{metrics.get('caster_count', 4)} casters · tip horiz <span data-kgf-val=\"{tip_kgf:g}\">{tip_kgf:g} kgf</span>",
            )
        )
    if cutting:
        cr = cutting["report"]
        cards.append(
            (
                "Cut Plan Estimate",
                ("<strong>Incomplete pricing</strong>" if cr.get("unpriced_hardware") else
                 f"<strong>{escape(cr['currency'])} {cr['estimated_cost']:.2f}</strong>"),
                f"{cr['stock_count']} stock · <span style='white-space:nowrap'><span data-mm-val=\"{cr['kerf_mm']:g}\" data-mm-unit=\"in\">{cr['kerf_mm']} mm</span> kerf</span>",
            )
        )
    cut_warnings = list(((cutting or {}).get("report") or {}).get("warnings") or [])
    alert_items = list(findings) + cut_warnings
    cards.append(
        (
            "Validation & Review",
            f"<strong>{_plural(len(alert_items), 'finding')}</strong>",
            escape(rec.directory.name),
        )
    )
    cards_html = "".join(
        f'<div class="card"><small>{escape(k)}</small>{val_html}<span>{sub_html}</span></div>'
        for k, val_html, sub_html in cards
    )

    alerts = ""
    if alert_items:
        items = "".join(
            f"<li><strong>{escape(f.get('location', ''))}</strong>"
            f"{' <code>' + escape(f['code']) + '</code>' if f.get('code') and f.get('code') != 'CONCEPT_ONLY' else ''}"
            f": {escape(f.get('action', ''))}</li>"
            for f in alert_items
        )
        alerts = f'<div class="alert"><strong>Review Findings</strong><ul>{items}</ul></div>'

    svg_box = ""
    if "review.svg" in allowed:
        inline_svg = _safe_inline_svg(_read_verified(bundle, "review.svg"))
        svg_box = (
            '<div class="box"><div class="box-head"><h2>Orthographic Review</h2>'
            '<a class="btn-link no-print" href="review.svg" target="_blank" rel="noopener">Open SVG</a></div>'
            f'<div class="box-body svg-wrap">{inline_svg}</div></div>'
        )
    brief_box = ""
    if bundle["brief_md"]:
        brief_box = (
            '<div class="box brief-box"><div class="box-head"><h2>Project Brief &amp; Pre-Cut Checks</h2></div>'
            f'<div class="box-body md">{_render_brief(bundle["brief_md"])}</div></div>'
        )
    return dims_attr, dims_str, cards_html, alerts, svg_box, brief_box


def _render_measurements_drawer(csrf_token, editable_params):
    if not (csrf_token and editable_params and editable_params.get("editable")):
        return ""
    units = editable_params.get("units", "mm")
    warnings = editable_params.get("warnings") or []
    warn_html = ""
    if warnings:
        items = "".join(f"<li>{escape(w)}</li>" for w in warnings)
        warn_html = f'<div class="alert"><strong>Stock Advisories</strong><ul>{items}</ul></div>'

    preset_html = ""
    presets = editable_params.get("stock_presets") or []
    current_preset = editable_params.get("stock_preset") or ""
    if presets:
        opts = ['<option value="">Custom / none</option>']
        for p in presets:
            sel = " selected" if p["id"] == current_preset else ""
            opts.append(
                f'<option value="{escape(p["id"])}"{sel}>{escape(p["label"])}</option>'
            )
        preset_html = (
            '<label class="param-field"><span>stock_preset</span>'
            f'<select id="stock-preset-select">{"".join(opts)}</select></label>'
        )

    base_inputs = []
    for p in editable_params.get("base_params") or []:
        base_inputs.append(
            f'<label class="param-field"><span>{escape(p["key"])} ({escape(units)})</span>'
            f'<input type="text" class="param-input" data-param-key="{escape(p["key"])}" '
            f'value="{escape(str(p["raw"]))}"></label>'
        )
    grid_inner = preset_html + "".join(base_inputs)
    if not grid_inner:
        grid_inner = '<p style="margin:0;color:var(--muted)">No scalar [params] defined in design.toml.</p>'

    derived = editable_params.get("derived_params") or []
    derived_html = ""
    if derived:
        chips = "".join(
            f'<span class="derived-chip">{escape(d["key"])} = {d["value"]:g} '
            f'<small>({escape(str(d["formula"]))})</small></span>'
            if d.get("value") is not None
            else f'<span class="derived-chip">{escape(d["key"])} ({escape(str(d["formula"]))})</span>'
            for d in derived
        )
        derived_html = f'<div class="derived-list"><strong>Derived:</strong>{chips}</div>'

    return (
        f'<section id="measurements-drawer" class="drawer" hidden data-csrf="{escape(csrf_token)}">'
        '<div class="drawer-inner">'
        f'<div class="drawer-head"><h2>Measurements &amp; Stock Preset (<span data-unit-label>{escape(units)}</span>)</h2>'
        '<span style="font-size:12px;color:var(--muted)">Enter decimals or fractions (e.g. 13-3/16, 23/32)</span></div>'
        f'{warn_html}<div class="drawer-grid">{grid_inner}</div>{derived_html}'
        '<div class="drawer-actions"><button type="button" id="rebuild-btn" class="btn-primary">Save &amp; Rebuild</button>'
        '<span id="rebuild-status" role="status" aria-live="polite" style="font-size:12.5px;color:var(--muted)"></span></div>'
        '</div></section>'
    )


def _shop_key(bundle):
    key = f"{bundle['project']}_{bundle['rec'].directory.name}"
    if bundle["cutting"]:
        key += "_" + bundle["cutting"]["directory"].name
    return key


def _piece_advisories(findings):
    """Link checked review evidence to part IDs without parsing translated prose."""
    notes = {}

    def add(keys, message):
        for key in keys:
            notes.setdefault(key, set()).add(message)

    for finding in findings:
        code, evidence = finding["code"], finding["evidence"]
        if code == "UNFASTENED_WOOD_PART":
            add(evidence["pieces"], "No modeled connection found. Confirm how this piece attaches.")
        elif code == "SLIDE_PATTERN_PENDING":
            for item in evidence:
                add([item["moving"], item["support"]], finding["action"])
        elif code == "NARROW_POCKET_HOLE_PAIR":
            for item in evidence:
                add([item["piece"]], "Crowded pocket holes on " + item["face"] + ". Check jig spacing and edge margins before drilling.")
        elif code == "DOUBLE_FRONT_HANDLE_BOLT":
            for item in evidence:
                add([item["front"], item["subfront"]], "Check pull bolt length through both layers of the drawer front.")
        elif code == "SCREW_ON_GLUE_SEAM":
            for item in evidence:
                add([item["owner"], *item["receiving_pair"]], "Check the pocket screw path near the glue seam.")
        elif code == "POCKET_SCREW_TIP_COLLISION":
            for item in evidence:
                add([item["receiving"], *item["owners"]], "Check intersecting pocket screw paths before drilling.")
        elif code == "TRAPPED_CROSS_GRAIN_PANEL":
            for item in evidence:
                add([*item["boards"], *item["legs"]], "Check clearance at the notches for seasonal wood movement.")
    return notes


def _build_guide(bundle, *, paper=False):
    rec = bundle["rec"]
    if rec.kind != "wood":
        return None
    from .wood import guide

    cut = bundle["cutting"]
    info = guide.make(
        rec, None if paper else _read_verified(bundle, "model.html").decode("utf-8-sig"),
        _read_csv_rows(bundle, "shop.csv"), _read_csv_rows(bundle, "stock.csv"),
        _read_csv_rows(bundle, "shopping.csv"), cut["report"] if cut else {},
        include_pdf=not paper,
    )
    info["cutId"] = cut["directory"].name if cut else ""
    notes = _piece_advisories(bundle["info"]["findings"])
    for part in info["parts"]:
        if part["id"] in notes:
            part["advisories"] = sorted(notes[part["id"]])
    if cut and not paper:
        by_stock = {b["stock"]: b for b in info["boards"]}
        for stock, uid, axis, x, y, w, h, bounds in cut["passes"]:
            by_stock[stock]["usable"] = bounds
            by_stock[stock].setdefault("passes", []).append(
                dict(id=uid, axis=axis, x=x, y=y, w=w, h=h)
            )
    return info


def _bench_modules(app):
    """File packets carry the pinned renderer and controls with no CDN or build step."""
    modules = {}
    for name in ("vendor/three.core.min.js", "vendor/three.module.min.js",
                 "vendor/OrbitControls.js", "js/studio-materials.js", "js/shop-world.js"):
        source = (app / name).read_text(encoding="utf8")
        # Modules loaded from data URLs need absolute or import-mapped specifiers.
        for prefix in ("./", "../vendor/"):
            for module in modules:
                source = source.replace(prefix + module[4:], module)
        modules["cad-" + Path(name).name] = (
            "data:text/javascript;base64," + base64.b64encode(source.encode()).decode()
        )
    return '<script type="importmap">' + json.dumps({"imports": modules}) + '</script>'


def _guide_assets(bundle, *, paper=False, portable=True):
    data = _build_guide(bundle, paper=paper)
    if data is None:
        return "", "", ""
    app = Path(__file__).parent / "app"
    css = (app / "build-along.css").read_text(encoding="utf8")
    viewer = "" if paper else (app / "viewer.js").read_text(encoding="utf8")
    js = (app / "js" / "build-along.js").read_text(encoding="utf8")
    # Offline packets have no module server. Inline the same process player.
    motion = (app / "js" / "shop-motion.js").read_text(encoding="utf8")
    js, count = re.subn(r'^import [^;]+ from "\./shop-motion\.js";', lambda _: motion, js, flags=re.M)
    require(count == 1, "Missing Build Along motion module")
    bench = _bench_modules(app) if portable and not paper else ""
    js = js.replace('import("./shop-world.js")', 'import("cad-shop-world.js")')
    raw = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    args = 'null,{print:true,units:units()}' if paper else (
        'view,{units:units()}' if bench else 'view,{units:units(),bench:false}'
    )
    mount = (
        f'<script type="module">{viewer}\n{js}\n'
        'const guideRoot=document.getElementById("build-guide");'
        'const units=()=>document.getElementById("unit-toggle").getAttribute("aria-pressed")==="true"?"in":"mm";'
        'const data=JSON.parse(document.getElementById("guide-data").textContent);'
        f'const guide=mountGuide(guideRoot,data,{args});'
        'document.getElementById("unit-toggle").addEventListener("click",()=>guide.setUnits(units()));'
        '</script>'
    )
    return css, '<div class="build-along" id="build-guide"></div>', (
        bench + '<script type="application/json" id="guide-data">' + raw + "</script>" + mount
    )


def render_index(bundle, *, csrf_token=None, editable_params=None):
    """Render a self-contained HTML5 build packet page referencing verified local filenames."""
    rec = bundle["rec"]
    allowed = bundle["allowed_files"]
    cutting = bundle["cutting"]
    dims_attr, dims_str, cards_html, alerts, svg_box, brief_box = _overview_parts(bundle)
    overview_inner = (
        f'{alerts}<div class="cards">{cards_html}</div>'
        + (f'<div class="split">{svg_box}{brief_box}</div>' if (svg_box and brief_box) else svg_box + brief_box)
    )

    tabs = [("overview", "Overview", overview_inner)]
    guide_css, guide_root, guide_js = _guide_assets(bundle, portable=csrf_token is None)
    if guide_root:
        tabs.append(("build", "Build Along", guide_root))

    if "model.html" in allowed:
        tabs.append(
            (
                "model3d",
                "3D Model",
                '<div class="frame-wrap"><div class="frame-bar"><span>Interactive 3D assembly &amp; exploded view</span>'
                '<div class="actions"><a class="btn-link" href="model.html" target="_blank" rel="noopener">Open standalone</a>'
                + ('<a class="btn-link" href="model.step">Download STEP</a>' if "model.step" in allowed else "")
                + '</div></div><iframe class="viewer-frame" src="model.html" title="Interactive 3D Model"></iframe></div>',
            )
        )

    if "assembly.html" in allowed:
        pdf_btn = '<a class="btn-link" href="assembly.pdf" target="_blank" rel="noopener">Saved PDF</a>' if "assembly.pdf" in allowed else ""
        tabs.append(
            (
                "assembly",
                "Assembly Guide",
                '<div class="frame-wrap"><div class="frame-bar"><span>Step-by-step vector SVG assembly plates</span>'
                f'<div class="actions"><button type="button" class="btn-link" data-print-frame="assembly">Print / Save PDF</button><a class="btn-link" href="assembly.html" target="_blank" rel="noopener">Open standalone</a>{pdf_btn}</div></div>'
                '<iframe class="viewer-frame" src="assembly.html" title="Assembly Guide"></iframe></div>',
            )
        )

    if cutting and "cutting.html" in allowed:
        cr = cutting["report"]
        cut_cards = []
        if "boards" in cr and cr["boards"]["utilization_percent"] is not None:
            b = cr["boards"]
            cut_cards.append(
                (
                    "Lumber",
                    f"{b['stock_count']} boards",
                    f'<span data-m-val="{b["gross"]:.6f}">{b["gross"]:.3f} {escape(b["unit"])}</span> gross · {b["utilization_percent"]:.1f}% used · {escape(cr["currency"])} {b["estimated_cost"]:.2f}',
                )
            )
        if "sheets" in cr and cr["sheets"]["utilization_percent"] is not None:
            s = cr["sheets"]
            cut_cards.append(
                (
                    "Sheet Goods",
                    f"{s['stock_count']} sheets",
                    f'<span data-m2-val="{s["gross"]:.6f}">{s["gross"]:.3f} {escape(s["unit"])}</span> gross · {s["utilization_percent"]:.1f}% used · {escape(cr["currency"])} {s["estimated_cost"]:.2f}',
                )
            )
        cut_summary = "".join(
            f'<div class="card"><small>{escape(k)}</small><strong>{escape(v)}</strong><span>{sub_html}</span></div>'
            for k, v, sub_html in cut_cards
        )
        labels_btn = '<a class="btn-link" href="labels.html" target="_blank" rel="noopener">Part Labels</a>' if "labels.html" in allowed else ""
        shop_tbl = (
            _csv_table("Shopping List", _read_verified(bundle, "shopping.csv"), checklist_key="shopping")
            if "shopping.csv" in allowed
            else ""
        )
        cut_inner = (
            (f'<div class="cards">{cut_summary}</div>' if cut_summary else "")
            + '<div class="frame-wrap" style="margin-bottom:16px"><div class="frame-bar"><span>Cut layout maps</span>'
            f'<div class="actions"><button type="button" class="btn-link" data-print-frame="cutting">Print / Save PDF</button><a class="btn-link" href="cutting.html" target="_blank" rel="noopener">Open standalone</a>{labels_btn}</div></div>'
            '<iframe class="viewer-frame" src="cutting.html" title="Cut Plan"></iframe></div>'
            + shop_tbl
        )
        tabs.append(("cutting", "Cut Plan & Shopping", cut_inner))

    csv_tables = []
    for key, label, chk_key in (
        ("panels.csv", "Panels Schedule", "panels"),
        ("cut-list.csv", "Lumber Cut List", "cut-list"),
        ("hardware.csv", "Hardware Schedule", "hardware"),
        ("operations.csv", "Machining Operations", None),
        ("shopping.csv", "Shopping List", "shopping"),
        ("shop.csv", "Cut Slots", None),
    ):
        if key in allowed:
            csv_tables.append(_csv_table(label, _read_verified(bundle, key), checklist_key=chk_key))
    export_links = "".join(
        f'<a class="btn-link" href="{escape(name)}" target="_blank" rel="noopener">{escape(name)}</a>'
        for name in sorted(allowed)
    )
    schedules_inner = (
        '<div class="box"><div class="box-head"><h2>Verified Revision Exports</h2></div>'
        f'<div class="box-body exports-grid">{export_links}</div></div>'
        '<div class="search-bar"><input id="schedule-filter" type="search" placeholder="Filter schedules by part ID, material, or operation…"></div>'
        + "".join(csv_tables)
    )
    tabs.append(("schedules", "Schedules & Exports", schedules_inner))

    tab_btns = "".join(
        f'<button type="button" role="tab" data-tab="{tid}" aria-selected="{"true" if i == 0 else "false"}">{escape(label)}</button>'
        for i, (tid, label, _) in enumerate(tabs)
    )
    tab_panels = "".join(
        f'<section class="tab-panel" id="tab-{tid}" role="tabpanel" {"" if i == 0 else "hidden"}>{body}</section>'
        for i, (tid, _, body) in enumerate(tabs)
    )
    drawer_html = _render_measurements_drawer(csrf_token, editable_params)
    meas_btn = (
        '<button type="button" id="measurements-btn" class="unit-btn" aria-expanded="false" aria-controls="measurements-drawer">Measurements</button>'
        if drawer_html
        else ""
    )
    print_link = '<a class="unit-btn" href="shop-packet.html" target="_blank" rel="noopener">Print Shop Packet</a>'
    shop_key = _shop_key(bundle)
    default_units = (
        "in"
        if (rec.data.get("units") == "in" or rec.data.get("_imperial_clearances"))
        else "mm"
    )
    imp_default = default_units == "in"
    unit_btn_html = (
        f'<button type="button" id="unit-toggle" class="unit-btn" aria-pressed="{"true" if imp_default else "false"}">'
        f'{"Units: Imperial (in)" if imp_default else "Units: Metric (mm)"}</button>'
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{escape(bundle['project'])} · CAD Workshop Packet</title>"
        f"<style>{_PACKET_CSS}{guide_css}</style></head><body>"
        f"<div id='app' data-shop-key='{escape(shop_key)}' data-project='{escape(bundle['project'])}' data-default-units='{default_units}'><header>"
        f"<div class='brand'><div class='brand-top'><span class='pill'>CAD Packet</span><span>{escape(bundle['project'])}</span></div>"
        f"<div class='meta'>{escape(rec.directory.name)} · <span data-mm-size='{dims_attr}'>{escape(dims_str)}</span></div></div>"
        f"<div class='header-right'><nav class='tabs' role='tablist' aria-label='Build packet sections'>{tab_btns}</nav>"
        f"{meas_btn}{print_link}"
        f"{unit_btn_html}</div>"
        f"</header>{drawer_html}<main>{tab_panels}</main></div>"
        f"<script>{_PACKET_JS}</script>{guide_js}</body></html>"
    )


_SHOP_PACKET_EXTRA_CSS = """
.ids-cell{max-width:240px;overflow-wrap:anywhere;word-break:break-word;font-size:11.5px}
.ids-cell details summary{cursor:pointer;color:var(--teal);font-weight:600}
.cut-sections section{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:16px}
.cut-sections section h2{margin:0 0 6px;font-size:15px;color:var(--teal)}
.cut-sections svg{display:block;width:100%;height:auto;margin:12px 0}
.plate{background:var(--panel);border:1px solid var(--line);border-radius:10px;margin-bottom:18px;overflow:hidden}
.plate-head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-end;gap:10px;padding:14px 18px;border-bottom:1px solid var(--line);background:#fbfdfc}
.plate-head h2{margin:0;font-size:18px}
.plate-sub{color:var(--muted);font-size:13px;margin-top:2px}
.plate-meta{text-align:right;font-size:12px;color:var(--muted)}
.plate-meta strong{display:block;color:var(--teal);font-size:15px}
.plate-grid{display:grid;grid-template-columns:minmax(0,1.45fr) minmax(300px,1fr);gap:16px;padding:16px}
@media screen and (max-width:960px){.plate-grid{grid-template-columns:1fr}}
.diagram-col{display:flex;flex-direction:column;gap:12px;min-width:0}
.diagram-box{background:var(--pale);border:1px solid var(--line);border-radius:8px;padding:8px;display:flex;flex-direction:column;gap:6px}
.diagram-box svg{width:100%;height:auto;display:block}
.diagram-note{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:11.5px;color:var(--muted);padding:0 4px}
.side{display:flex;flex-direction:column;gap:12px;min-width:0}
.side h3,.diagram-col h3{margin:0 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:.08em;color:var(--teal)}
.badge{display:inline-flex;align-items:center;justify-content:center;min-width:22px;height:22px;padding:0 5px;border-radius:999px;background:var(--ink);color:#fff;font-weight:700;font-size:11px}
.mono{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.steps-list{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:8px}
.steps-list li{display:flex;gap:10px;align-items:flex-start;padding:8px 10px;background:var(--pale);border-radius:6px;border:1px solid #e2ecea}
.step-label{display:flex;gap:10px;align-items:flex-start;cursor:pointer;width:100%}
.step-chk,.part-chk{accent-color:var(--teal);width:15px;height:15px;margin-top:2px;cursor:pointer;flex:none}
.steps-list li.done .step-text{text-decoration:line-through;opacity:.65}
tr.part-row.done td:not(.chk-cell){opacity:.65}
.progress-pill{display:inline-block;margin-left:6px;padding:1px 8px;border-radius:999px;background:#e2f1ed;color:var(--teal);font-size:11px;font-weight:700;text-transform:none;letter-spacing:0;vertical-align:middle}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{background:var(--pale);border:1px solid var(--line);border-radius:6px;padding:4px 8px;font-size:12px}
.locator{background:var(--pale);border:1px solid var(--line);border-radius:8px;padding:8px}
.locator svg{width:100%;height:auto;display:block}
.banner{margin:0 16px 16px;padding:10px 14px;border-radius:7px;background:#e2f1ed;border:1px solid #b5dcd2;display:flex;gap:10px;align-items:center;font-size:13px}
.banner.warn{background:var(--warn);border-color:#efd2a2}
.banner strong{font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--teal);white-space:nowrap}
.banner.warn strong{color:var(--amber)}
.callout-joinery{background:#f8fbfa;border:1px solid var(--line);border-left:4px solid var(--amber);border-radius:7px;padding:10px 12px}
.callout-joinery h3{color:var(--amber);margin:0 0 6px}
.callout-joinery ul{margin:0;padding-left:18px;font-size:12.5px;display:flex;flex-direction:column;gap:4px}
.section-heading{margin:18px 0 10px;font-size:16px;color:var(--ink);border-bottom:2px solid var(--teal);padding-bottom:4px}
@page{margin:0.45in}
@media print{
  html,body{background:#fff;-webkit-print-color-adjust:exact;print-color-adjust:exact;font-size:11.5px;line-height:1.38}
  main{padding:0;max-width:none}
  header,.step-chk,.part-chk,.progress-pill,.interactive-hint,.asm-heading{display:none !important}
  .cards{grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:8px;margin-bottom:10px}
  .card{padding:8px 10px;break-inside:avoid}
  .card strong{font-size:14.5px}
  .card span{font-size:10.5px}
  .alert{padding:8px 10px;margin-bottom:10px;font-size:11.5px;break-inside:avoid}
  .split{display:block}
  .box{margin-bottom:10px;box-shadow:none;break-inside:avoid;page-break-inside:avoid}
  .box.brief-box{break-before:page;page-break-before:always;break-inside:auto;page-break-inside:auto}
  .box.brief-box .md{font-size:10px;line-height:1.29}
  .box.brief-box .md h1{font-size:14px;margin:2px 0 4px}
  .box.brief-box .md h2{font-size:12px;margin:7px 0 3px;break-after:avoid;page-break-after:avoid}
  .box.brief-box .md h3{font-size:11px;margin:5px 0 2px;break-after:avoid;page-break-after:avoid}
  .box.brief-box .md p,.box.brief-box .md ul,.box.brief-box .md ol{margin:3px 0}
  .box.brief-box .md li{margin:1px 0}
  .box.brief-box .md code{font-size:9.5px}
  .box-head{padding:7px 11px}
  .box-body{padding:10px 11px}
  .section-heading{margin:8px 0 8px;break-after:avoid;page-break-after:avoid}
  .cut-sections section{padding:10px 12px;margin-bottom:10px;break-inside:avoid;page-break-inside:avoid;box-shadow:none}
  .cut-sections svg{margin:6px 0;max-height:3.6in}
  .cut-sections table th,.cut-sections table td{padding:4px 6px;font-size:10.5px}
  .plate{break-before:page;page-break-before:always;break-inside:avoid;page-break-inside:avoid;box-shadow:none;margin:0 0 10px}
  .plate-head{padding:8px 12px}
  .plate-head h2{font-size:15px}
  .plate-sub,.plate-meta{font-size:10.5px}
  .plate-meta strong{font-size:12.5px}
  .plate-grid{grid-template-columns:minmax(0,1.08fr) minmax(0,1fr);gap:10px;padding:10px 12px}
  .diagram-col{gap:8px}
  .diagram-box{padding:6px}
  .diagram-box svg{max-height:4.1in;width:100%;height:auto}
  .diagram-note{font-size:9.5px}
  .side{gap:7px}
  .side h3,.diagram-col h3{font-size:10px;margin:0 0 3px;break-after:avoid}
  .plate table{font-size:10px}
  .plate th{font-size:9.5px;padding:3px 4px}
  .plate td{padding:3px 4px}
  .plate .mono{font-size:9.8px}
  .badge{background:#fff !important;color:var(--ink) !important;border:1.5px solid var(--ink);min-width:19px;height:19px;font-size:9.5px}
  .steps-list{gap:5px}
  .steps-list li{padding:5px 7px;font-size:10.5px}
  .chips{gap:4px}
  .chip{padding:2px 6px;font-size:10px}
  .callout-joinery{padding:6px 9px;break-inside:avoid}
  .callout-joinery ul{font-size:10px;gap:2px;padding-left:15px}
  .locator{padding:6px;break-inside:avoid}
  .locator svg{max-height:1.45in;width:auto;margin:0 auto}
  .banner{margin:0 12px 10px;padding:7px 10px;font-size:10.5px;break-inside:avoid}
  .print-break{break-before:page;page-break-before:always}
  .asm-break{display:none}
}
"""

_SHOP_PACKET_JS = r"""
(() => {
""" + _PACKET_SHARED_JS + r"""
  const printBtn = document.getElementById('print-packet-btn');
  if (printBtn) printBtn.addEventListener('click', () => window.print());
  initUnits(imp => {
    const cutWrap = document.getElementById('shop-cutting');
    if (cutWrap && !cutWrap.querySelector('[data-mm-val], [data-mm-size]')) syncCuttingDoc(cutWrap, imp);
  });
  initShopChecks(false);

  const asmKey = appEl && appEl.dataset.asmProject ? 'cad_asm_checks_' + appEl.dataset.asmProject : null;
  let savedAsm = {};
  if (asmKey) { try { savedAsm = JSON.parse(localStorage.getItem(asmKey) || '{}') || {}; } catch (_) {} }
  function updateAsmProgress() {
    const stepChks = [...document.querySelectorAll('.step-chk')];
    const stepProg = document.getElementById('steps-progress');
    if (stepProg && stepChks.length) stepProg.textContent = `${stepChks.filter(c => c.checked).length} / ${stepChks.length} done`;
    document.querySelectorAll('.plate-progress').forEach(b => {
      const plate = b.closest('.plate');
      if (!plate) return;
      const chks = [...plate.querySelectorAll('.part-chk')];
      b.textContent = `${chks.filter(c => c.checked).length} / ${chks.length} placed`;
    });
  }
  document.querySelectorAll('.step-chk, .part-chk').forEach(chk => {
    const id = chk.dataset.chkId;
    if (id && savedAsm[id]) chk.checked = true;
    const row = chk.closest('li, tr');
    if (row) row.classList.toggle('done', chk.checked);
    chk.addEventListener('change', () => {
      if (id) {
        if (chk.checked) savedAsm[id] = true; else delete savedAsm[id];
        if (asmKey) { try { localStorage.setItem(asmKey, JSON.stringify(savedAsm)); } catch (_) {} }
      }
      if (row) row.classList.toggle('done', chk.checked);
      updateAsmProgress();
    });
  });
  updateAsmProgress();
})();
"""


def render_shop_packet(bundle):
    """Compile a single unified, printable shop packet combining overview, brief, shopping, cut maps, and assembly plates."""
    rec = bundle["rec"]
    allowed = bundle["allowed_files"]
    cutting = bundle["cutting"]
    guide_css, guide_root, guide_js = _guide_assets(bundle, paper=True)
    dims_attr, dims_str, cards_html, alerts, svg_box, brief_box = _overview_parts(bundle)
    overview_html = (
        f'{alerts}<div class="cards">{cards_html}</div>'
        + (f'<div class="split">{svg_box}{brief_box}</div>' if (svg_box and brief_box) else svg_box + brief_box)
    )

    cutting_html = ""
    has_cut_buy = False
    if cutting and "cutting.html" in allowed:
        raw_cut = _read_verified(bundle, "cutting.html").decode("utf-8-sig")
        sections = re.findall(r"<section\b[^>]*>.*?</section>", raw_cut, flags=re.DOTALL)
        if sections:
            has_cut_buy = "What to buy" in sections[0]
            cutting_html = (
                '<div class="print-break"></div>'
                '<h2 class="section-heading">Cut Plan Maps &amp; Material Balance</h2>'
                + ('<p><strong>Single-build reference.</strong> The following stock, prices and fittings apply to one build. Use the purchasing list above for batch totals.</p>' if guide_root else '')
                + f'<div class="cut-sections" id="shop-cutting">{"".join(sections)}</div>'
            )

    shopping_html = ""
    if "shopping.csv" in allowed and not has_cut_buy:
        shopping_html = _csv_table(
            "Shopping List", _read_verified(bundle, "shopping.csv"), checklist_key="shopping"
        )

    assembly_html = ""
    if "assembly.html" in allowed:
        raw_asm = _read_verified(bundle, "assembly.html").decode("utf-8-sig")
        plates = re.findall(r'<section class="plate"[^>]*>.*?</section>', raw_asm, flags=re.DOTALL)
        if plates:
            assembly_html = (
                '<div class="print-break asm-break"></div>'
                '<h2 class="section-heading asm-heading">Assembly Guide Plates</h2>'
                f'<div class="asm-plates">{"".join(plates)}</div>'
            )

    shop_key = _shop_key(bundle)
    default_units = (
        "in"
        if (rec.data.get("units") == "in" or rec.data.get("_imperial_clearances"))
        else "mm"
    )
    imp_default = default_units == "in"
    unit_btn_html = (
        f'<button type="button" id="unit-toggle" class="unit-btn" aria-pressed="{"true" if imp_default else "false"}">'
        f'{"Units: Imperial (in)" if imp_default else "Units: Metric (mm)"}</button>'
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{escape(bundle['project'])} · Full Shop Packet</title>"
        f"<style>{_PACKET_CSS}{_SHOP_PACKET_EXTRA_CSS}{guide_css}</style></head><body>"
        f"<div id='app' data-shop-key='{escape(shop_key)}' data-project='{escape(bundle['project'])}' data-default-units='{default_units}' data-asm-project='{escape(bundle['project'])}'><header>"
        f"<div class='brand'><div class='brand-top'><span class='pill'>Shop Packet</span><span>{escape(bundle['project'])}</span></div>"
        f"<div class='meta'>{escape(rec.directory.name)} · <span data-mm-size='{dims_attr}'>{escape(dims_str)}</span></div></div>"
        '<div class="header-right no-print">'
        '<a class="unit-btn" href="index.html">Interactive Packet</a>'
        f"{unit_btn_html}"
        '<button type="button" id="print-packet-btn" class="unit-btn">Print / Save PDF</button>'
        "</div></header>"
        f"<main>{overview_html}{guide_root}{shopping_html}{cutting_html}{assembly_html}</main></div>"
        f"<script>{_SHOP_PACKET_JS}</script>{guide_js}</body></html>"
    )


def _safe_inline_svg(raw_bytes):
    """Decode SVG bytes and strip XML prologs, scripts, and inline event handlers."""
    svg = re.sub(
        r"^\s*(?:<\?[^?]*\?>\s*|<!DOCTYPE[^>]*>\s*)+",
        "",
        raw_bytes.decode("utf-8-sig"),
        flags=re.IGNORECASE,
    )
    svg = re.sub(
        r"<script\b[^>]*>.*?</script>",
        "",
        svg,
        flags=re.IGNORECASE | re.DOTALL,
    )
    svg = re.sub(
        r"<foreignObject\b[^>]*>.*?</foreignObject>",
        "",
        svg,
        flags=re.IGNORECASE | re.DOTALL,
    )
    svg = re.sub(
        r"\s+on[a-z]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)",
        "",
        svg,
        flags=re.IGNORECASE,
    )
    svg = re.sub(
        r"""\s+(?:xlink:)?href\s*=\s*(?:"\s*javascript:[^"]*"|'\s*javascript:[^']*')""",
        "",
        svg,
        flags=re.IGNORECASE,
    )
    return svg


def _read_csv_rows(bundle, filename):
    if filename not in bundle["allowed_files"]:
        return []
    text = _read_verified(bundle, filename).decode("utf-8-sig")
    return [
        {str(k): ("" if v is None else str(v)) for k, v in row.items() if k is not None}
        for row in csv.DictReader(io.StringIO(text), restval="")
    ]


def _extract_keepouts(rec):
    raw_keepouts = rec.data.get("keepouts")
    if not isinstance(raw_keepouts, list) or not raw_keepouts:
        return []
    if rec.kind == "wood":
        try:
            from . import wood

            job = wood.parse(rec.data)
            return [
                {
                    "id": k.id,
                    "label": k.label,
                    "mode": k.mode,
                    "origin_mm": [float(v) for v in k.origin],
                    "size_mm": [float(v) for v in k.size],
                    "arsenal_ref": k.arsenal_ref,
                }
                for k in job.keepouts
            ]
        except (ValueError, KeyError, TypeError, OSError):
            pass
    out = []
    for entry in raw_keepouts:
        if not isinstance(entry, dict):
            continue
        out.append(
            {
                "id": str(entry.get("id", "")),
                "label": str(entry.get("label", "")),
                "mode": str(entry.get("mode", "both")),
                "origin_mm": [float(v) for v in entry.get("origin_mm") or ()],
                "size_mm": [float(v) for v in entry.get("size_mm") or ()],
                "arsenal_ref": entry.get("arsenal_ref"),
            }
        )
    return out


def _extract_checklist(bundle):
    rec = bundle["rec"]
    allowed = bundle["allowed_files"]
    info = bundle["info"]
    items = []
    if "assembly.html" in allowed:
        raw_asm = _read_verified(bundle, "assembly.html").decode("utf-8-sig")
        matches = re.findall(
            r'data-chk-id="(step-\d+)"[^>]*>\s*<span class="badge">([^<]*)</span>\s*<span class="step-text">(.*?)</span>',
            raw_asm,
            flags=re.DOTALL,
        )
        for chk_id, badge, step_html in matches:
            badge_txt = unescape(badge).strip()
            detail = unescape(re.sub(r"<[^>]+>", "", step_html)).strip()
            items.append(
                {
                    "id": chk_id,
                    "label": f"Step {badge_txt}" if badge_txt else chk_id,
                    "detail": detail,
                }
            )
    if not items and rec.kind == "wood":
        try:
            from . import wood

            job = wood.parse(rec.data)
            for idx, step in enumerate(job.steps, 1):
                items.append(
                    {
                        "id": f"step-{idx}",
                        "label": f"Step {idx:02d}",
                        "detail": step,
                    }
                )
        except (ValueError, KeyError, TypeError, OSError):
            pass
    if not items and rec.kind == "cabinet":
        data = rec.data if isinstance(rec.data, dict) else {}
        material = str(data.get("material") or "sheet stock")
        thickness = data.get("thickness_mm")
        stock_desc = (
            f"{material} ({thickness:g} mm)"
            if isinstance(thickness, (int, float)) and not isinstance(thickness, bool)
            else material
        )
        back_mm_raw = data.get("back_mm", 0)
        back_mm = (
            float(back_mm_raw)
            if isinstance(back_mm_raw, (int, float)) and not isinstance(back_mm_raw, bool)
            else 0.0
        )
        back_material = str(data.get("back_material") or "back panel")
        shelves_raw = data.get("shelves", 0)
        shelves = (
            shelves_raw
            if isinstance(shelves_raw, int)
            and not isinstance(shelves_raw, bool)
            and shelves_raw >= 0
            else 0
        )
        drilling = data.get("drilling") if isinstance(data.get("drilling"), dict) else {}
        pin_dia = drilling.get("pin_diameter_mm")
        pin_depth = drilling.get("pin_depth_mm")
        edge_off = drilling.get("edge_offset_mm")
        drill_parts = []
        if isinstance(pin_dia, (int, float)) and not isinstance(pin_dia, bool):
            pin_txt = f"{pin_dia:g} mm"
            if isinstance(pin_depth, (int, float)) and not isinstance(pin_depth, bool):
                pin_txt += f" × {pin_depth:g} mm deep"
            drill_parts.append(pin_txt)
        if isinstance(edge_off, (int, float)) and not isinstance(edge_off, bool):
            drill_parts.append(f"{edge_off:g} mm setback")
        drill_detail = (
            f"Drill shelf-pin ({', '.join(drill_parts)}) and assembly holes per drilling.csv."
            if drill_parts
            else "Drill shelf-pin and assembly holes per drilling.csv."
        )
        steps = [
            f"Confirm sheet stock ({stock_desc}) and grain direction.",
            "Cut carcass side, top, bottom, and shelf panels per panels.csv.",
        ]
        if back_mm > 0:
            steps.append(f"Cut rear back panel ({back_material}, {back_mm:g} mm).")
        steps.extend(
            [
                "Edge-band exposed front panel edges.",
                drill_detail,
                "Dry-fit carcass and verify diagonals are square.",
                "Fasten/glue carcass and square with rear back panel."
                if back_mm > 0
                else "Fasten/glue carcass and verify corners are square.",
                f"Install shelf pins and seat all {shelves} adjustable shelves."
                if shelves != 1
                else "Install shelf pins and seat the adjustable shelf.",
            ]
        )
        for idx, detail in enumerate(steps, 1):
            items.append(
                {
                    "id": f"step-{idx}",
                    "label": f"Step {idx:02d}",
                    "detail": detail,
                }
            )
    if not items and "print.md" in allowed:
        raw_print = _read_verified(bundle, "print.md").decode("utf-8-sig")
        for line in raw_print.splitlines():
            m = re.match(r"^\s*(\d+)\.\s+(.+)$", line)
            if m:
                num = int(m.group(1))
                items.append(
                    {
                        "id": f"print-{num}",
                        "label": f"Step {num:02d}",
                        "detail": m.group(2).strip(),
                    }
                )
    if not items and bundle.get("brief_md"):
        idx = 0
        for line in bundle["brief_md"].splitlines():
            m = re.match(r"^\s*(?:-\s*\[[ xX]\]|\d+\.)\s+(.+)$", line)
            if m:
                idx += 1
                items.append(
                    {
                        "id": f"brief-{idx}",
                        "label": f"Check {idx:02d}",
                        "detail": m.group(1).strip(),
                    }
                )
    if not items and info.get("findings"):
        for idx, finding in enumerate(info["findings"], 1):
            items.append(
                {
                    "id": f"finding-{idx}",
                    "label": str(finding.get("location") or f"Finding {idx:02d}"),
                    "detail": str(finding.get("action") or finding.get("code") or ""),
                }
            )
    return items


def packet_payload(project, bundle=None):
    """Return a JSON-serializable Shop Packet summary without host filesystem paths."""
    if bundle is None:
        bundle = collect(project)
    elif bundle["rec"].kind == "wood":
        _recheck(bundle)
    rec = bundle["rec"]
    allowed = bundle["allowed_files"]
    folder = records.regular(project, True) if project is not None else rec.folder
    design_path = folder / "design.toml"
    updated = rec.directory.stat().st_mtime
    if design_path.exists():
        updated = max(updated, design_path.stat().st_mtime)

    title_raw = rec.data.get("title")
    title = title_raw.strip() if isinstance(title_raw, str) and title_raw.strip() else bundle["project"]

    review_svg = (
        _safe_inline_svg(_read_verified(bundle, "review.svg"))
        if "review.svg" in allowed
        else ""
    )

    try:
        raw_params = packet_params.read_editable_params(folder)
    except (OSError, ValueError):
        raw_params = {"editable": False}
    if not isinstance(raw_params, dict):
        raw_params = {"editable": False}
    params = {
        "editable": bool(raw_params.get("editable")),
        "units": raw_params.get("units", rec.data.get("units", "mm")),
        "stock_preset": raw_params.get("stock_preset", ""),
        "stock_presets": list(raw_params.get("stock_presets") or []),
        "warnings": list(raw_params.get("warnings") or []),
        "base_params": list(raw_params.get("base_params") or []),
        "derived_params": list(raw_params.get("derived_params") or []),
    }
    if "reason" in raw_params:
        params["reason"] = str(raw_params["reason"])

    tables = {
        "panels": _read_csv_rows(bundle, "panels.csv"),
        "cut_list": _read_csv_rows(bundle, "cut-list.csv"),
        "hardware": _read_csv_rows(bundle, "hardware.csv") + _read_csv_rows(bundle, "bores.csv"),
        "shopping": _read_csv_rows(bundle, "shopping.csv"),
        "keepouts": _extract_keepouts(rec),
        "checklist": _extract_checklist(bundle),
    }

    views = {
        name: (name == "shop-packet.html" or name in allowed)
        for name in PACKET_HTML_VIEWS
    }

    return {
        "project": {
            "name": bundle["project"],
            "kind": rec.kind,
            "title": title,
            "revision": rec.directory.name,
            "units": str(rec.data.get("units", "mm")),
            "updated": updated,
        },
        "review_svg": review_svg,
        "guide": _build_guide(bundle),
        "tables": tables,
        "params": params,
        "views": views,
    }


def packet_html(project, filename, bundle=None):
    """Return HTML text for an allowlisted packet view."""
    if (
        not isinstance(filename, str)
        or not filename
        or ".." in filename
        or "/" in filename
        or "\\" in filename
        or filename not in PACKET_HTML_VIEWS
    ):
        raise ValueError(f"Unsupported packet view: {filename!r}")
    if bundle is None:
        bundle = collect(project)
    elif bundle["rec"].kind == "wood":
        _recheck(bundle)
    if filename == "shop-packet.html":
        return render_shop_packet(bundle)
    allowed = bundle["allowed_files"]
    if filename not in allowed:
        raise ValueError(f"Packet view {filename!r} is not available for this project.")
    return _read_verified(bundle, filename).decode("utf-8-sig")


def _packet_id(bundle):
    cut = bundle["cutting"]
    return _fingerprint((
        bundle["rec"].identity(), bundle["intent_digest"], bundle["brief_md"],
        cut["directory"].name if cut else None, cut["report"] if cut else None,
    ))


def _recheck(bundle, revision=None):
    current = collect(bundle["rec"].folder, revision)
    require(_packet_id(bundle) == _packet_id(current),
            "Packet changed. Check the current revision and retry.")


def _read_verified(bundle, name):
    path = bundle["allowed_files"][name]
    rec = bundle["rec"]
    if rec.kind != "wood":
        return path.read_bytes()
    data = records.regular(path).read_bytes()
    if name == "checks.json":
        expected = rec.digest
    elif name in rec.report["sha256"]:
        expected = rec.report["sha256"][name]
    else:
        expected = bundle["cutting"]["report"]["sha256"][name]
    require(records.sha(data) == expected, "Packet file changed. Recheck the project.")
    return data


def write_packet(folder, revision=None):
    """Write a self-contained viewable HTML packet under projects/<name>/out/view-...Z/."""
    bundle = collect(folder, revision)
    out = bundle["rec"].folder / "out"
    out.mkdir(exist_ok=True)
    dest = out / datetime.now(UTC).strftime("view-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / "packet"
        stage.mkdir()
        (stage / "index.html").write_text(render_index(bundle), encoding="utf8")
        (stage / "shop-packet.html").write_text(
            render_shop_packet(bundle), encoding="utf8"
        )
        for name in bundle["allowed_files"]:
            (stage / name).write_bytes(_read_verified(bundle, name))
        # No partial publication if the inputs, requirements or selected job moved.
        if bundle["rec"].kind == "wood":
            _recheck(bundle, revision)
        stage.rename(dest)
    return dest, {
        "directory": str(dest),
        "index": str(dest / "index.html"),
        "project": bundle["project"],
        "revision": bundle["rec"].directory.name,
        "files": sorted(["index.html", "shop-packet.html", *bundle["allowed_files"]]),
    }


_BLOCKED = "Packet blocked. Check design intent, validate the build and rerun cad cut."
_LIVE_CHECK = r"""
<script>
(() => {
  const expected = __EXPECTED__;
  const app = document.getElementById("app");
  if (app) app.dataset.packet = expected;
  let blocked = false;
  function block() {
    blocked = true;
    const msg = document.createElement("p");
    msg.setAttribute("role", "alert");
    msg.textContent = "Packet blocked. Check design intent, validate the build and rerun cad cut.";
    document.body.replaceChildren(msg);
  }
  async function check() {
    try {
      const response = await fetch("/api/revision", {cache:"no-store", signal:AbortSignal.timeout?.(10000)});
      if (!response.ok) { block(); return false; }
      const info = await response.json();
      if (blocked || info.packet !== expected) {
        block();
        location.reload();
        return false;
      }
      return true;
    } catch (_) { block(); return false; }
  }
  // Guard the print buttons even between polls.
  document.addEventListener("click", async event => {
    const action = event.target.closest(".build-along :is([data-guide-print],[data-print],[data-pdf],[data-piece-pdf],[data-txt],[data-clipboard])");
    if (action && !action.dataset.checkedAction) {
      event.stopImmediatePropagation();
      event.preventDefault();
      if (await check() && action.isConnected) {
        action.dataset.checkedAction = "yes";
        try { action.click(); } finally { delete action.dataset.checkedAction; }
      }
      return;
    }
    const button = event.target.closest("#print-packet-btn, #print-btn, [data-print-frame]");
    if (!button) return;
    event.stopImmediatePropagation();
    event.preventDefault();
    if (await check()) {
      const frame = button.closest(".frame-wrap")?.querySelector("iframe");
      (frame?.contentWindow || window).print();
    }
  }, true);
  if (window.top === window) {
    async function poll() { await check(); setTimeout(poll, 2000); }
    setTimeout(poll, 2000);
    window.addEventListener("pageshow", e => { if (e.persisted) check(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) check(); });
  }
})();
</script>
"""


def _live_page(bundle, page):
    watch = _LIVE_CHECK.replace("__EXPECTED__", json.dumps(_packet_id(bundle)))
    head, tag, tail = page.rpartition("</body>")
    return head + watch + tag + tail if tag else page + watch


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def _send(self, code, data, mime="text/plain; charset=utf-8"):
        if isinstance(data, str):
            data = data.encode("utf8")
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; connect-src 'self'; img-src 'self' data:; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; frame-src 'self'; frame-ancestors 'self'",
        )
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get_all("Host") != [self.server.host]:
            return self._send(404, "Not found")
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        try:
            bundle = self.server.current_bundle()
            return self._serve_checked(path, bundle)
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            return self._send(409, _BLOCKED)

    def _serve_checked(self, path, bundle):
        if path == "/api/revision":
            cutting = bundle["cutting"]
            cut_name = cutting["directory"].name if cutting else None
            payload = {
                "project": bundle["project"],
                "revision": bundle["rec"].directory.name,
                "cutting": cut_name,
                "packet": _packet_id(bundle),
            }
            return self._send(200, json.dumps(payload), "application/json; charset=utf-8")
        if path == "/api/params":
            if self.server.folder is None or self.server.revision is not None:
                payload = {"editable": False}
            else:
                try:
                    payload = packet_params.read_editable_params(self.server.folder)
                except (OSError, ValueError) as exc:
                    return self._send(
                        400,
                        json.dumps({"editable": False, "error": str(exc)}),
                        "application/json; charset=utf-8",
                    )
            return self._send(200, json.dumps(payload), "application/json; charset=utf-8")
        if path in ("/", "/index.html"):
            csrf_token = None
            editable_params = None
            if self.server.folder is not None and self.server.revision is None:
                csrf_token = self.server.csrf_token
                try:
                    editable_params = packet_params.read_editable_params(self.server.folder)
                except (OSError, ValueError):
                    editable_params = None
            return self._send(
                200,
                _live_page(bundle, render_index(
                    bundle, csrf_token=csrf_token, editable_params=editable_params
                )),
                "text/html; charset=utf-8",
            )
        if path == "/shop-packet.html":
            return self._send(
                200, _live_page(bundle, render_shop_packet(bundle)), "text/html; charset=utf-8"
            )
        name = path.lstrip("/")
        if "/" in name or name not in bundle["allowed_files"]:
            if name in ("cutting.html", "labels.html"):
                proj_name = escape(str(bundle.get("project") or "PROJECT"))
                msg = (
                    f'<!doctype html><html lang="en"><meta charset="utf-8">'
                    f'<title>{escape(name)} not generated</title>'
                    f'<body style="font:15px/1.5 system-ui;max-width:640px;margin:48px auto;padding:0 20px;color:#0f172a">'
                    f'<h1>Cut plan sheets not generated yet</h1>'
                    f'<p><code>{escape(name)}</code> is created after a valid cut plan exists for <strong>{proj_name}</strong>.</p>'
                    f'<p>Run <code>cad cut {proj_name}</code> in your terminal (or click <strong>Materials → Generate cut plan</strong> in Web Studio), then refresh this page.</p>'
                    f'<p><a href="/">← Back to Shop Packet</a></p>'
                    f'</body></html>'
                )
                return self._send(404, msg, "text/html; charset=utf-8")
            return self._send(404, "Not found")
        src = bundle["allowed_files"][name]
        mime = MIME_TYPES.get(src.suffix.lower(), "application/octet-stream")
        data = _read_verified(bundle, name)
        if name in ("cutting.html", "labels.html", "assembly.html"):
            data = _live_page(bundle, data.decode("utf-8-sig"))
        return self._send(200, data, mime)

    def do_POST(self):
        if self.headers.get_all("Host") != [self.server.host]:
            return self._send(403, "Forbidden")
        if self.headers.get_all("Origin") != [f"http://{self.server.host}"]:
            return self._send(403, "Forbidden")
        if self.headers.get_all("X-CAD-Token") != [self.server.csrf_token]:
            return self._send(403, "Forbidden")
        if self.server.folder is None or self.server.revision is not None:
            return self._send(403, "Forbidden")
        raw_len = self.headers.get("Content-Length")
        try:
            content_len = int(raw_len) if raw_len is not None else -1
        except ValueError:
            content_len = -1
        if content_len < 0 or content_len > 65536:
            return self._send(403, "Forbidden")

        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path != "/api/rebuild":
            return self._send(404, "Not found")

        try:
            raw_body = self.rfile.read(content_len)
            payload = json.loads(raw_body.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("JSON request body must be an object")
            updates = payload.get("updates", {})
            stock_preset = payload.get("stock_preset")
            with self.server._build_lock:
                current = self.server.current_bundle()
                if "packet" in payload:
                    require(payload["packet"] == _packet_id(current),
                            "The displayed packet changed. Refresh before editing.")
                result = packet_params.stage_edit(
                    self.server.folder, updates, stock_preset=stock_preset,
                    before_publish=lambda: _recheck(current),
                )
            return self._send(
                200,
                json.dumps({"ok": True, **result}),
                "application/json; charset=utf-8",
            )
        except (ValueError, KeyError, TypeError, OSError) as exc:
            return self._send(
                400,
                json.dumps({"ok": False, "error": str(exc)}),
                "application/json; charset=utf-8",
            )


_REV_DIR_RE = re.compile(
    r"(?:"
    + "|".join(re.escape(p) for p in records.PREFIX.values())
    + r")-\d{8}-\d{6}-\d{6}Z"
)
_CUT_DIR_RE = re.compile(r"cutting-\d{8}-\d{6}-\d{6}Z")


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, target, port=0, *, revision=None):
        self._build_lock = threading.Lock()
        if isinstance(target, dict):
            self._static_bundle = target
            self.folder = None
            self.revision = None
            self._lock = None
            self._sig = None
            self._bundle = target
        else:
            self._static_bundle = None
            self.folder = Path(target)
            self.revision = revision
            self._lock = threading.Lock()
            self._sig = self._state_signature()
            self._bundle = collect(self.folder, self.revision)
        super().__init__(("127.0.0.1", port), _Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.csrf_token = secrets.token_urlsafe(24)

    @property
    def bundle(self):
        return self.current_bundle()

    def _state_signature(self):
        out = self.folder / "out"
        rev_sig = None
        cut_sig = None
        if out.is_dir():
            revs = []
            cuts = []
            for p in out.iterdir():
                if not p.is_dir():
                    continue
                if _CUT_DIR_RE.fullmatch(p.name):
                    cuts.append(p)
                elif _REV_DIR_RE.fullmatch(p.name):
                    revs.append(p)
            if revs:
                latest = max(revs, key=lambda p: p.name)
                chk = latest / "checks.json"
                rev_sig = (
                    latest.name,
                    latest.stat().st_mtime_ns,
                    chk.stat().st_mtime_ns if chk.exists() else None,
                )
            if cuts:
                latest_c = max(cuts, key=lambda p: p.name)
                chk_c = latest_c / "checks.json"
                cut_sig = (
                    latest_c.name,
                    latest_c.stat().st_mtime_ns,
                    chk_c.stat().st_mtime_ns if chk_c.exists() else None,
                )
        brief = self.folder / "brief.md"
        brief_sig = None
        if brief.exists():
            st = brief.stat()
            brief_sig = (st.st_mtime_ns, st.st_size)
        design = self.folder / "design.toml"
        design_sig = None
        if design.exists():
            st = design.stat()
            design_sig = (st.st_mtime_ns, st.st_size)
        return (rev_sig, cut_sig, brief_sig, design_sig)

    def current_bundle(self):
        if self._static_bundle is not None:
            rec = self._static_bundle["rec"]
            if rec.kind == "wood":
                _recheck(self._static_bundle)
            return self._static_bundle
        with self._lock:
            if self._bundle["rec"].kind == "wood":
                return collect(self.folder, self.revision)
            sig = self._state_signature()
            if sig != self._sig or self._bundle is None:
                try:
                    self._bundle = collect(self.folder, self.revision)
                    self._sig = sig
                except (OSError, ValueError):
                    if self._bundle is None:
                        raise
            return self._bundle


def register(sub):
    p = sub.add_parser(
        "view", help="serve or write a unified HTML build packet for browser inspection"
    )
    p.add_argument("name", help="local project name")
    p.add_argument("--revision", help="checked revision ID (default latest)")
    p.add_argument("--port", type=int, default=0, help="loopback port, default automatic")
    p.add_argument(
        "--no-open",
        action="store_true",
        help="print the local URL without opening the default desktop browser",
    )
    p.add_argument(
        "--write",
        action="store_true",
        help="write a static HTML packet directory under out/view-... and exit",
    )
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")


def run(args):
    folder = core.project(args.name)
    if args.write:
        dest, summary = write_packet(folder, args.revision)
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(dest / "index.html")
        return 0
    require(0 <= args.port <= 65535, "Choose a port between 0 and 65535.")
    with Server(folder, args.port, revision=args.revision) as server:
        initial = server.bundle
        url = f"http://{server.host}/"
        if args.json:
            print(
                json.dumps(
                    {
                        "url": url,
                        "project": initial["project"],
                        "revision": initial["rec"].directory.name,
                    }
                ),
                flush=True,
            )
        else:
            print(
                "CAD Workshop · Viewable build packet · Ctrl+C to stop",
                url,
                sep="\n",
                flush=True,
            )
        if not args.no_open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
