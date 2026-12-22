"""Tests for 3D click-to-measure ruler, hardware toggle in viewer.html, and shop-critical sub-dimensions in review.svg."""

import json
import re
import shutil
import subprocess
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from workshop import core, wood
from workshop.buildings import viewer
from workshop.wood import sheet


class ViewerMeasureTests(TestCase):
    def test_viewer_html_has_hardware_toggle_measure_mode_and_ruler(self):
        meshes = [
            {
                "id": "left-leg",
                "points": [
                    [0, 0, 0],
                    [50, 0, 0],
                    [50, 50, 0],
                    [0, 50, 0],
                    [0, 0, 100],
                    [50, 0, 100],
                    [50, 50, 100],
                    [0, 50, 100],
                ],
                "faces": [[0, 1, 2], [0, 2, 3]],
                "edges": [[0, 1], [1, 2], [2, 3], [3, 0]],
                "role": "joist",
                "detail": "left-leg  /  leg  ·  50.00 × 50.00 × 100.00 mm",
            },
            {
                "id": "right-leg",
                "points": [
                    [150, 0, 0],
                    [200, 0, 0],
                    [200, 50, 0],
                    [150, 50, 0],
                    [150, 0, 125.4],
                    [200, 0, 125.4],
                    [200, 50, 125.4],
                    [150, 50, 125.4],
                ],
                "faces": [[0, 1, 2], [0, 2, 3]],
                "edges": [[0, 1], [1, 2], [2, 3], [3, 0]],
                "role": "joist",
                "detail": "right-leg  /  leg  ·  50.00 × 50.00 × 125.40 mm",
            },
            {
                "id": "caster-01",
                "points": [[10, 10, -50], [40, 10, -50], [40, 40, -50], [10, 40, -50]],
                "faces": [[0, 1, 2], [0, 2, 3]],
                "edges": [[0, 1], [1, 2], [2, 3], [3, 0]],
                "role": "hardware",
                "detail": "caster-01  /  hardware  ·  30.00 × 30.00 × 50.00 mm",
            },
            {
                "id": "saw-zone",
                "points": [[0, 0, 100], [200, 50, 100], [200, 50, 150], [0, 0, 150]],
                "faces": [[0, 1, 2], [0, 2, 3]],
                "edges": [[0, 1], [1, 2], [2, 3], [3, 0]],
                "role": "keepout",
                "detail": "saw-zone  /  keep-out  ·  200.00 × 50.00 × 50.00 mm",
            },
        ]
        html = viewer.page(json.dumps([meshes]), "measure-bench", "200 × 50 × 100 mm")

        # Controls in <nav> order: keepouts -> hardware -> measure -> reset
        ko_idx = html.index('<button id="keepouts" aria-pressed="true" hidden>Keep-outs on</button>')
        hw_idx = html.index('<button id="hardware" aria-pressed="true" hidden>Hardware on</button>')
        ms_idx = html.index('<button id="measure" aria-pressed="false">Measure</button>')
        rs_idx = html.index('<button id="reset">Reset view</button>')
        self.assertLess(ko_idx, hw_idx)
        self.assertLess(hw_idx, ms_idx)
        self.assertLess(ms_idx, rs_idx)

        # Shader uniforms and highlight colors
        self.assertIn("uniform float selected, selectedB;", html)
        self.assertIn("vec3(0.05,0.8,0.68)", html)
        self.assertIn("vec3(0.95,0.58,0.14)", html)

        # Hardware toggle and measure state logic
        self.assertIn('p.role==="hardware"', html)
        self.assertIn("showHardware", html)
        self.assertIn("measureMode=false", html)
        self.assertIn("selectedB=0", html)
        self.assertIn("measurePair=null", html)
        self.assertIn("computeMeasure", html)
        self.assertIn("pushRuler", html)
        self.assertIn("fmtMeasure", html)
        self.assertIn('e.data.type==="cad-units"', html)
        self.assertIn("if(!pick){", html)

        # If Node.js is installed, execute the viewer script with lightweight stubs
        # to verify hardware filtering, AABB gap math, ruler buffer, and Imperial toggling.
        node = shutil.which("node")
        if node:
            m = re.search(r"<script>(.*)</script>", html, re.S)
            self.assertIsNotNone(m)
            script = m.group(1)
            harness = f"""
const listeners = {{}};
const elements = {{}};
function makeEl(id, extra = {{}}) {{
  const attrs = {{}};
  return Object.assign({{
    id, hidden: false, disabled: false, value: id === "axis" ? "-1" : "0",
    textContent: "", dataset: {{}}, options: [],
    setAttribute(k, v) {{ attrs[k] = String(v); }},
    getAttribute(k) {{ return attrs[k]; }},
    add(opt) {{ this.options.push(opt); }},
    setPointerCapture() {{}},
    getBoundingClientRect() {{ return {{ left: 0, bottom: 200, width: 200, height: 200 }}; }},
  }}, extra);
}}
for (const id of ["shell","frame","roof","keepouts","hardware","measure","reset","axis","cut","explode","position","storeys","storey","spread"]) {{
  elements[id] = makeEl(id, {{ hidden: id === "keepouts" || id === "hardware" }});
}}
const infoOut = makeEl("output");
const headerP = makeEl("header-p", {{ textContent: "200 × 50 × 100 mm" }});
const navEl = makeEl("nav");
const toolsEl = makeEl("tools");
const footerSpan = makeEl("footer-span");
let nextPixel = [0, 0, 0, 255];
let lastBuffer = null;
const mockGl = {{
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
  bufferData: (_t, data) => {{ lastBuffer = Array.from(data); }},
  viewport: () => {{}},
  clear: () => {{}},
  polygonOffset: () => {{}},
  drawArrays: () => {{}},
  blendFunc: () => {{}},
  depthMask: () => {{}},
  readPixels: (_x, _y, _w, _h, _f, _t, px) => {{ px.set(nextPixel); }},
}};
const canvasEl = makeEl("canvas", {{ width: 200, height: 200, clientWidth: 200, clientHeight: 200, getContext: () => mockGl }});
globalThis.document = {{
  getElementById: id => elements[id],
  querySelector: sel => ({{ canvas: canvasEl, output: infoOut, "header p": headerP, nav: navEl, ".tools": toolsEl, "footer span": footerSpan, ".tabs": makeEl("tabs") }}[sel]),
}};
globalThis.window = {{
  addEventListener(ev, fn) {{ (listeners[ev] ||= []).push(fn); }},
}};
globalThis.location = {{ origin: "http://127.0.0.1" }};
globalThis.localStorage = {{ getItem: () => "mm" }};
globalThis.devicePixelRatio = 1;
globalThis.Option = function(t, v) {{ this.text = t; this.value = v; }};
globalThis.ResizeObserver = class {{ observe() {{}} }};
{script}
const assert = (cond, msg) => {{ if (!cond) throw Error(msg); }};
assert(elements.hardware.hidden === false, "hardware button should unhide");
const bufWithHw = lastBuffer.length;
elements.hardware.onclick();
assert(elements.hardware.getAttribute("aria-pressed") === "false", "hardware toggle off");
assert(lastBuffer.length < bufWithHw, "hardware mesh should be excluded when hidden");
elements.reset.onclick();
assert(elements.hardware.getAttribute("aria-pressed") === "true", "reset restores hardware");

elements.measure.onclick();
assert(elements.measure.getAttribute("aria-pressed") === "true", "measure mode enabled");
nextPixel = [1, 0, 0, 255];
canvasEl.onpointerdown({{ pointerId: 1, clientX: 50, clientY: 50 }});
canvasEl.onpointerup({{ clientX: 50, clientY: 50 }});
assert(infoOut.textContent === "Measure: selected left-leg — click a second part", "1st click prompt: " + infoOut.textContent);

const preRulerLen = lastBuffer.length;
nextPixel = [2, 0, 0, 255];
canvasEl.onpointerdown({{ pointerId: 1, clientX: 150, clientY: 50 }});
canvasEl.onpointerup({{ clientX: 150, clientY: 50 }});
assert(infoOut.textContent.includes("Gap: 100.0 mm"), "gap mm: " + infoOut.textContent);
assert(infoOut.textContent.includes("Top ΔZ: 25.4 mm"), "dzTop mm: " + infoOut.textContent);
assert(lastBuffer.length > preRulerLen, "ruler lines added to GL buffer");

for (const fn of listeners.message || []) {{
  fn({{ origin: "http://127.0.0.1", data: {{ type: "cad-units", units: "in" }} }});
}}
assert(infoOut.textContent.includes('Top ΔZ: 1"'), "imperial unit switch: " + infoOut.textContent);
console.log("VIEWER_OK");
"""
            res = subprocess.run(
                [node, "-e", harness],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            self.assertIn("VIEWER_OK", res.stdout)

    def test_sheet_sub_dimensions_floor_datum_and_key_clearances(self):
        data = tomllib.loads(
            (core.ROOT / "examples/wood/saw-stand.toml").read_text(encoding="utf8")
        )
        job = wood.parse(data)
        job_with_ko = SimpleNamespace(
            pieces=job.pieces,
            operations=job.operations,
            hardware=job.hardware,
            steps=job.steps,
            wings=job.wings,
            casters=job.casters,
            keepouts=[
                SimpleNamespace(
                    id="saw-zone",
                    origin=(150.0, 50.0, 745.1),
                    size=(460.0, 500.0, 320.0),
                    label="Table saw",
                    arsenal_ref=None,
                    mode="both",
                )
            ],
        )
        svg_bytes = sheet.sheet(job_with_ko, data)
        self.assertEqual(svg_bytes, sheet.sheet(job_with_ko, data))
        svg_text = svg_bytes.decode("utf8")
        root = ET.fromstring(svg_text)
        self.assertTrue(root.tag.endswith("svg"))

        # Existing attributes preserved
        self.assertIn('data-unit-label="1"', svg_text)
        self.assertIn('data-mm-size="762,610,533"', svg_text)

        # Core stand width sub-dimension on 01 FRONT
        self.assertRegex(svg_text, r'class="subdim"[^>]*data-mm-val="762"[^>]*>762<')

        # Floor datum line on 01 FRONT & 03 RIGHT + deck above floor on 03 RIGHT
        self.assertEqual(svg_text.count(">FLOOR<"), 2)
        self.assertRegex(svg_text, r'class="subdim"[^>]*data-mm-val="660"[^>]*>660<')

        # KEY CLEARANCES block with data-mm-val spans and strictly above y=832 footer
        self.assertIn("KEY CLEARANCES", svg_text)
        self.assertIn('data-mm-val="660" data-mm-unit="in">660 mm<', svg_text)
        self.assertIn('data-mm-val="890.1" data-mm-unit="in">890.1 mm<', svg_text)
        self.assertIn('data-mm-val="584.2" data-mm-unit="in">584.2 mm<', svg_text)
        self.assertIn(">1 envelopes<", svg_text)

        ns = {"svg": "http://www.w3.org/2000/svg"}
        for el in root.findall(".//svg:text", ns):
            y_attr = el.get("y")
            x_attr = el.get("x")
            if y_attr is not None and x_attr is not None and float(x_attr) >= 900:
                txt = el.text or ""
                if txt != "DO NOT SCALE":
                    self.assertLess(float(y_attr), 832.0, f"Text '{txt}' overlaps footer")

    def test_sheet_plain_bench_omits_optional_clearances_cleanly(self):
        data = tomllib.loads(wood.starter("plain-bench", "bench"))
        job = wood.parse(data)
        svg_text = sheet.sheet(job, data).decode("utf8")
        ET.fromstring(svg_text)
        self.assertIn("ASSEMBLY REVIEW    /    MM", svg_text)

    def test_imperial_wood_sheet_and_model_default_to_inches(self):
        with TemporaryDirectory(prefix="cad-imp-sheet-") as tmp:
            project = core.new_project(
                "wood", "imperial-stand", base=Path(tmp), family="bench", units="in"
            )
            dest, _ = wood.build(project)
            svg_text = (dest / "review.svg").read_text(encoding="utf8")
            ET.fromstring(svg_text)
            self.assertIn("ASSEMBLY REVIEW    /    IN", svg_text)
            self.assertNotIn("ASSEMBLY REVIEW    /    MM", svg_text)
            self.assertIn('data-unit-label="1"', svg_text)
            self.assertRegex(svg_text, r'data-mm-size="[^"]+"[^>]*>[^<]+ in<')
            self.assertRegex(svg_text, r'class="dim"[^>]*data-mm-val="[^"]+"[^>]*>[^<]+&quot;<')
            model_html = (dest / "model.html").read_text(encoding="utf8")
            self.assertIn('let unitMode="in";', model_html)
        self.assertNotIn("KEY CLEARANCES", svg_text)
        self.assertNotIn(">FLOOR<", svg_text)
