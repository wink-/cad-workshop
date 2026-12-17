"""Tests for the unified WebGL 1.0 + 2D CPU fallback viewer and MCP Apps integration."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from unittest import TestCase, skipUnless

from setup import privacy
from workshop import core
from workshop.review import mcp_ui


VIEWER_JS = core.ROOT / "workshop/app/viewer.js"


def _run_node(script: str) -> str:
    node = shutil.which("node")
    assert node is not None
    res = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )
    if res.returncode != 0:
        raise AssertionError(f"Node exited {res.returncode}:\n{res.stderr}\n{res.stdout}")
    return res.stdout


class UnifiedViewerStaticTests(TestCase):
    def test_viewer_js_budget_privacy_and_entrypoint(self):
        raw = VIEWER_JS.read_bytes()
        self.assertLess(len(raw), 22 * 1024)
        privacy.verify_text(raw)
        text = raw.decode("utf-8")
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("</script", text.lower())
        self.assertIn(
            "export function view(canvas, bodies, kind, interactive = false, opts = {})",
            text,
        )

    def test_mcp_ui_viewer_html_invariants_and_toolbar(self):
        mcp_ui.viewer_html.cache_clear()
        html = mcp_ui.viewer_html()
        encoded = html.encode("utf-8")
        self.assertLess(len(encoded), 100 * 1024)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("<script src", html.lower())
        self.assertNotIn('<link rel="stylesheet"', html.lower())
        privacy.verify_text(encoded)

        for token in (
            "function view(canvas, bodies, kind",
            "ui/initialize",
            "open_3d_viewer",
            "proj-select",
            "cad_workshop_units",
            'id="cut-axis"',
            'id="cut-pos"',
            'id="cut-val"',
            'id="explode-pct"',
            'id="explode-val"',
            'id="btn-measure"',
            'id="btn-keepouts"',
            'id="btn-hardware"',
            'id="btn-units"',
            'id="btn-reset"',
            'id="readout"',
        ):
            self.assertIn(token, html)

        embedded = mcp_ui._embedded_viewer_js()
        self.assertNotIn("export function view(", embedded)
        self.assertIn("function view(canvas, bodies, kind", embedded)


@skipUnless(shutil.which("node"), "Node.js is required for JS viewer execution tests")
class UnifiedViewerRuntimeTests(TestCase):
    def _viewer_url(self) -> str:
        return VIEWER_JS.resolve().as_uri()

    def test_webgl_mode_features_cutaway_explode_picking_and_measure(self):
        url = self._viewer_url()
        script = f"""
import {{ view }} from {json.dumps(url)};
const assert = (c, m) => {{ if (!c) throw new Error(m); }};

function makeMockGl(state) {{
  return {{
    VERTEX_SHADER: 1, FRAGMENT_SHADER: 2, COMPILE_STATUS: 3, LINK_STATUS: 4,
    DEPTH_TEST: 5, DITHER: 6, ARRAY_BUFFER: 7, STATIC_DRAW: 8, FLOAT: 9,
    COLOR_BUFFER_BIT: 10, DEPTH_BUFFER_BIT: 11, POLYGON_OFFSET_FILL: 12,
    TRIANGLES: 13, LINES: 14, BLEND: 15, SRC_ALPHA: 16, ONE_MINUS_SRC_ALPHA: 17,
    RGBA: 18, UNSIGNED_BYTE: 19,
    createProgram: () => ({{}}),
    createShader: () => ({{}}),
    shaderSource: () => {{}},
    compileShader: () => {{}},
    getShaderParameter: () => true,
    attachShader: () => {{}},
    linkProgram: () => {{}},
    getProgramParameter: () => true,
    useProgram: () => {{}},
    enable: () => {{}},
    disable: () => {{}},
    getUniformLocation: (_p, n) => n,
    getAttribLocation: () => 0,
    enableVertexAttribArray: () => {{}},
    vertexAttribPointer: () => {{}},
    uniform1f: () => {{}},
    uniform1i: () => {{}},
    uniform2f: () => {{}},
    uniform3f: () => {{}},
    createBuffer: () => ({{}}),
    bindBuffer: () => {{}},
    bufferData: (_t, data) => {{ state.lastBuffer = Array.from(data); }},
    viewport: () => {{}},
    clear: () => {{}},
    polygonOffset: () => {{}},
    drawArrays: (mode, first, count) => {{ state.draws.push([mode, first, count]); }},
    blendFunc: () => {{}},
    depthMask: () => {{}},
    deleteBuffer: () => {{ state.disposedBuf = true; }},
    deleteProgram: () => {{ state.disposedProg = true; }},
    readPixels: (_x, _y, _w, _h, _f, _t, px) => {{ px.set(state.nextPixel); }},
  }};
}}

function makeCanvas(gl) {{
  return {{
    width: 200, height: 200, clientWidth: 200, clientHeight: 200, isConnected: true,
    getContext: (kind) => (kind === "webgl" ? gl : null),
    getBoundingClientRect: () => ({{ left: 0, top: 0, bottom: 200, width: 200, height: 200 }}),
    setPointerCapture: () => {{}},
  }};
}}

// 1. Empty & degenerate bodies must not throw or emit NaN.
{{
  const st = {{ lastBuffer: [], draws: [], nextPixel: [0, 0, 0, 255] }};
  const v0 = view(makeCanvas(makeMockGl(st)), [], "part", true);
  assert(v0.getState().renderer === "webgl", "expected webgl renderer");
  assert(st.lastBuffer.every(Number.isFinite), "empty buffer finite");
  v0.dispose();

  const degen = [{{
    id: "flat",
    role: "part",
    color: [200, 100, 50],
    points: [[10, 10, 10], [10, 10, 10], [10, 10, 10]],
    faces: [[0, 1, 2]],
  }}];
  const v1 = view(makeCanvas(makeMockGl(st)), degen, "part", false);
  assert(st.lastBuffer.every(Number.isFinite), "degenerate bounds finite");
  v1.dispose();
}}

// 2. Full assembly: colors (0..1 and 0..255), hardware, keepouts, cut, explode, picking, measure, units.
const bodies = [
  {{
    id: "left-leg",
    role: "joist",
    color: [0.2, 0.4, 0.8],
    points: [[0,0,0],[50,0,0],[50,50,0],[0,50,0],[0,0,100],[50,0,100],[50,50,100],[0,50,100]],
    faces: [[0,1,2],[0,2,3],[4,5,6],[4,6,7],[0,1,5],[0,5,4]],
    detail: "left-leg  /  leg  ·  50.00 × 50.00 × 100.00 mm",
  }},
  {{
    id: "right-leg",
    role: "joist",
    color: [200, 100, 50],
    points: [[150,0,0],[200,0,0],[200,50,0],[150,50,0],[150,0,125.4],[200,0,125.4],[200,50,125.4],[150,50,125.4]],
    faces: [[0,1,2],[0,2,3],[4,5,6],[4,6,7]],
    detail: "right-leg  /  leg  ·  50.00 × 50.00 × 125.40 mm",
  }},
  {{
    id: "caster-01",
    role: "hardware",
    points: [[10,10,-50],[40,10,-50],[40,40,-50],[10,40,-50]],
    faces: [[0,1,2],[0,2,3]],
    edges: [[0,1],[1,2],[2,3],[3,0]],
    detail: "caster-01  /  hardware",
  }},
  {{
    id: "saw-zone",
    role: "keepout",
    points: [[0,0,100],[200,50,100],[200,50,150],[0,0,150]],
    faces: [[0,1,2],[0,2,3]],
    edges: [[0,1],[1,2],[2,3],[3,0]],
  }},
];

const state = {{ lastBuffer: [], draws: [], nextPixel: [0, 0, 0, 255] }};
const canvas = makeCanvas(makeMockGl(state));
const selects = [];
const measures = [];
const v = view(canvas, bodies, "wood", true, {{
  onSelect: (info) => selects.push(info),
  onMeasure: (m) => measures.push(m),
}});

const init = v.getState();
assert(init.hasKeepouts === true && init.hasHardware === true, "keepout/hardware flags");
assert(init.camera === "iso" && init.edges === true, "initial camera and edges");
assert(state.lastBuffer.every(Number.isFinite), "initial GL buffer finite");

// Color normalization: RGB values in vertex buffer must be in [0, 1].
for (let i = 0; i < state.lastBuffer.length; i += 7) {{
  for (let c = 3; c < 6; c++) {{
    assert(state.lastBuffer[i + c] >= 0 && state.lastBuffer[i + c] <= 1.0001, "color normalized 0..1");
  }}
}}

// Hardware & keepouts toggle
const fullLen = state.lastBuffer.length;
v.act("hardware", false);
assert(v.getState().hardware === false, "hardware off");
assert(state.lastBuffer.length < fullLen, "hardware excluded from GL buffer");
v.act("hardware", true);
assert(state.lastBuffer.length === fullLen, "hardware restored");

v.act("keepouts");
assert(v.getState().keepouts === false, "keepouts toggled off");
assert(state.lastBuffer.length < fullLen, "keepouts excluded");
v.act("keepouts", true);

// Cutaway plane adds cut-intersection lines
v.act("cut", {{ axis: 0, percent: 50 }});
const cutState = v.getState();
assert(cutState.cut.axis === 0 && cutState.cut.percent === 50, "cut state updated");
assert(Math.abs(cutState.cut.positionMm - 100) < 1e-6, "cut positionMm at 50% X=100");
assert(state.lastBuffer.length > fullLen, "cut intersection lines added to buffer");
v.act("cut", {{ axis: -1 }});

// Explode shifts vertices outward
const preExplode = state.lastBuffer.slice();
v.act("explode", 100);
assert(v.getState().explode === 100, "explode 100");
assert(state.lastBuffer.some((val, idx) => Math.abs(val - preExplode[idx]) > 1e-4), "explode shifted vertices");
v.act("explode", 0);

// Pointer drag >= 5px orbits instead of picking
canvas.onpointerdown({{ pointerId: 1, clientX: 50, clientY: 50, button: 0 }});
canvas.onpointermove({{ clientX: 70, clientY: 50 }});
canvas.onpointerup({{ clientX: 70, clientY: 50, button: 0 }});
assert(v.getState().camera === "custom", "orbit drag sets custom camera");
assert(selects.length === 0, "drag did not trigger pick");

// Pointer click < 5px picks part and emits onSelect
state.nextPixel = [1, 0, 0, 255];
canvas.onpointerdown({{ pointerId: 1, clientX: 60, clientY: 60, button: 0 }});
canvas.onpointerup({{ clientX: 61, clientY: 61, button: 0 }});
assert(selects.length === 1 && selects[0].index === 0 && selects[0].id === "left-leg", "picked left-leg");
assert(selects[0].role === "joist" && selects[0].label === "left-leg", "select payload fields");

// Measure mode: pick two parts -> AABB gap + ruler + Imperial units
v.act("measure", true);
assert(v.getState().measure === true, "measure mode on");
state.nextPixel = [1, 0, 0, 255];
canvas.onpointerdown({{ pointerId: 1, clientX: 50, clientY: 50 }});
canvas.onpointerup({{ clientX: 50, clientY: 50 }});
const preRuler = state.lastBuffer.length;
state.nextPixel = [2, 0, 0, 255];
canvas.onpointerdown({{ pointerId: 1, clientX: 150, clientY: 50 }});
canvas.onpointerup({{ clientX: 150, clientY: 50 }});
const m = measures[measures.length - 1];
assert(m && Math.abs(m.gx - 100) < 1e-6 && m.gy === 0 && m.gz === 0, "AABB gap gx=100");
assert(Math.abs(m.gap - 100) < 1e-6, "gap=100");
assert(Math.abs(m.dzTop - 25.4) < 1e-6, "dzTop=25.4");
assert(m.text.includes("100.0 mm") && m.text.includes("25.4 mm"), "metric measure text");
assert(state.lastBuffer.length > preRuler, "ruler lines added to GL buffer");

v.act("units", "in");
const mIn = measures[measures.length - 1];
assert(mIn.units === "in" && mIn.text.includes('1"'), "imperial 1/16 formatting: " + mIn.text);

// Camera views, keyboard, reset, dispose
for (const cam of ["top", "front", "right", "iso"]) {{
  v.act(cam);
  assert(v.getState().camera === cam, "camera " + cam);
}}
canvas.onkeydown({{ key: "ArrowLeft", preventDefault() {{}} }});
assert(v.getState().camera === "custom", "ArrowLeft orbits");
v.act("reset");
const rst = v.getState();
assert(rst.camera === "iso" && rst.measure === false && rst.selected === -1 && rst.explode === 0, "reset state");
v.dispose();
assert(state.disposedBuf && state.disposedProg, "dispose cleans GL resources");
console.log("WEBGL_OK");
"""
        out = _run_node(script)
        self.assertIn("WEBGL_OK", out)

    def test_2d_cpu_fallback_rendering_cutaway_explode_and_measure(self):
        url = self._viewer_url()
        script = f"""
import {{ view }} from {json.dumps(url)};
const assert = (c, m) => {{ if (!c) throw new Error(m); }};

const stats = {{ puts: 0, strokes: 0, texts: [] }};
const ctx2d = {{
  createImageData: (w, h) => ({{ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }}),
  putImageData: (img) => {{ stats.lastImg = img; stats.puts++; }},
  save: () => {{}}, restore: () => {{}}, scale: () => {{}}, translate: () => {{}},
  beginPath: () => {{}}, moveTo: () => {{}}, lineTo: () => {{}},
  stroke: () => {{ stats.strokes++; }},
  fillText: (t) => {{ stats.texts.push(t); }},
}};
const canvas = {{
  width: 160, height: 160, clientWidth: 160, clientHeight: 160, isConnected: true,
  getContext: (kind) => (kind === "2d" ? ctx2d : null),
  getBoundingClientRect: () => ({{ left: 0, top: 0, bottom: 160, width: 160, height: 160 }}),
}};

// Two separated boxes facing front (Z up, X right) so clicking left & right hits both!
const box = (id, x0, x1, z1, color, role = "part") => ({{
  id, role, color,
  points: [
    [x0, 0, 0], [x1, 0, 0], [x1, 40, 0], [x0, 40, 0],
    [x0, 0, z1], [x1, 0, z1], [x1, 40, z1], [x0, 40, z1],
  ],
  faces: [
    [0,1,5],[0,5,4], [1,2,6],[1,6,5], [2,3,7],[2,7,6], [3,0,4],[3,4,7], [4,5,6],[4,6,7], [0,3,2],[0,2,1],
  ],
}});
const bodies = [
  box("left", 0, 40, 50, [220, 80, 60]),
  box("right", 100, 140, 75.4, [0.2, 0.7, 0.6]),
  box("ko", 40, 100, 60, [224, 87, 41], "keepout"),
];

const picked = [], measured = [];
const v = view(canvas, bodies, "part", true, {{
  onSelect: (info) => picked.push(info),
  onMeasure: (m) => measured.push(m),
}});
assert(v.getState().renderer === "2d", "fell back to 2d");
assert(stats.puts >= 1, "2d image drawn");
assert(stats.texts.includes("X") && stats.texts.includes("Z"), "2d triad drawn");

// Front view aligns X across [0..140] horizontally
v.act("front");
const nonZeroPixels = stats.lastImg.data.filter((_, i) => i % 4 === 3 && stats.lastImg.data[i] > 0).length;
assert(nonZeroPixels > 100, "2d rasterized pixels: " + nonZeroPixels);

// Cutaway in 2D draws orange cut-intersection strokes
const strokesBeforeCut = stats.strokes;
v.act("cut", {{ axis: 0, percent: 50 }});
assert(stats.strokes > strokesBeforeCut, "2d cutaway stroked cut lines");
v.act("cut", {{ axis: -1 }});

// Explode in 2D
v.act("explode", 50);
assert(v.getState().explode === 50, "2d explode state");
v.act("explode", 0);

// Pick left (~x=35) and right (~x=125) in front view in measure mode
v.act("measure", true);
canvas.onpointerdown({{ clientX: 35, clientY: 80, button: 0 }});
canvas.onpointerup({{ clientX: 35, clientY: 80, button: 0 }});
canvas.onpointerdown({{ clientX: 125, clientY: 80, button: 0 }});
canvas.onpointerup({{ clientX: 125, clientY: 80, button: 0 }});
const m = measured[measured.length - 1];
assert(m && m.a.id === "left" && m.b.id === "right", "2d picked both parts for measure");
assert(Math.abs(m.gx - 60) < 1e-6 && Math.abs(m.dzTop - 25.4) < 1e-6, "2d gap math accurate");

// Empty bodies in 2D safe
const vEmpty = view(canvas, [], "part", true);
assert(vEmpty.getState().renderer === "2d", "2d empty bodies safe");
vEmpty.dispose();
v.dispose();
console.log("FALLBACK_2D_OK");
"""
        out = _run_node(script)
        self.assertIn("FALLBACK_2D_OK", out)

    def test_mcp_ui_embedded_script_runs_cleanly_in_node(self):
        mcp_ui.viewer_html.cache_clear()
        html = mcp_ui.viewer_html()
        m = re.search(r"<script>\n\"use strict\";\n(.*)</script>", html, re.S)
        self.assertIsNotNone(m)
        script_body = m.group(1)
        harness = f"""
const elements = {{}};
const makeEl = (id) => {{
  const attrs = {{}};
  return {{
    id, hidden: false, disabled: false, value: id === "cut-axis" ? "-1" : "0",
    textContent: "", childElementCount: 0, children: [], dataset: {{}}, style: {{}},
    setAttribute(k, v) {{ attrs[k] = String(v); }},
    getAttribute(k) {{ return attrs[k]; }},
    appendChild(c) {{ this.children.push(c); this.childElementCount = this.children.length; }},
    removeChild(c) {{ this.children = this.children.filter(x => x !== c); this.childElementCount = this.children.length; }},
    get firstChild() {{ return this.children[0] || null; }},
    getContext: () => null,
    getBoundingClientRect: () => ({{ left: 0, top: 0, bottom: 200, width: 200, height: 200 }}),
  }};
}};
for (const id of [
  "canvas","title","proj-select","subtitle","empty","empty-msg","hud","hud-list",
  "drawer","findings-list","status","counts","btn-edges","btn-hud","btn-findings",
  "btn-close-drawer","cut-axis","cut-pos","cut-val","explode-pct","explode-val",
  "btn-measure","btn-keepouts","btn-hardware","btn-units","btn-reset","readout",
  "file-pick","open-btn","btn-in","btn-out"
]) elements[id] = makeEl(id);
globalThis.document = {{
  documentElement: makeEl("html"),
  getElementById: (id) => elements[id] || (elements[id] = makeEl(id)),
  querySelectorAll: () => [],
  createElement: (tag) => makeEl(tag),
}};
const listeners = {{}};
globalThis.window = {{
  parent: null,
  innerWidth: 800, innerHeight: 600,
  addEventListener: (ev, fn) => {{ (listeners[ev] ||= []).push(fn); }},
}};
globalThis.window.parent = {{
  postMessage(msg) {{
    if (msg && msg.id !== undefined && msg.method === "ui/initialize") {{
      for (const fn of listeners.message || []) {{
        queueMicrotask(() => fn({{ data: {{ jsonrpc: "2.0", id: msg.id, result: {{}} }} }}));
      }}
    }}
  }},
}};
{script_body}
const assert = (c, m) => {{ if (!c) throw new Error(m); }};
for (const fn of listeners.message || []) {{
  await fn({{
    data: {{
      jsonrpc: "2.0",
      method: "ui/notifications/tool-result",
      params: {{
        structuredContent: {{
          name: "bench-test",
          kind: "wood",
          bodies: [
            {{ id: "leg-1", role: "joist", points: [[0,0,0],[40,0,0],[40,40,0],[0,40,0],[0,0,80],[40,0,80],[40,40,80],[0,40,80]], faces: [[0,1,2],[0,2,3]] }},
            {{ id: "bolt-1", role: "hardware", points: [[60,0,0],[70,0,0],[70,10,0],[60,10,0]], faces: [[0,1,2],[0,2,3]] }},
            {{ id: "zone-1", role: "keepout", points: [[0,0,80],[70,40,80],[70,40,120],[0,0,120]], faces: [[0,1,2],[0,2,3]] }},
          ],
        }},
      }},
    }},
  }});
}}
assert(elements["btn-keepouts"].hidden === false, "keepouts button visible");
assert(elements["btn-hardware"].hidden === false, "hardware button visible");
elements["cut-axis"].value = "0";
elements["cut-pos"].value = "50";
elements["cut-axis"].onchange();
assert(elements["cut-val"].textContent.includes("mm"), "cut readout updated: " + elements["cut-val"].textContent);
elements["explode-pct"].value = "40";
elements["explode-pct"].oninput();
assert(elements["explode-val"].textContent === "40%", "explode readout updated");
elements["btn-measure"].onclick();
assert(elements["btn-measure"].getAttribute("aria-pressed") === "true", "measure toggled on");
assert(elements["readout"].hidden === false, "readout shown in measure mode");
elements["btn-units"].onclick();
assert(elements["btn-units"].textContent === "in", "units toggled to in");
elements["btn-reset"].onclick();
assert(elements["cut-val"].textContent === "\u2014", "reset clears cut readout");
console.log("MCP_UI_EMBED_OK");
process.exit(0);
"""
        node = shutil.which("node")
        assert node is not None
        res = subprocess.run([node, "-"], input=harness, capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("MCP_UI_EMBED_OK", res.stdout)
