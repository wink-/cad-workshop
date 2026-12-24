"""Tests for [appearance] finishes, 3D tote prop silhouettes, preview colors, and Zen WebGL shading."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from workshop import core, wood
from workshop.app import cache, preview
from workshop.wood import appearance, hardware_meshes, solids
from workshop.wood.types import Job, Keepout, Piece


class AppearanceUnitTests(TestCase):
    def test_finish_and_prop_presets_contract(self):
        self.assertEqual(len(appearance.FINISH_PRESETS), 23)
        for species in ("ash", "cedar", "poplar", "maple"):
            self.assertEqual(appearance.parse_color_phrase(species)[0], species)
            self.assertEqual(appearance.normalize_appearance({"preset": species})["finish"], "natural")
        self.assertEqual(appearance.FINISH_PRESETS["natural-birch"], "#d9be96")
        self.assertEqual(appearance.FINISH_PRESETS["slate-blue"], "#4b6b88")
        self.assertEqual(appearance.FINISH_PRESETS["matte-black"], "#22252a")
        self.assertEqual(appearance.FINISH_PRESETS["terracotta"], "#b85d43")

        self.assertEqual(
            set(appearance.PROP_PRESETS),
            {"tote-27gal", "tote-17gal", "tote-12gal"},
        )
        self.assertEqual(appearance.PROP_PRESETS["tote-27gal"]["size_mm"], [524.0, 778.0, 365.0])
        self.assertEqual(appearance.PROP_PRESETS["tote-17gal"]["size_mm"], [419.0, 622.0, 318.0])
        self.assertEqual(appearance.PROP_PRESETS["tote-12gal"]["size_mm"], [394.0, 546.0, 318.0])

    def test_normalize_appearance_valid_and_invalid(self):
        self.assertIsNone(appearance.normalize_appearance(None))
        self.assertIsNone(appearance.normalize_appearance({}))

        norm = appearance.normalize_appearance(
            {
                "frame_color": "Slate-Blue",
                "panel_color": "#AABBCC",
                "accent_color": "terracotta",
                "finish": "painted-satin",
                "sheen": "satin",
            }
        )
        self.assertEqual(
            norm,
            {
                "frame_color": "slate-blue",
                "panel_color": "#aabbcc",
                "accent_color": "terracotta",
                "finish": "painted-satin",
                "sheen": "satin",
            },
        )

        for bad in (
            "not-a-dict",
            {"unknown_key": "blue"},
            {"frame_color": "not-a-color"},
            {"panel_color": "#12345"},
            {"finish": "lacquer"},
            {"sheen": "ultra-gloss"},
            {"preset": "not-a-preset"},
        ):
            with self.assertRaises(ValueError):
                appearance.normalize_appearance(bad)

        # preset and finish preset shorthand normalize to frame/panel colors + finish
        self.assertEqual(
            appearance.normalize_appearance({"preset": "cobalt-blue"}),
            {
                "frame_color": "cobalt-blue",
                "panel_color": "cobalt-blue",
                "finish": "painted-satin",
            },
        )
        self.assertEqual(
            appearance.normalize_appearance({"finish": "cobalt-blue"}),
            {
                "frame_color": "cobalt-blue",
                "panel_color": "cobalt-blue",
                "finish": "painted-satin",
            },
        )
        self.assertEqual(
            appearance.normalize_appearance({"finish": "natural-birch"}),
            {
                "frame_color": "natural-birch",
                "panel_color": "natural-birch",
                "finish": "natural",
            },
        )
        # Explicit frame_color overrides preset while preserving panel_color from preset
        self.assertEqual(
            appearance.normalize_appearance(
                {"preset": "cobalt-blue", "frame_color": "walnut"}
            ),
            {
                "frame_color": "walnut",
                "panel_color": "cobalt-blue",
                "finish": "painted-satin",
            },
        )
        # Unknown field error lists valid fields
        with self.assertRaises(ValueError) as ctx:
            appearance.normalize_appearance({"color": "blue"})
        msg = str(ctx.exception)
        self.assertIn("Unknown appearance fields: color", msg)
        self.assertIn("Valid fields:", msg)
        for field in (
            "accent_color",
            "finish",
            "frame_color",
            "panel_color",
            "preset",
            "sheen",
        ):
            self.assertIn(field, msg)

    def test_color_to_rgb01_and_parse_color_phrase(self):
        self.assertEqual(appearance.color_to_rgb01("#ff8000"), [1.0, 0.502, 0.0])
        self.assertEqual(
            appearance.color_to_rgb01("navy"),
            appearance.color_to_rgb01("#1f3a5c"),
        )
        with self.assertRaises(ValueError):
            appearance.color_to_rgb01("chartreuse")

        cases = (
            ("paint it slate blue please", "slate-blue"),
            ("make the frame navy", "navy"),
            ("cobalt finish", "cobalt-blue"),
            ("paint it blue", "blue"),
            ("sage green cabinets", "sage-green"),
            ("forest green shelf", "forest-green"),
            ("paint it green", "forest-green"),
            ("matte black frame", "matte-black"),
            ("black shelves", "matte-black"),
            ("charcoal trim", "charcoal"),
            ("white paint", "white"),
            ("off-white cabinet", "off-white"),
            ("barn red", "red"),
            ("terracotta accent", "terracotta"),
            ("yellow doors", "yellow"),
            ("dark walnut", "walnut"),
            ("warm oak finish", "warm-oak"),
            ("natural birch", "natural-birch"),
            ("leave it natural wood", "natural-birch"),
            ("keep it unpainted", "natural-birch"),
        )
        for text, expected in cases:
            parsed = appearance.parse_color_phrase(text)
            self.assertIsNotNone(parsed, text)
            self.assertEqual(parsed[0], expected, text)
            self.assertEqual(parsed[1], appearance.FINISH_PRESETS[expected])

        # Word boundary prevents false positives inside unrelated words.
        self.assertIsNone(appearance.parse_color_phrase("stored crates"))
        self.assertIsNone(appearance.parse_color_phrase("3x3 tote shelf"))

    def test_resolve_piece_color(self):
        board = Piece("post-01-front", (0, 0, 0), (88.9, 38.1, 700), "spf", stock="board", role="leg")
        rail_front = Piece("rail-front", (38, 38, 600), (1400, 38.1, 88.9), "spf", stock="board", role="rail")
        leg = Piece("post-01-rear", (0, 0, 0), (88.9, 38.1, 700), "spf", stock="board", role="leg")
        panel = Piece("case-left", (0, 0, 0), (18, 500, 700), "birch-ply", stock="sheet", role="side")
        shelf = Piece("case-shelf-01", (18, 5, 300), (600, 480, 18), "birch-ply", stock="sheet", role="shelf")
        door = Piece("case-door-left", (2, 0, 2), (300, 18, 696), "birch-ply", stock="sheet", role="door")
        drawer = Piece("bay-01-drawer-01-face", (2, 0, 2), (300, 18, 150), "birch-ply", stock="sheet", role="drawer-front")
        wing = Piece("infeed-wing", (-300, 0, 700), (300, 500, 18), "birch-ply", stock="sheet", role="wing")

        self.assertIsNone(appearance.resolve_piece_color(leg, None))
        self.assertIsNone(appearance.resolve_piece_color(panel, {}))

        app_full = {"frame_color": "navy", "panel_color": "natural-birch", "accent_color": "terracotta"}
        self.assertEqual(appearance.resolve_piece_color(leg, app_full), appearance.color_to_rgb01("navy"))
        self.assertEqual(appearance.resolve_piece_color(board, app_full), appearance.color_to_rgb01("navy"))
        self.assertEqual(appearance.resolve_piece_color(rail_front, app_full), appearance.color_to_rgb01("navy"))
        self.assertEqual(appearance.resolve_piece_color(board, {"frame_color": "navy", "panel_color": "white"}), appearance.color_to_rgb01("navy"))
        self.assertEqual(appearance.resolve_piece_color(panel, app_full), appearance.color_to_rgb01("natural-birch"))
        self.assertEqual(appearance.resolve_piece_color(shelf, app_full), appearance.color_to_rgb01("natural-birch"))
        for front_piece in (door, drawer, wing):
            self.assertEqual(appearance.resolve_piece_color(front_piece, app_full), appearance.color_to_rgb01("terracotta"))

        # Fallbacks when only one color is specified
        app_frame_only = {"frame_color": "slate-blue"}
        self.assertEqual(appearance.resolve_piece_color(panel, app_frame_only), appearance.color_to_rgb01("slate-blue"))
        self.assertEqual(appearance.resolve_piece_color(door, app_frame_only), appearance.color_to_rgb01("slate-blue"))

        app_panel_only = {"panel_color": "sage-green"}
        self.assertEqual(appearance.resolve_piece_color(leg, app_panel_only), appearance.color_to_rgb01("sage-green"))
        self.assertEqual(appearance.resolve_piece_color(door, app_panel_only), appearance.color_to_rgb01("sage-green"))


class TotePropSilhouetteTests(TestCase):
    def test_27gal_tote_silhouette_bounds_and_colors(self):
        origin = (48.0, 35.0, 120.0)
        size = (524.0, 778.0, 365.0)
        job = Job(
            pieces=[],
            operations=[],
            hardware=[],
            steps=[],
            keepouts=[
                Keepout(
                    "tote-1-1",
                    origin,
                    size,
                    label="27-gal Storage Tote",
                    arsenal_ref="tote-27gal",
                ),
                Keepout(
                    "clear-zone",
                    (0.0, 0.0, 0.0),
                    (100.0, 100.0, 100.0),
                    label="Cable Clearance",
                ),
            ],
        )
        meshes = hardware_meshes.build_keepout_silhouette_meshes(job)
        by_id = {m["id"]: m for m in meshes}

        self.assertEqual(
            set(by_id),
            {"tote-1-1-body", "tote-1-1-grips", "tote-1-1-lid", "tote-1-1-lid-ribs"},
        )
        self.assertEqual(by_id["tote-1-1-body"]["color"], [0.11, 0.12, 0.14])
        self.assertEqual(by_id["tote-1-1-grips"]["color"], [0.18, 0.19, 0.22])
        self.assertEqual(by_id["tote-1-1-lid"]["color"], [0.95, 0.78, 0.10])
        self.assertEqual(by_id["tote-1-1-lid-ribs"]["color"], [0.88, 0.70, 0.06])

        x0, y0, z0 = origin
        sx, sy, sz = size
        for m in meshes:
            self.assertEqual(m["role"], "prop")
            for px, py, pz in m["points"]:
                self.assertTrue(x0 - 1e-4 <= px <= x0 + sx + 1e-4, m["id"])
                self.assertTrue(y0 - 1e-4 <= py <= y0 + sy + 1e-4, m["id"])
                self.assertTrue(z0 - 1e-4 <= pz <= z0 + sz + 1e-4, m["id"])

        # Body is inset 8mm on X/Y and ~84% height; lid overhangs full sx x sy.
        body_xs = [p[0] for p in by_id["tote-1-1-body"]["points"]]
        body_zs = [p[2] for p in by_id["tote-1-1-body"]["points"]]
        lid_xs = [p[0] for p in by_id["tote-1-1-lid"]["points"]]
        self.assertAlmostEqual(min(body_xs), x0 + 8.0, places=3)
        self.assertAlmostEqual(max(body_xs), x0 + sx - 8.0, places=3)
        self.assertAlmostEqual(max(body_zs) - min(body_zs), sz * 0.84, places=2)
        self.assertAlmostEqual(min(lid_xs), x0, places=3)
        self.assertAlmostEqual(max(lid_xs), x0 + sx, places=3)


class WoodAppearanceIntegrationTests(TestCase):
    def _sample_tote_shelf_toml(self) -> str:
        return """
name = "tote-rack"
kind = "wood"
family = "shelves"
units = "mm"
currency = "USD"
material = "birch-ply"
width_mm = 636
depth_mm = 840
height_mm = 1020
thickness_mm = 18

[appearance]
frame_color = "slate-blue"
panel_color = "natural-birch"
finish = "painted-satin"
sheen = "satin"

[case]
fronts = "shelves"
shelves = 1
shelf_bottoms_mm = [500]
back_mm = 6

[[keepouts]]
id = "tote-low"
label = "27-gal Tote Low"
arsenal_ref = "tote-27gal"
origin_mm = [56, 20, 22]
size_mm = [524, 778, 365]
mode = "both"

[[keepouts]]
id = "tote-high"
label = "27-gal Tote High"
arsenal_ref = "tote-27gal"
origin_mm = [56, 20, 522]
size_mm = [524, 778, 365]
mode = "both"
""".strip()

    def test_wood_build_validate_and_preview_with_appearance_and_totes(self):
        with TemporaryDirectory(prefix="wood-app-") as tmpdir:
            project = Path(tmpdir) / "tote-rack"
            project.mkdir()
            (project / "out").mkdir()
            (project / "src").mkdir()
            toml_text = self._sample_tote_shelf_toml()
            (project / "design.toml").write_text(toml_text, encoding="utf8")

            dest, report = wood.build(project)
            self.assertEqual(wood.validate(project), (dest, report))

            data = core.read_toml(project / "design.toml")
            job = wood.parse(data)
            self.assertEqual(
                job.appearance,
                {
                    "frame_color": "slate-blue",
                    "panel_color": "natural-birch",
                    "finish": "painted-satin",
                    "sheen": "satin",
                },
            )

            html = (dest / "model.html").read_text(encoding="utf8")
            m = re.search(r"const sets=(.*?);\n", html)
            self.assertIsNotNone(m)
            sets = json.loads(m.group(1))
            entries = {e["id"]: e for e in sets[0]}

            expected_birch = appearance.color_to_rgb01("natural-birch")
            self.assertEqual(entries["case-left"]["color"], expected_birch)
            self.assertEqual(entries["case-shelf-01"]["color"], expected_birch)
            self.assertIn("tote-low-body", entries)
            self.assertIn("tote-low-lid", entries)
            self.assertEqual(entries["tote-low-body"]["role"], "prop")
            self.assertEqual(entries["tote-low-lid"]["color"], [0.95, 0.78, 0.10])
            # Tote keep-outs render as solid prop silhouettes without an orange keepout box overlay.
            self.assertNotIn("tote-low", entries)

            # Fast preview propagates the exact same colors & tote props.
            cache.clear()
            _, _, prev_meshes, _ = preview._preview_wood(data, Path(tmpdir) / "cache")
            prev_by_id = {e["id"]: e for e in prev_meshes}
            self.assertEqual(prev_by_id["case-left"]["color"], expected_birch)
            self.assertEqual(prev_by_id["case-shelf-01"]["color"], expected_birch)
            self.assertEqual(prev_by_id["tote-high-lid"]["role"], "prop")
            self.assertNotIn("tote-high", prev_by_id)


@skipUnless(shutil.which("node"), "Node.js is required for JS viewer execution tests")
class ViewerZenAndPropTests(TestCase):
    def test_viewer_prop_role_zen_shadow_and_snapshot(self):
        url = (core.ROOT / "workshop/app/viewer.js").resolve().as_uri()
        script = f"""
import {{ view }} from {json.dumps(url)};
const assert = (c, m) => {{ if (!c) throw new Error(m); }};

const state = {{ ctxOpts: null, lastBuffer: [], draws: [], alphas: [], nextPixel: [0, 0, 0, 255] }};
const gl = {{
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
  uniform1f: (loc, v) => {{ if (loc === "alpha") state.alphas.push(v); }},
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
  deleteBuffer: () => {{}},
  deleteProgram: () => {{}},
  readPixels: (_x, _y, _w, _h, _f, _t, px) => {{ px.set(state.nextPixel); }},
}};
const canvas = {{
  width: 300, height: 200, clientWidth: 300, clientHeight: 200, isConnected: true,
  getContext: (kind, opts) => {{ if (kind === "webgl") {{ state.ctxOpts = opts; return gl; }} return null; }},
  getBoundingClientRect: () => ({{ left: 0, top: 0, bottom: 200, width: 300, height: 200 }}),
  toDataURL: (mime) => "data:" + mime + ";base64,TEST",
}};

const bodies = [
  {{
    id: "shelf-1",
    role: "gable",
    color: [0.85, 0.75, 0.59],
    points: [[0,0,0],[100,0,0],[100,100,0],[0,100,0],[0,0,20],[100,0,20],[100,100,20],[0,100,20]],
    faces: [[0,1,2],[0,2,3],[4,5,6],[4,6,7]],
    edges: [[0,1],[1,2]],
  }},
  {{
    id: "tote-lid",
    role: "prop",
    color: [0.95, 0.78, 0.10],
    points: [[10,10,20],[90,10,20],[90,90,20],[10,90,20],[10,10,50],[90,10,50],[90,90,50],[10,90,50]],
    faces: [[0,1,2],[0,2,3],[4,5,6],[4,6,7]],
    edges: [[4,5],[5,6]],
  }},
];

const v = view(canvas, bodies, "wood", true, {{ zen: true, preserveDrawingBuffer: true }});
assert(state.ctxOpts.preserveDrawingBuffer === true, "preserveDrawingBuffer passed to getContext");
assert(v.getState().hasKeepouts === true, "prop counts toward hasKeepouts toggle");
assert(v.snapshot("image/jpeg") === "data:image/jpeg;base64,TEST", "snapshot returns dataURL");

// Zen floor shadow plane adds 6 vertices (42 floats) with color [0.55, 0.54, 0.50] and part=0 in GF
// (immediately before the 6-vertex interactive XYZ triad T at the end of the buffer).
const gfShadow = state.lastBuffer.slice(-84, -42);
assert(Math.abs(gfShadow[3] - 0.55) < 1e-4 && Math.abs(gfShadow[4] - 0.54) < 1e-4 && Math.abs(gfShadow[5] - 0.50) < 1e-4, "zen shadow color");
assert(gfShadow[6] === 0, "zen shadow excluded from picking (part=0)");
assert(state.alphas.some(a => Math.abs(a - 0.11) < 1e-3), "zen shadow uses low alpha");

// Toggling keepouts hides prop geometry while leaving zen shadow plane intact.
const fullLen = state.lastBuffer.length;
v.act("keepouts", false);
assert(state.lastBuffer.length < fullLen, "keepouts toggle hides prop");
v.act("keepouts", true);
assert(state.lastBuffer.length === fullLen, "keepouts toggle restores prop");

v.dispose();
console.log("ZEN_VIEWER_OK");
"""
        node = shutil.which("node")
        assert node is not None
        res = subprocess.run(
            [node, "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("ZEN_VIEWER_OK", res.stdout)
