"""Tests for 3D viewer ergonomics, Advanced Design editor, and Shop Packet UX."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from unittest import TestCase, skipUnless

from workshop import core

APP_ROOT = core.ROOT / "workshop" / "app"
VIEWER_JS = APP_ROOT / "viewer.js"
DESIGN_JS = APP_ROOT / "js" / "views" / "design.js"
PACKET_JS = APP_ROOT / "js" / "views" / "packet.js"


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


class ViewerUxStaticTests(TestCase):
    def test_viewer_js_static_contracts(self):
        text = VIEWER_JS.read_text(encoding="utf-8")
        self.assertIn("new Map()", text)
        self.assertIn("pointers", text)
        self.assertIn("ondblclick", text)
        self.assertIn("Escape", text)
        self.assertRegex(text, r"\[fr\]|/i\.test")
        self.assertIn("onpointercancel", text)
        self.assertIn("onlostpointercapture", text)
        self.assertLess(len(text.encode("utf-8")), 22 * 1024)

    def test_design_js_static_contracts(self):
        text = DESIGN_JS.read_text(encoding="utf-8")
        for token in (
            "export function parseDimensionInput(",
            'id="sourceDrawer"',
            'id="sourceEditor"',
            'id="sourcePreviewBtn"',
            'id="sourceSaveBtn"',
            'id="sourceRevertBtn"',
            'id="sourceStatus"',
            'id="paramUndo"',
            'id="paramRedo"',
            'id="paramFilter"',
            'class="paramRow"',
            'class="paramInputWrap"',
            'class="paramUnit"',
            'class="paramReset"',
            'class="paramUndoBar"',
            'class="viewerHint"',
            'class="copyBtn"',
            'id="copyMeasure"',
            "cad-design-save",
            "cad-viewer-clear",
            "cad_viewer_hint_seen",
            '"project-source"',
            'action: "read"',
            'action: "preview"',
            'action: "save"',
            "dispose()",
        ):
            self.assertIn(token, text, f"Missing contract token in design.js: {token}")
        self.assertIsNone(re.search(r"\b(?:window\.)?confirm\s*\(", text))

    def test_packet_js_static_contracts(self):
        text = PACKET_JS.read_text(encoding="utf-8")
        for token in (
            'id="packetChkProgress"',
            'class="chkProgressWrap"',
            'class="chkProgress"',
            'id="packetChkReset"',
            'id="packetRecalDrawer"',
            'class="recalDrawer',
            'id="packetRecalApply"',
            'class="packetTableActions',
            "data-table-copy",
            "data-table-csv",
            "toCsv",
            "toTsv",
            "parseDimensionInput",
            "download(",
        ):
            self.assertIn(token, text, f"Missing contract token in packet.js: {token}")
        self.assertIsNone(re.search(r"\b(?:window\.)?confirm\s*\(", text))


@skipUnless(shutil.which("node"), "Node.js is required for JS syntax and runtime tests")
class ViewerUxNodeTests(TestCase):
    def test_js_syntax_check(self):
        node = shutil.which("node")
        assert node is not None
        for path in (VIEWER_JS, DESIGN_JS, PACKET_JS):
            proc = subprocess.run(
                [node, "--check", str(path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"{path.name}: {proc.stderr.strip()}")

    def test_parse_dimension_input_cases(self):
        design_url = DESIGN_JS.resolve().as_uri()
        script = f"""
globalThis.location = {{ hash: "", origin: "http://127.0.0.1", pathname: "/", search: "" }};
globalThis.history = {{ replaceState() {{}} }};
globalThis.localStorage = {{ getItem: () => null, setItem() {{}}, removeItem() {{}} }};
globalThis.window = {{
  addEventListener() {{}},
  removeEventListener() {{}},
  dispatchEvent() {{}},
}};
globalThis.document = {{
  querySelector: () => null,
  querySelectorAll: () => [],
}};
const {{ parseDimensionInput }} = await import({json.dumps(design_url)});
const assert = (c, m) => {{ if (!c) throw new Error(m); }};
const cases = [
  ["88.5", "mm", "88.5"],
  ["-12", "mm", "-12"],
  [".75", "mm", "0.75"],
  ["0", "mm", "0"],
  ["-0", "mm", "0"],
  ["3/4", "in", "0.75"],
  ["23/32", "in", "0.71875"],
  ["-1/2", "mm", "-0.5"],
  ["36 1/2", "in", "36.5"],
  ["36-1/2", "in", "36.5"],
  ["-36-1/2", "in", "-36.5"],
  ["1 3/8", "in", "1.375"],
  ["1 in", "mm", "25.4"],
  ['3/4"', "mm", "19.05"],
  ["36 1/2 in", "mm", "927.1"],
  ["25.4 mm", "in", "1"],
  ["50.8mm", "in", "2"],
  ["12.5 mm", "mm", "12.5"],
  ["1/0", "mm", null],
  ["2 3/0", "in", null],
  ["abc", "mm", null],
  ["", "mm", null],
  ["   ", "in", null],
  ["NaN", "mm", null],
  ["Infinity", "mm", null],
  ["-Infinity", "mm", null],
  [NaN, "mm", null],
  [Infinity, "mm", null],
  [null, "mm", null],
  [undefined, "mm", null],
];
for (const [raw, units, expected] of cases) {{
  const got = parseDimensionInput(raw, units);
  assert(got === expected, `parseDimensionInput(${{JSON.stringify(raw)}}, ${{units}}) => ${{JSON.stringify(got)}}, expected ${{JSON.stringify(expected)}}`);
}}
console.log("PARSE_DIM_OK");
"""
        out = _run_node(script)
        self.assertIn("PARSE_DIM_OK", out)

    def test_viewer_multitouch_dblclick_and_keyboard_reset(self):
        viewer_url = VIEWER_JS.resolve().as_uri()
        script = f"""
import {{ view }} from {json.dumps(viewer_url)};
const assert = (c, m) => {{ if (!c) throw new Error(m); }};

const ctx2d = {{
  createImageData: (w, h) => ({{ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }}),
  putImageData: () => {{}},
  save: () => {{}}, restore: () => {{}}, scale: () => {{}}, translate: () => {{}},
  beginPath: () => {{}}, moveTo: () => {{}}, lineTo: () => {{}},
  stroke: () => {{}}, fillText: () => {{}},
}};
const canvas = {{
  width: 160, height: 160, clientWidth: 160, clientHeight: 160, isConnected: true,
  getContext: (k) => (k === "2d" ? ctx2d : null),
  getBoundingClientRect: () => ({{ left: 0, top: 0, bottom: 160, width: 160, height: 160 }}),
  setPointerCapture: () => {{}},
}};
const bodies = [{{
  id: "block",
  role: "part",
  points: [[0,0,0],[50,0,0],[50,50,0],[0,50,0],[0,0,50],[50,0,50],[50,50,50],[0,50,50]],
  faces: [[0,1,5],[0,5,4],[4,5,6],[4,6,7],[0,3,2],[0,2,1]],
}}];

const selects = [];
const v = view(canvas, bodies, "part", true, {{ onSelect: (i) => selects.push(i) }});

// Orbit away from iso, then dblclick resets to iso
canvas.onpointerdown({{ pointerId: 1, clientX: 50, clientY: 50, button: 0 }});
canvas.onpointermove({{ pointerId: 1, clientX: 90, clientY: 60 }});
canvas.onpointerup({{ pointerId: 1, clientX: 90, clientY: 60, button: 0 }});
assert(v.getState().camera === "custom", "drag orbits to custom");
canvas.ondblclick({{ preventDefault() {{}} }});
assert(v.getState().camera === "iso", "dblclick resets camera to iso");

// Keyboard f/F/r/R reset camera to iso
for (const key of ["f", "F", "r", "R"]) {{
  canvas.onkeydown({{ key: "ArrowLeft", preventDefault() {{}} }});
  assert(v.getState().camera === "custom", "arrow moves camera before " + key);
  canvas.onkeydown({{ key, preventDefault() {{}} }});
  assert(v.getState().camera === "iso", key + " resets camera to iso");
}}

// Escape exits measure mode and clears selection
v.act("measure", true);
assert(v.getState().measure === true, "measure mode enabled");
canvas.onkeydown({{ key: "Escape", preventDefault() {{}} }});
assert(v.getState().measure === false && v.getState().selected === -1, "Escape exits measure mode and clears selection");

// Two-pointer touch pinch cancels click pick cleanly
const beforeSelects = selects.length;
canvas.onpointerdown({{ pointerId: 10, clientX: 40, clientY: 80, button: 0 }});
canvas.onpointerdown({{ pointerId: 11, clientX: 120, clientY: 80, button: 0 }});
canvas.onpointermove({{ pointerId: 11, clientX: 150, clientY: 90 }});
canvas.onpointerup({{ pointerId: 11, clientX: 150, clientY: 90, button: 0 }});
canvas.onpointerup({{ pointerId: 10, clientX: 40, clientY: 80, button: 0 }});
assert(selects.length === beforeSelects, "multi-touch pinch canceled single-click picking");

// Cancel clears pointer map safely
canvas.onpointerdown({{ pointerId: 20, clientX: 50, clientY: 50, button: 0 }});
canvas.onpointercancel({{ pointerId: 20 }});
canvas.onpointerdown({{ pointerId: 21, clientX: 50, clientY: 50, button: 0 }});
canvas.onlostpointercapture({{ pointerId: 21 }});

v.dispose();
assert(canvas.ondblclick === null && canvas.onpointerdown === null && canvas.onpointercancel === null, "dispose clears handlers");
console.log("VIEWER_UX_OK");
"""
        out = _run_node(script)
        self.assertIn("VIEWER_UX_OK", out)
