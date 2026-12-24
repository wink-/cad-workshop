"""Self-contained MCP Apps 3D viewer embedding CAD Workshop's orthographic renderer."""

from functools import lru_cache

from .. import core


def _embedded_viewer_js():
    raw = (core.ROOT / "workshop/app/viewer.js").read_text(encoding="utf-8")
    if "export function view(" not in raw:
        raise ValueError("Missing export function view( entrypoint in viewer.js")
    adapted = raw.replace("export function view(", "function view(", 1)
    if "</script" in adapted.lower():
        raise ValueError("Embedded viewer script contains invalid closing script sequence")
    return adapted


_HTML_HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CAD Workshop 3D Viewer</title>
<style>
:root{--bg:#f4f7f6;--panel:#ffffff;--ink:#163036;--muted:#526a73;--line:#d1dde0;--accent:#0e6f63;--warn:#b54708;--err:#b42318}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--ink);font:13px/1.4 system-ui,-apple-system,sans-serif;overflow:hidden}
#app{display:grid;grid-template-rows:auto 1fr auto;height:100vh;width:100vw}
header{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;padding:8px 12px;background:var(--panel);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:8px;min-width:0}
.badge{font-size:10px;font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:var(--accent);background:#e5f3f0;padding:2px 6px;border-radius:4px;white-space:nowrap}
#title{font-weight:650;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:40vw}
#subtitle{font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.controls{display:flex;align-items:center;gap:4px;flex-wrap:wrap}
button{font:600 12px inherit;background:#fff;color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:4px 9px;cursor:pointer;line-height:1.3}
select{font:600 12px inherit;background:#fff;color:var(--ink);border:1px solid var(--line);border-radius:6px;padding:3px 7px;max-width:180px}
.tool{display:inline-flex;align-items:center;gap:4px;font-size:11px;font-weight:600;color:var(--muted)}
.tool input[type="range"]{accent-color:var(--accent);width:66px;margin:0}
.tool span{font-variant-numeric:tabular-nums;min-width:34px;color:var(--ink)}
button:hover{background:#eef5f3;border-color:#94b7b2}
button[aria-pressed="true"]{background:var(--accent);color:#fff;border-color:var(--accent)}
.sep{width:1px;height:18px;background:var(--line);margin:0 2px}
#stage{position:relative;min-height:180px;overflow:hidden;background:radial-gradient(ellipse 42% 10% at 50% 82%,rgba(14,48,54,.08),transparent),radial-gradient(circle at center,#fff 0%,#edf3f1 100%)}
canvas{position:absolute;inset:0;width:100%;height:100%;touch-action:none;cursor:grab;display:block}
canvas:active{cursor:grabbing}
#readout{position:absolute;left:50%;bottom:10px;transform:translateX(-50%);max-width:min(92vw,560px);background:rgba(20,63,70,.94);color:#fff;padding:6px 12px;border-radius:7px;font-size:12px;white-space:pre-wrap;text-align:center;pointer-events:none;box-shadow:0 2px 10px rgba(16,42,48,.16)}
#readout[hidden]{display:none}
#empty{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;padding:24px;text-align:center;color:var(--muted);pointer-events:none}
#empty[hidden]{display:none}
#hud{position:absolute;left:10px;top:10px;max-width:min(280px,46vw);max-height:calc(100% - 20px);overflow:auto;background:rgba(255,255,255,.92);backdrop-filter:blur(4px);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font-size:12px;box-shadow:0 2px 8px rgba(16,42,48,.08)}
#hud[hidden]{display:none}
#hud h3{margin:0 0 6px;font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
.kv{display:grid;grid-template-columns:auto 1fr;gap:3px 10px;margin:0}
.kv dt{color:var(--muted);font-weight:500}
.kv dd{margin:0;font-weight:600;text-align:right;font-variant-numeric:tabular-nums;word-break:break-word}
#drawer{position:absolute;right:10px;top:10px;width:min(320px,80vw);max-height:calc(100% - 20px);overflow:auto;background:rgba(255,255,255,.96);backdrop-filter:blur(4px);border:1px solid var(--line);border-radius:8px;padding:10px;font-size:12px;box-shadow:0 4px 16px rgba(16,42,48,.12)}
#drawer[hidden]{display:none}
#drawer h3{margin:0 0 8px;font-size:12px;display:flex;justify-content:space-between;align-items:center}
.finding{border:1px solid var(--line);border-left:3px solid var(--warn);border-radius:6px;padding:6px 8px;margin-bottom:6px;background:#fff}
.finding.error{border-left-color:var(--err)}
.finding.info{border-left-color:var(--accent)}
.finding-head{display:flex;gap:6px;align-items:center;font-weight:650;margin-bottom:2px}
.sev{font-size:10px;text-transform:uppercase;padding:1px 5px;border-radius:4px;background:#fef3c7;color:var(--warn)}
.finding.error .sev{background:#fee2e2;color:var(--err)}
.finding.info .sev{background:#e5f3f0;color:var(--accent)}
.finding-body{color:var(--muted);font-size:11px}
footer{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:5px 12px;background:var(--panel);border-top:1px solid var(--line);font-size:11px;color:var(--muted)}
#status{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#open-btn{pointer-events:auto}
</style>
</head>
<body>
<div id="app">
  <header>
    <div class="brand">
      <span class="badge">CAD 3D</span>
      <select id="proj-select" aria-label="Select CAD project" hidden></select>
      <span id="title">CAD Workshop Viewer</span>
      <span id="subtitle"></span>
    </div>
    <div class="controls" role="toolbar" aria-label="3D viewer controls">
      <button type="button" data-cam="iso" aria-pressed="true">Iso</button>
      <button type="button" data-cam="top" aria-pressed="false">Top</button>
      <button type="button" data-cam="front" aria-pressed="false">Front</button>
      <button type="button" data-cam="right" aria-pressed="false">Right</button>
      <span class="sep" aria-hidden="true"></span>
      <button type="button" id="btn-edges" aria-pressed="true">Edges</button>
      <button type="button" id="btn-in" title="Zoom in">+</button>
      <button type="button" id="btn-out" title="Zoom out">-</button>
      <span class="sep" aria-hidden="true"></span>
      <label class="tool">Cut <select id="cut-axis" aria-label="Cutaway axis"><option value="-1">Off</option><option value="0">X</option><option value="1">Y</option><option value="2">Z</option></select><input type="range" id="cut-pos" min="0" max="100" value="50" disabled aria-label="Cutaway position"><span id="cut-val">&mdash;</span></label>
      <label class="tool">Explode <input type="range" id="explode-pct" min="0" max="100" value="0" aria-label="Explode spread"><span id="explode-val">0%</span></label>
      <button type="button" id="btn-measure" aria-pressed="false">Measure</button>
      <button type="button" id="btn-keepouts" aria-pressed="true" hidden>Keep-outs</button>
      <button type="button" id="btn-hardware" aria-pressed="true" hidden>Hardware</button>
      <button type="button" id="btn-units" title="Toggle units">mm</button>
      <button type="button" id="btn-reset" title="Reset view">Reset</button>
      <span class="sep" aria-hidden="true"></span>
      <button type="button" id="btn-hud" aria-pressed="true">Metrics</button>
      <button type="button" id="btn-findings" aria-pressed="false">Findings (0)</button>
    </div>
  </header>
  <main id="stage">
    <canvas id="canvas" tabindex="0" aria-label="Interactive 3D CAD canvas"></canvas>
    <div id="readout" role="status" aria-live="polite" hidden></div>
    <div id="empty">
      <div id="empty-msg">Waiting for CAD model data...</div>
      <input type="file" id="file-pick" accept=".glb,.stl,.3mf,.json" hidden>
      <button type="button" id="open-btn" hidden>Open local file</button>
    </div>
    <aside id="hud" hidden>
      <h3>Dimensions &amp; Metrics</h3>
      <dl class="kv" id="hud-list"></dl>
    </aside>
    <aside id="drawer" hidden>
      <h3><span>Findings &amp; Warnings</span><button type="button" id="btn-close-drawer">Close</button></h3>
      <div id="findings-list"></div>
    </aside>
  </main>
  <footer>
    <span id="status">Drag: orbit | Shift/Right-drag: pan | Wheel: zoom</span>
    <span id="counts"></span>
  </footer>
</div>
<script>
"use strict";
"""

_HTML_TAIL = r"""
(function () {
  const PROTOCOL_VERSION = "2026-01-26";
  const canvas = document.getElementById("canvas");
  const titleEl = document.getElementById("title");
  const projSelect = document.getElementById("proj-select");
  const subEl = document.getElementById("subtitle");
  const emptyEl = document.getElementById("empty");
  const emptyMsgEl = document.getElementById("empty-msg");
  const hudEl = document.getElementById("hud");
  const hudListEl = document.getElementById("hud-list");
  const drawerEl = document.getElementById("drawer");
  const findingsListEl = document.getElementById("findings-list");
  const statusEl = document.getElementById("status");
  const countsEl = document.getElementById("counts");
  const btnEdges = document.getElementById("btn-edges");
  const btnHud = document.getElementById("btn-hud");
  const btnFindings = document.getElementById("btn-findings");
  const btnCloseDrawer = document.getElementById("btn-close-drawer");
  const cutAxisEl = document.getElementById("cut-axis");
  const cutPosEl = document.getElementById("cut-pos");
  const cutValEl = document.getElementById("cut-val");
  const explodeEl = document.getElementById("explode-pct");
  const explodeValEl = document.getElementById("explode-val");
  const btnMeasure = document.getElementById("btn-measure");
  const btnKeepouts = document.getElementById("btn-keepouts");
  const btnHardware = document.getElementById("btn-hardware");
  const btnUnits = document.getElementById("btn-units");
  const btnReset = document.getElementById("btn-reset");
  const readoutEl = document.getElementById("readout");
  const filePick = document.getElementById("file-pick");
  const openBtn = document.getElementById("open-btn");
  const camButtons = Array.from(document.querySelectorAll("[data-cam]"));

  let activeViewer = null;
  let edgesOn = true;
  let hudOpen = true;
  let drawerOpen = false;
  let measureOn = false;
  let unitMode = "mm";
  try { if (localStorage.getItem("cad_workshop_units") === "in") unitMode = "in"; } catch (_) {}
  if (btnUnits) btnUnits.textContent = unitMode;
  let currentFindings = [];
  let currentMetrics = null;
  let nextRpcId = 1;
  const pending = new Map();
  let lastSizeSent = "";
  const DEFAULT_HINT = "Drag: orbit | Shift/Right-drag: pan | Wheel: zoom | Click part: inspect";

  function postHost(msg) {
    if (window.parent && window.parent !== window) {
      window.parent.postMessage(msg, "*");
    }
  }

  function rpcRequest(method, params) {
    return new Promise((resolve, reject) => {
      const id = nextRpcId++;
      const timer = setTimeout(() => {
        if (pending.has(id)) {
          pending.delete(id);
          reject(new Error("Host RPC timeout for " + method));
        }
      }, 15000);
      pending.set(id, {
        resolve: (val) => { clearTimeout(timer); resolve(val); },
        reject: (err) => { clearTimeout(timer); reject(err); },
      });
      postHost({ jsonrpc: "2.0", id, method, params: params || {} });
    });
  }

  function rpcNotify(method, params) {
    postHost({ jsonrpc: "2.0", method, params: params || {} });
  }

  function reportSize() {
    const rect = document.documentElement.getBoundingClientRect();
    const w = Math.max(240, Math.round(rect.width || window.innerWidth || 640));
    const h = Math.max(200, Math.round(rect.height || window.innerHeight || 480));
    const key = w + "x" + h;
    if (key !== lastSizeSent) {
      lastSizeSent = key;
      rpcNotify("ui/notifications/size-changed", { width: w, height: h });
    }
  }

  function setStatus(text) {
    statusEl.textContent = String(text || "");
  }

  function formatMetricValue(v) {
    if (Array.isArray(v)) {
      return v.map((x) => (typeof x === "number" ? +x.toFixed(3) : String(x ?? ""))).join(" x ");
    }
    if (typeof v === "number") return String(+v.toFixed(4));
    if (v && typeof v === "object") return JSON.stringify(v);
    return String(v ?? "");
  }

  function computeBoundsMm(bodies) {
    const lo = [Infinity, Infinity, Infinity];
    const hi = [-Infinity, -Infinity, -Infinity];
    let verts = 0;
    let tris = 0;
    for (const b of bodies) {
      const pts = b.points || [];
      const faces = b.faces || [];
      verts += pts.length;
      tris += faces.length;
      for (const p of pts) {
        for (let i = 0; i < 3; i++) {
          if (p[i] < lo[i]) lo[i] = p[i];
          if (p[i] > hi[i]) hi[i] = p[i];
        }
      }
    }
    const size = verts > 0 ? [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]] : [0, 0, 0];
    return { size, verts, tris };
  }

  function renderHud(metrics, boundsInfo) {
    currentMetrics = metrics || null;
    while (hudListEl.firstChild) hudListEl.removeChild(hudListEl.firstChild);
    const rows = [];
    if (boundsInfo && boundsInfo.verts > 0) {
      const s = boundsInfo.size.map((n) => +n.toFixed(3));
      rows.push(["Extent (mm)", s.join(" x ")]);
    }
    if (metrics && typeof metrics === "object") {
      for (const [k, v] of Object.entries(metrics)) {
        if (v === null || v === undefined) continue;
        rows.push([k.replace(/_/g, " "), formatMetricValue(v)]);
      }
    }
    for (const [label, value] of rows) {
      const dt = document.createElement("dt");
      dt.textContent = String(label);
      const dd = document.createElement("dd");
      dd.textContent = String(value);
      hudListEl.appendChild(dt);
      hudListEl.appendChild(dd);
    }
    hudEl.hidden = !hudOpen || rows.length === 0;
  }

  function renderFindings(findings) {
    currentFindings = Array.isArray(findings) ? findings : [];
    btnFindings.textContent = "Findings (" + currentFindings.length + ")";
    while (findingsListEl.firstChild) findingsListEl.removeChild(findingsListEl.firstChild);
    if (!currentFindings.length) {
      const p = document.createElement("div");
      p.className = "finding-body";
      p.textContent = "No warnings or findings reported.";
      findingsListEl.appendChild(p);
    } else {
      for (const item of currentFindings) {
        const sev = String((item && item.severity) || "warning").toLowerCase();
        const card = document.createElement("div");
        card.className = "finding " + (sev === "error" ? "error" : sev === "info" ? "info" : "");
        const head = document.createElement("div");
        head.className = "finding-head";
        const sevEl = document.createElement("span");
        sevEl.className = "sev";
        sevEl.textContent = sev;
        const codeEl = document.createElement("span");
        codeEl.textContent = String((item && item.code) || "CHECK") + (item && item.location ? " - " + item.location : "");
        head.appendChild(sevEl);
        head.appendChild(codeEl);
        card.appendChild(head);
        if (item && item.evidence !== undefined && item.evidence !== null) {
          const ev = document.createElement("div");
          ev.className = "finding-body";
          ev.textContent = formatMetricValue(item.evidence);
          card.appendChild(ev);
        }
        if (item && item.action) {
          const act = document.createElement("div");
          act.className = "finding-body";
          act.textContent = String(item.action);
          card.appendChild(act);
        }
        findingsListEl.appendChild(card);
      }
    }
    drawerEl.hidden = !drawerOpen;
  }

  function showReadout(text) {
    if (!readoutEl) return;
    if (text) {
      readoutEl.textContent = String(text);
      readoutEl.hidden = false;
    } else {
      readoutEl.textContent = "";
      readoutEl.hidden = true;
    }
  }

  function syncCutLabel() {
    if (!cutValEl || !cutPosEl || !cutAxisEl) return;
    const ax = Number(cutAxisEl.value);
    cutPosEl.disabled = ax < 0;
    if (ax < 0 || !activeViewer || typeof activeViewer.getState !== "function") {
      cutValEl.textContent = "\u2014";
      return;
    }
    const pos = activeViewer.getState().cut.positionMm;
    if (pos === null || pos === undefined) { cutValEl.textContent = "\u2014"; return; }
    cutValEl.textContent = unitMode === "in" ? (pos / 25.4).toFixed(2) + '"' : pos.toFixed(1) + "mm";
  }

  function syncToolbars() {
    if (!activeViewer || typeof activeViewer.getState !== "function") return;
    const st = activeViewer.getState();
    btnEdges.setAttribute("aria-pressed", String(st.edges));
    edgesOn = st.edges;
    btnMeasure.setAttribute("aria-pressed", String(st.measure));
    measureOn = st.measure;
    btnKeepouts.hidden = !st.hasKeepouts;
    btnKeepouts.setAttribute("aria-pressed", String(st.keepouts));
    btnHardware.hidden = !st.hasHardware;
    btnHardware.setAttribute("aria-pressed", String(st.hardware));
    cutAxisEl.value = String(st.cut.axis);
    cutPosEl.value = String(st.cut.percent);
    explodeEl.value = String(st.explode);
    explodeValEl.textContent = Math.round(st.explode) + "%";
    for (const b of camButtons) b.setAttribute("aria-pressed", b.dataset.cam === st.camera ? "true" : "false");
    syncCutLabel();
  }

  function showModel(payload) {
    const bodies = Array.isArray(payload.bodies) ? payload.bodies : [];
    const kind = payload.kind || "part";
    const title = payload.name || payload.revision || "CAD Workshop Model";
    titleEl.textContent = String(title);
    const subParts = [];
    if (payload.kind) subParts.push(String(payload.kind));
    if (payload.revision && payload.revision !== title) subParts.push(String(payload.revision));
    subEl.textContent = subParts.join(" / ");

    const stats = computeBoundsMm(bodies);
    renderHud(payload.metrics, stats);
    renderFindings(payload.findings);

    if (activeViewer) {
      activeViewer.dispose();
      activeViewer = null;
    }
    showReadout("");
    if (!bodies.length) {
      emptyEl.hidden = false;
      emptyMsgEl.textContent = payload.status
        ? String(payload.status)
        : (payload.kind === "plan"
          ? "2D floor plan selected (metrics & findings loaded; no 3D solid mesh)."
          : "No 3D geometry bodies in payload.");
      countsEl.textContent = "";
      return;
    }
    emptyEl.hidden = true;
    countsEl.textContent = bodies.length + " bodies | " + stats.verts + " verts | " + stats.tris + " tris";
    activeViewer = view(canvas, bodies, kind, true, {
      units: unitMode,
      onSelect(info) {
        const st = activeViewer && activeViewer.getState ? activeViewer.getState() : null;
        if (measureOn) {
          if (st && st.measurement) return;
          if (info) {
            const msg = "Measure: selected " + info.label + " \u2014 click a second part";
            showReadout(msg);
            setStatus(msg);
          } else {
            showReadout("Measure: click a part");
            setStatus("Measure: click a part");
          }
          return;
        }
        if (info) {
          const text = info.detail || info.label;
          showReadout(text);
          setStatus("Selected: " + text);
        } else {
          showReadout("");
          setStatus(DEFAULT_HINT);
        }
      },
      onMeasure(m) {
        if (m) {
          showReadout(m.text);
          setStatus(m.text.replace(/\n/g, " | "));
        } else if (measureOn) {
          const st = activeViewer && activeViewer.getState ? activeViewer.getState() : null;
          if (st && st.selected >= 0) return;
          showReadout("Measure: click a part");
          setStatus("Measure: click a part");
        } else {
          const st = activeViewer && activeViewer.getState ? activeViewer.getState() : null;
          if (!st || st.selected < 0) showReadout("");
        }
      },
    });
    if (!edgesOn) activeViewer.act("edges", false);
    activeViewer.act("iso");
    syncToolbars();
    setStatus(DEFAULT_HINT);
  }

  function decodeBase64(b64) {
    const raw = atob(String(b64).replace(/\s+/g, ""));
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return bytes;
  }

  function isBinaryStl(bytes) {
    if (bytes.byteLength < 84) return false;
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const count = dv.getUint32(80, true);
    return count > 0 && bytes.byteLength === 84 + count * 50;
  }

  function parseBinaryStl(bytes, name) {
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const count = dv.getUint32(80, true);
    const points = new Array(count * 3);
    const faces = new Array(count);
    for (let i = 0; i < count; i++) {
      const base = 84 + i * 50 + 12;
      const i0 = i * 3;
      points[i0] = [dv.getFloat32(base, true), dv.getFloat32(base + 4, true), dv.getFloat32(base + 8, true)];
      points[i0 + 1] = [dv.getFloat32(base + 12, true), dv.getFloat32(base + 16, true), dv.getFloat32(base + 20, true)];
      points[i0 + 2] = [dv.getFloat32(base + 24, true), dv.getFloat32(base + 28, true), dv.getFloat32(base + 32, true)];
      faces[i] = [i0, i0 + 1, i0 + 2];
    }
    return { name: name || "model.stl", kind: "part", bodies: [{ id: name || "part", role: "part", points, faces }] };
  }

  function parseAsciiStl(text, name) {
    const points = [];
    const faces = [];
    const re = /vertex\s+([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s+([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s+([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)/g;
    let m;
    while ((m = re.exec(text)) !== null) {
      points.push([parseFloat(m[1]), parseFloat(m[2]), parseFloat(m[3])]);
      if (points.length % 3 === 0) {
        const k = points.length - 3;
        faces.push([k, k + 1, k + 2]);
      }
    }
    if (!faces.length) throw new Error("Empty ASCII STL");
    return { name: name || "model.stl", kind: "part", bodies: [{ id: name || "part", role: "part", points, faces }] };
  }

  function mat4Identity() {
    return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
  }

  function mat4Mul(a, b) {
    const o = new Array(16);
    for (let c = 0; c < 4; c++) {
      for (let r = 0; r < 4; r++) {
        o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
      }
    }
    return o;
  }

  function nodeMatrix(node, ignoreMilliScale) {
    if (Array.isArray(node.matrix) && node.matrix.length === 16) return node.matrix.slice();
    const t = node.translation || [0, 0, 0];
    const r = node.rotation || [0, 0, 0, 1];
    let s = node.scale || [1, 1, 1];
    if (ignoreMilliScale && Math.abs(s[0] - 0.001) < 1e-9 && Math.abs(s[1] - 0.001) < 1e-9 && Math.abs(s[2] - 0.001) < 1e-9) {
      s = [1, 1, 1];
    }
    const [x, y, z, w] = r;
    const x2 = x + x, y2 = y + y, z2 = z + z;
    const xx = x * x2, xy = x * y2, xz = x * z2;
    const yy = y * y2, yz = y * z2, zz = z * z2;
    const wx = w * x2, wy = w * y2, wz = w * z2;
    return [
      (1 - (yy + zz)) * s[0], (xy + wz) * s[0], (xz - wy) * s[0], 0,
      (xy - wz) * s[1], (1 - (xx + zz)) * s[1], (yz + wx) * s[1], 0,
      (xz + wy) * s[2], (yz - wx) * s[2], (1 - (xx + yy)) * s[2], 0,
      t[0], t[1], t[2], 1,
    ];
  }

  function transformPt(m, p) {
    return [
      m[0] * p[0] + m[4] * p[1] + m[8] * p[2] + m[12],
      m[1] * p[0] + m[5] * p[1] + m[9] * p[2] + m[13],
      m[2] * p[0] + m[6] * p[1] + m[10] * p[2] + m[14],
    ];
  }

  function parseGlb(bytes, name) {
    if (bytes.byteLength < 12) throw new Error("Truncated GLB");
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    if (dv.getUint32(0, true) !== 0x46546C67 || dv.getUint32(4, true) !== 2) {
      throw new Error("Invalid GLB header");
    }
    let off = 12;
    let doc = null;
    let bin = new Uint8Array(0);
    while (off + 8 <= bytes.byteLength) {
      const clen = dv.getUint32(off, true);
      const ctype = dv.getUint32(off + 4, true);
      off += 8;
      if (off + clen > bytes.byteLength) throw new Error("Truncated GLB chunk");
      const slice = bytes.subarray(off, off + clen);
      if (ctype === 0x4E4F534A && !doc) doc = JSON.parse(new TextDecoder().decode(slice));
      else if (ctype === 0x004E4942) bin = slice;
      off += clen;
    }
    if (!doc) throw new Error("Missing GLB JSON chunk");
    const binDv = new DataView(bin.buffer, bin.byteOffset, bin.byteLength);
    const accessors = doc.accessors || [];
    const views = doc.bufferViews || [];
    const ncompMap = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4 };

    function readAcc(idx) {
      const acc = accessors[idx];
      const view = views[acc.bufferView];
      const ncomp = ncompMap[acc.type];
      const ctype = acc.componentType;
      const bpe = ctype === 5121 ? 1 : ctype === 5123 ? 2 : 4;
      const stride = view.byteStride || (bpe * ncomp);
      const base = (view.byteOffset || 0) + (acc.byteOffset || 0);
      const out = new Array(acc.count);
      for (let i = 0; i < acc.count; i++) {
        const p = base + i * stride;
        if (ncomp === 1) {
          out[i] = ctype === 5121 ? binDv.getUint8(p) : ctype === 5123 ? binDv.getUint16(p, true) : ctype === 5125 ? binDv.getUint32(p, true) : binDv.getFloat32(p, true);
        } else {
          const row = new Array(ncomp);
          for (let j = 0; j < ncomp; j++) {
            const q = p + j * bpe;
            row[j] = ctype === 5126 ? binDv.getFloat32(q, true) : ctype === 5125 ? binDv.getUint32(q, true) : ctype === 5123 ? binDv.getUint16(q, true) : binDv.getUint8(q);
          }
          out[i] = row;
        }
      }
      return out;
    }

    const nodes = doc.nodes || [];
    const meshes = doc.meshes || [];
    const materials = doc.materials || [];
    const rootIdx = (doc.scenes && doc.scenes[doc.scene || 0] && doc.scenes[doc.scene || 0].nodes) || (nodes.length ? [0] : []);
    let cadUnits = null;
    let sizeMmExtra = null;
    for (const n of nodes) {
      if (n && n.extras && n.extras.cad_workshop_units) {
        cadUnits = n.extras.cad_workshop_units;
        if (Array.isArray(n.extras.size_mm)) sizeMmExtra = n.extras.size_mm;
        break;
      }
    }
    const unitScale = cadUnits === "mm" ? 1 : 1000;
    const bodies = [];

    function walk(nodeIdx, parentMat, isRoot) {
      const node = nodes[nodeIdx];
      if (!node) return;
      const ignoreMilli = isRoot && cadUnits === "mm";
      const world = mat4Mul(parentMat, nodeMatrix(node, ignoreMilli));
      if (typeof node.mesh === "number" && meshes[node.mesh]) {
        const m = meshes[node.mesh];
        for (const prim of m.primitives || []) {
          if (!prim.attributes || prim.attributes.POSITION === undefined) continue;
          const pts = readAcc(prim.attributes.POSITION).map((p) => transformPt(world, p).map((v) => v * unitScale));
          let faces;
          if (prim.indices !== undefined) {
            const idx = readAcc(prim.indices);
            faces = [];
            for (let i = 0; i + 2 < idx.length; i += 3) faces.push([idx[i], idx[i + 1], idx[i + 2]]);
          } else {
            faces = [];
            for (let i = 0; i + 2 < pts.length; i += 3) faces.push([i, i + 1, i + 2]);
          }
          let color = null;
          if (typeof prim.material === "number" && materials[prim.material]) {
            const pbr = materials[prim.material].pbrMetallicRoughness;
            if (pbr && Array.isArray(pbr.baseColorFactor)) {
              // glTF stores linear factors. The preview consumes sRGB display channels.
              color = pbr.baseColorFactor.slice(0, 3).map((c) => {
                const v = Math.max(0, Math.min(1, c));
                return Math.round(255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055));
              });
            }
          }
          bodies.push({ id: node.name || m.name || ("mesh-" + node.mesh), role: "part", color, points: pts, faces });
        }
      }
      for (const child of node.children || []) walk(child, world, false);
    }

    for (const r of rootIdx) walk(r, mat4Identity(), true);
    const metrics = { format: "glTF 2.0", units: "mm" };
    if (sizeMmExtra) metrics.size_mm = sizeMmExtra;
    return { name: name || "model.glb", kind: "part", bodies, metrics };
  }

  async function parse3mf(bytes, name) {
    const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    let eocd = -1;
    const minOff = Math.max(0, bytes.byteLength - 65558);
    for (let i = bytes.byteLength - 22; i >= minOff; i--) {
      if (dv.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    }
    const entries = [];
    const td = new TextDecoder();
    if (eocd >= 0) {
      const cdCount = dv.getUint16(eocd + 10, true);
      let off = dv.getUint32(eocd + 16, true);
      for (let i = 0; i < cdCount && off + 46 <= bytes.byteLength; i++) {
        if (dv.getUint32(off, true) !== 0x02014b50) break;
        const method = dv.getUint16(off + 10, true);
        const compSize = dv.getUint32(off + 20, true);
        const fnLen = dv.getUint16(off + 28, true);
        const exLen = dv.getUint16(off + 30, true);
        const cmLen = dv.getUint16(off + 32, true);
        const localOff = dv.getUint32(off + 42, true);
        const fname = td.decode(bytes.subarray(off + 46, off + 46 + fnLen));
        entries.push({ fname, method, compSize, localOff });
        off += 46 + fnLen + exLen + cmLen;
      }
    }
    if (!entries.length) {
      let off = 0;
      while (off + 30 <= bytes.byteLength && dv.getUint32(off, true) === 0x04034b50) {
        const method = dv.getUint16(off + 8, true);
        const compSize = dv.getUint32(off + 18, true);
        const fnLen = dv.getUint16(off + 26, true);
        const exLen = dv.getUint16(off + 28, true);
        const fname = td.decode(bytes.subarray(off + 30, off + 30 + fnLen));
        entries.push({ fname, method, compSize, localOff: off });
        off += 30 + fnLen + exLen + compSize;
      }
    }
    const target = entries.find((e) => /^\/?3d\/3dmodel\.model$/i.test(e.fname)) || entries.find((e) => /\.model$/i.test(e.fname));
    if (!target) throw new Error("No 3D/3dmodel.model inside 3MF");
    const lOff = target.localOff;
    const lFnLen = dv.getUint16(lOff + 26, true);
    const lExLen = dv.getUint16(lOff + 28, true);
    const dataStart = lOff + 30 + lFnLen + lExLen;
    const payload = bytes.subarray(dataStart, dataStart + target.compSize);
    let xmlText;
    if (target.method === 0) {
      xmlText = td.decode(payload);
    } else if (target.method === 8) {
      if (typeof DecompressionStream === "undefined") throw new Error("DecompressionStream unavailable");
      const ds = new DecompressionStream("deflate-raw");
      xmlText = await new Response(new Blob([payload]).stream().pipeThrough(ds)).text();
    } else {
      throw new Error("Unsupported 3MF compression method " + target.method);
    }
    const doc = new DOMParser().parseFromString(xmlText, "application/xml");
    const modelEl = doc.getElementsByTagNameNS("*", "model")[0];
    if (!modelEl) throw new Error("Invalid 3MF model XML");
    const unitMap = { millimeter: 1, centimeter: 10, meter: 1000, inch: 25.4, foot: 304.8, micron: 0.001 };
    const unitName = modelEl.getAttribute("unit") || "millimeter";
    const unitScale = unitMap[unitName] || 1;

    function parse3mfMatrix(str) {
      if (!str) return null;
      const nums = str.trim().split(/\s+/).map(Number);
      return nums.length === 12 ? nums : null;
    }

    function apply3mfTransform(pt, m) {
      if (!m) return pt;
      return [
        m[0] * pt[0] + m[3] * pt[1] + m[6] * pt[2] + m[9] * unitScale,
        m[1] * pt[0] + m[4] * pt[1] + m[7] * pt[2] + m[10] * unitScale,
        m[2] * pt[0] + m[5] * pt[1] + m[8] * pt[2] + m[11] * unitScale,
      ];
    }

    const objects = new Map();
    for (const obj of Array.from(doc.getElementsByTagNameNS("*", "object"))) {
      objects.set(obj.getAttribute("id"), obj);
    }
    const bodies = [];
    function collectObject(objId, chain, label) {
      const obj = objects.get(objId);
      if (!obj) return;
      const meshEl = obj.getElementsByTagNameNS("*", "mesh")[0];
      if (meshEl) {
        const pts = [];
        for (const v of Array.from(meshEl.getElementsByTagNameNS("*", "vertex"))) {
          let p = [parseFloat(v.getAttribute("x")) * unitScale, parseFloat(v.getAttribute("y")) * unitScale, parseFloat(v.getAttribute("z")) * unitScale];
          for (const m of chain) p = apply3mfTransform(p, m);
          pts.push(p);
        }
        const faces = [];
        for (const t of Array.from(meshEl.getElementsByTagNameNS("*", "triangle"))) {
          faces.push([parseInt(t.getAttribute("v1"), 10), parseInt(t.getAttribute("v2"), 10), parseInt(t.getAttribute("v3"), 10)]);
        }
        if (pts.length && faces.length) {
          bodies.push({ id: label || ("obj-" + objId), role: "part", points: pts, faces });
        }
      }
      for (const comp of Array.from(obj.getElementsByTagNameNS("*", "component"))) {
        const m = parse3mfMatrix(comp.getAttribute("transform"));
        collectObject(comp.getAttribute("objectid"), m ? [m, ...chain] : chain, obj.getAttribute("name") || label);
      }
    }

    const items = Array.from(doc.getElementsByTagNameNS("*", "item"));
    if (items.length) {
      for (const item of items) {
        const m = parse3mfMatrix(item.getAttribute("transform"));
        collectObject(item.getAttribute("objectid"), m ? [m] : [], null);
      }
    } else {
      for (const id of objects.keys()) collectObject(id, [], null);
    }
    return { name: name || "model.3mf", kind: "part", bodies, metrics: { format: "3MF", source_unit: unitName, display_units: "mm" } };
  }

  function normalizeJsonModel(obj, fallbackName) {
    if (Array.isArray(obj)) return { name: fallbackName || "Model", kind: "part", bodies: obj };
    if (obj && Array.isArray(obj.bodies)) return obj;
    if (obj && Array.isArray(obj.objects)) return { ...obj, bodies: obj.objects };
    return { ...obj, bodies: [] };
  }

  async function loadBinaryModel(bytes, name, mime) {
    const lower = String(name || "").toLowerCase();
    if (lower.endsWith(".glb") || mime === "model/gltf-binary" || (bytes.byteLength >= 4 && bytes[0] === 0x67 && bytes[1] === 0x6C && bytes[2] === 0x54 && bytes[3] === 0x46)) {
      showModel(parseGlb(bytes, name));
      return;
    }
    if (lower.endsWith(".3mf") || mime === "model/3mf" || (bytes.byteLength >= 4 && bytes[0] === 0x50 && bytes[1] === 0x4B && bytes[2] === 0x03 && bytes[3] === 0x04)) {
      showModel(await parse3mf(bytes, name));
      return;
    }
    if (lower.endsWith(".stl") || mime === "model/stl" || mime === "application/sla" || isBinaryStl(bytes)) {
      if (isBinaryStl(bytes)) showModel(parseBinaryStl(bytes, name));
      else showModel(parseAsciiStl(new TextDecoder().decode(bytes), name));
      return;
    }
    const text = new TextDecoder().decode(bytes);
    await loadTextModel(text, name, mime);
  }

  async function loadTextModel(text, name, mime) {
    const trimmed = String(text || "").trimStart();
    if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
      const parsed = JSON.parse(trimmed);
      showModel(normalizeJsonModel(parsed, name));
      return;
    }
    if (trimmed.startsWith("solid ") || String(name || "").toLowerCase().endsWith(".stl")) {
      showModel(parseAsciiStl(text, name));
      return;
    }
    throw new Error("Unsupported text CAD payload");
  }

  async function loadResourceUri(uri, name, mime) {
    setStatus("Loading " + (name || uri) + "...");
    const res = await rpcRequest("resources/read", { uri });
    const contents = Array.isArray(res && res.contents) ? res.contents : (res ? [res] : []);
    for (const item of contents) {
      if (item && typeof item.blob === "string") {
        await loadBinaryModel(decodeBase64(item.blob), name || item.uri || uri, item.mimeType || mime);
        return;
      }
      if (item && typeof item.text === "string") {
        await loadTextModel(item.text, name || item.uri || uri, item.mimeType || mime);
        return;
      }
    }
    throw new Error("Resource returned empty content");
  }

  async function handleToolInput(params) {
    const args = (params && (params.arguments || params.toolInput)) || params || {};
    const fileObj = args.file && typeof args.file === "object" ? args.file : null;
    const uri = (fileObj && fileObj.uri) || (typeof args.file === "string" ? args.file : null) || args.uri || args.resourceUri;
    const name = (fileObj && fileObj.name) || args.name || uri;
    const mime = (fileObj && fileObj.mimeType) || args.mimeType || "";
    if (typeof uri === "string" && uri) {
      try {
        await loadResourceUri(uri, name, mime);
      } catch (err) {
        setStatus("Load failed: " + err.message);
      }
    }
  }

  function updateProjectPicker(parsed) {
    if (!projSelect || !Array.isArray(parsed.available_projects)) return;
    while (projSelect.firstChild) projSelect.removeChild(projSelect.firstChild);
    for (const name of parsed.available_projects) {
      const opt = document.createElement("option");
      opt.value = String(name);
      opt.textContent = String(name);
      if (parsed.project && name === parsed.project) opt.selected = true;
      projSelect.appendChild(opt);
    }
    projSelect.hidden = parsed.available_projects.length === 0;
  }

  async function handleParsedPayload(parsed) {
    if (!parsed || typeof parsed !== "object") return false;
    updateProjectPicker(parsed);
    if (Array.isArray(parsed.bodies) || Array.isArray(parsed.objects)) {
      const normalized = normalizeJsonModel(parsed);
      if (!normalized.name && parsed.project) normalized.name = parsed.project;
      showModel(normalized);
      return true;
    }
    if (parsed.metrics || parsed.findings || parsed.revision) {
      showModel({
        name: parsed.project || parsed.revision || "Revision",
        revision: parsed.revision,
        kind: parsed.kind || "part",
        metrics: parsed.metrics,
        findings: parsed.findings,
        bodies: [],
      });
      if (parsed.kind !== "plan" && parsed.revision && parsed.record_sha256) {
        try {
          const reqArgs = { revision: parsed.revision, record_sha256: parsed.record_sha256 };
          if (parsed.project) reqArgs.project = parsed.project;
          const res3d = await rpcRequest("tools/call", {
            name: "get_3d_preview",
            arguments: reqArgs,
          });
          if (res3d && !res3d.isError) {
            await handleToolResult(res3d);
          }
        } catch (_) {}
      }
      return true;
    }
    return false;
  }

  async function handleToolResult(params) {
    if (!params) return;
    if (params.isError) {
      const errText = Array.isArray(params.content) && params.content[0] && params.content[0].text;
      setStatus(errText || "Tool returned an error.");
      return;
    }
    if (params.structuredContent && typeof params.structuredContent === "object") {
      if (await handleParsedPayload(params.structuredContent)) return;
    }
    const content = Array.isArray(params.content) ? params.content : [];
    for (const part of content) {
      if (!part || typeof part !== "object") continue;
      if (part.type === "resource" && part.resource) {
        const r = part.resource;
        if (typeof r.blob === "string") {
          await loadBinaryModel(decodeBase64(r.blob), r.uri || "model", r.mimeType || "");
          return;
        }
        if (typeof r.text === "string") {
          await loadTextModel(r.text, r.uri || "model", r.mimeType || "");
          return;
        }
        if (typeof r.uri === "string") {
          await loadResourceUri(r.uri, r.uri, r.mimeType || "");
          return;
        }
      }
      if (part.type === "text" && typeof part.text === "string") {
        const txt = part.text.trimStart();
        if (txt.startsWith("{") || txt.startsWith("[")) {
          const parsed = JSON.parse(txt);
          if (await handleParsedPayload(parsed)) return;
        } else if (txt.startsWith("solid ")) {
          showModel(parseAsciiStl(part.text, "model.stl"));
          return;
        }
      }
    }
  }

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (!msg || typeof msg !== "object" || msg.jsonrpc !== "2.0") return;
    if (msg.id !== undefined && msg.method === undefined) {
      const waiter = pending.get(msg.id);
      if (!waiter) return;
      pending.delete(msg.id);
      if (msg.error) waiter.reject(new Error(msg.error.message || "RPC error"));
      else waiter.resolve(msg.result);
      return;
    }
    const method = msg.method;
    if (method === "ui/initialize") {
      if (msg.id !== undefined) {
        postHost({ jsonrpc: "2.0", id: msg.id, result: { protocolVersion: PROTOCOL_VERSION, capabilities: {} } });
      }
      return;
    }
    if (method === "ui/notifications/tool-input") {
      handleToolInput(msg.params).catch((e) => setStatus("Input error: " + e.message));
    } else if (method === "ui/notifications/tool-result") {
      handleToolResult(msg.params).catch((e) => setStatus("Result error: " + e.message));
    } else if (method === "ui/resource-teardown") {
      if (activeViewer) { activeViewer.dispose(); activeViewer = null; }
      if (msg.id !== undefined) postHost({ jsonrpc: "2.0", id: msg.id, result: {} });
    } else if (msg.id !== undefined) {
      postHost({ jsonrpc: "2.0", id: msg.id, error: { code: -32601, message: "Method not found" } });
    }
  });

  for (const btn of camButtons) {
    btn.onclick = () => {
      if (activeViewer) activeViewer.act(btn.dataset.cam);
      for (const other of camButtons) other.setAttribute("aria-pressed", other === btn ? "true" : "false");
    };
  }
  btnEdges.onclick = () => {
    edgesOn = !edgesOn;
    btnEdges.setAttribute("aria-pressed", String(edgesOn));
    if (activeViewer) activeViewer.act("edges");
  };
  document.getElementById("btn-in").onclick = () => { if (activeViewer) activeViewer.act("in"); };
  document.getElementById("btn-out").onclick = () => { if (activeViewer) activeViewer.act("out"); };
  const updateCut = () => {
    if (activeViewer) activeViewer.act("cut", { axis: Number(cutAxisEl.value), percent: Number(cutPosEl.value) });
    syncCutLabel();
  };
  cutAxisEl.onchange = updateCut;
  cutPosEl.oninput = updateCut;
  explodeEl.oninput = () => {
    explodeValEl.textContent = explodeEl.value + "%";
    if (activeViewer) activeViewer.act("explode", Number(explodeEl.value));
  };
  btnMeasure.onclick = () => {
    measureOn = !measureOn;
    btnMeasure.setAttribute("aria-pressed", String(measureOn));
    if (activeViewer) activeViewer.act("measure", measureOn);
    if (measureOn) {
      showReadout("Measure: click a part");
      setStatus("Measure: click a part");
    } else {
      showReadout("");
      setStatus(DEFAULT_HINT);
    }
  };
  btnKeepouts.onclick = () => {
    if (!activeViewer) return;
    activeViewer.act("keepouts");
    syncToolbars();
  };
  btnHardware.onclick = () => {
    if (!activeViewer) return;
    activeViewer.act("hardware");
    syncToolbars();
  };
  btnUnits.onclick = () => {
    unitMode = unitMode === "in" ? "mm" : "in";
    btnUnits.textContent = unitMode;
    try { localStorage.setItem("cad_workshop_units", unitMode); } catch (_) {}
    if (activeViewer) activeViewer.act("units", unitMode);
    syncCutLabel();
  };
  btnReset.onclick = () => {
    if (!activeViewer) return;
    activeViewer.act("reset");
    syncToolbars();
    showReadout("");
    setStatus(DEFAULT_HINT);
  };
  btnHud.onclick = () => {
    hudOpen = !hudOpen;
    btnHud.setAttribute("aria-pressed", String(hudOpen));
    hudEl.hidden = !hudOpen || !hudListEl.childElementCount;
  };
  btnFindings.onclick = () => {
    drawerOpen = !drawerOpen;
    btnFindings.setAttribute("aria-pressed", String(drawerOpen));
    drawerEl.hidden = !drawerOpen;
  };
  btnCloseDrawer.onclick = () => {
    drawerOpen = false;
    btnFindings.setAttribute("aria-pressed", "false");
    drawerEl.hidden = true;
  };
  if (projSelect) {
    projSelect.onchange = async () => {
      if (!projSelect.value) return;
      setStatus("Loading " + projSelect.value + "...");
      try {
        const res = await rpcRequest("tools/call", {
          name: "open_3d_viewer",
          arguments: { project: projSelect.value },
        });
        await handleToolResult(res);
      } catch (err) {
        setStatus("Project load failed: " + err.message);
      }
    };
  }

  if (window.parent === window) {
    openBtn.hidden = false;
    openBtn.onclick = () => filePick.click();
    filePick.onchange = async () => {
      const f = filePick.files && filePick.files[0];
      if (!f) return;
      const buf = new Uint8Array(await f.arrayBuffer());
      await loadBinaryModel(buf, f.name, f.type);
    };
  }

  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => reportSize()).observe(document.documentElement);
  }

  rpcRequest("ui/initialize", {
    appInfo: { name: "CAD Workshop 3D Viewer", version: "0.19.0" },
    appCapabilities: {},
    protocolVersion: PROTOCOL_VERSION,
  })
    .then(() => {
      rpcNotify("ui/notifications/initialized", {});
      reportSize();
    })
    .catch(() => {
      reportSize();
    });
})();
</script>
</body>
</html>
"""


@lru_cache(maxsize=1)
def viewer_html() -> str:
    """Build the self-contained single-file MCP Apps 3D viewer HTML document."""
    return _HTML_HEAD + _embedded_viewer_js() + _HTML_TAIL
