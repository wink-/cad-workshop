"""Automated integrity, material-mapping, and headless browser tests for Three.js Studio render."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cv2
import numpy as np

from setup import privacy
from tests import fixtures
from workshop.app import studio_capture

APP_ROOT = Path(__file__).resolve().parents[1] / "workshop" / "app"
VENDOR_ROOT = APP_ROOT / "vendor"


def _png_size(raw: bytes) -> tuple[int, int]:
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError("Expected PNG signature")
    w, h = struct.unpack(">II", raw[16:24])
    return w, h


class StudioVendorIntegrityTests(TestCase):
    def test_vendored_checksums_and_privacy(self):
        manifest = (VENDOR_ROOT / "VENDOR.md").read_text(encoding="utf-8")
        expected_files = (
            "three.core.min.js",
            "three.module.min.js",
            "OrbitControls.js",
            "RoomEnvironment.js",
        )
        for name in expected_files:
            path = VENDOR_ROOT / name
            self.assertTrue(path.is_file(), f"Missing vendored file: {name}")
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            self.assertIn(digest, manifest, f"SHA-256 mismatch for {name}")
            self.assertTrue(privacy.path_ok(f"workshop/app/vendor/{name}"))
            privacy.verify_text(raw)
            text = raw.decode("utf-8")
            self.assertIsNone(
                re.search(r"""from\s+['"]three['"]""", text),
                f"Bare 'three' import remains in {name}",
            )
            self.assertNotIn("unpkg.com", text)
            self.assertNotIn("cdn.jsdelivr.net", text)

        for rel in (
            "workshop/app/vendor/VENDOR.md",
            "workshop/app/js/studio-materials.js",
            "workshop/app/js/studio-render.js",
        ):
            self.assertTrue(privacy.path_ok(rel))
            privacy.verify_text((Path(__file__).resolve().parents[1] / rel).read_bytes())


class StudioMaterialNodeTests(TestCase):
    def test_material_resolver_uvs_and_prng(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        mat_url = (APP_ROOT / "js" / "studio-materials.js").as_uri()
        script = f"""
import assert from 'node:assert/strict';
import {{
  resolveMaterialSpec,
  computeAlignedBoxUVs,
  mulberry32,
  isClashColor,
}} from {json.dumps(mat_url)};

// Clash overrides wood, metal, and paint!
const clashWood = resolveMaterialSpec({{ id: 'arm1', group: 'arms', role: 'model', color: [235, 65, 42] }}, 'wood', {{ finish: 'painted-matte' }});
assert.equal(clashWood.category, 'clash');
assert.equal(clashWood.grain, false);
assert.ok(clashWood.emissiveIntensity > 0);
assert.equal(isClashColor([235, 65, 42]), true);
assert.equal(resolveMaterialSpec({{ id: 'b', role: 'clash', color: '#efcf96' }}, 'wood').category, 'clash');

// Wood vs painted wood
const birchDeck = resolveMaterialSpec({{ id: 'deck1', group: 'decks', role: 'model', color: '#efcf96' }}, 'wood');
assert.equal(birchDeck.category, 'wood');
assert.equal(birchDeck.grain, true);
const paintedMatte = resolveMaterialSpec({{ id: 'deck1', group: 'decks', role: 'model', color: '#2f5d8a' }}, 'wood', {{ finish: 'painted-matte', sheen: 'matte' }});
assert.equal(paintedMatte.category, 'painted');
assert.equal(paintedMatte.grain, false);
assert.equal(paintedMatte.roughness, 0.78);
const paintedGloss = resolveMaterialSpec({{ id: 'deck1', group: 'decks', role: 'model', color: '#2f5d8a' }}, 'wood', {{ finish: 'painted-satin', sheen: 'gloss' }});
assert.equal(paintedGloss.roughness, 0.2);

// Hardware/metal, rubber wheel, prop, keepout, glazing
assert.equal(resolveMaterialSpec({{ id: 'mount', group: 'mounts', color: '#697a89' }}, 'wood').category, 'metal');
assert.equal(resolveMaterialSpec({{ id: 'screw-1', role: 'screw' }}, 'assembly').metalness, 0.78);
assert.equal(resolveMaterialSpec({{ id: 'w0', group: 'wheels', kind: 'wheel', color: '#364550' }}, 'wood').category, 'rubber');
assert.equal(resolveMaterialSpec({{ id: 'planer', role: 'prop', color: '#ed8619' }}, 'wood').category, 'prop');
const ko = resolveMaterialSpec({{ id: 'k', role: 'keepout', color: '#e05729' }}, 'wood');
assert.equal(ko.category, 'keepout');
assert.equal(ko.transparent, true);
assert.equal(ko.depthWrite, false);
const glass = resolveMaterialSpec({{ id: 'win', role: 'window' }}, 'building');
assert.equal(glass.category, 'glazing');
assert.equal(glass.transparent, true);

// Aligned box UVs align U along longest axis (here X: 2.0m vs Y: 0.2m vs Z: 0.1m).
const quadPos = new Float32Array([
  0, 0, 0,  2, 0, 0,  2, 0.2, 0,
  0, 0, 0,  2, 0.2, 0,  0, 0.2, 0,
]);
const uvs = computeAlignedBoxUVs(quadPos, 1.0);
assert.equal(uvs.length, 12);
assert.ok(uvs.every(Number.isFinite));
// Vertex 1 (x=2, y=0) has U=2, V=0; vertex 2 (x=2, y=0.2) has U=2, V=0.2.
assert.equal(uvs[2], 2);
assert.equal(uvs[3], 0);
assert.ok(Math.abs(uvs[5] - 0.2) < 1e-6);

// mulberry32 determinism
const r1 = mulberry32(42), r2 = mulberry32(42);
assert.deepEqual([r1(), r1(), r1()], [r2(), r2(), r2()]);
console.log('MATERIALS_OK');
"""
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("MATERIALS_OK", proc.stdout)


class StudioBrowserRenderTests(TestCase):
    def test_project_studio_toggle_and_deterministic_still(self):
        if not studio_capture.find_browser():
            self.skipTest("No local Chrome or Edge browser installed")
        with TemporaryDirectory(prefix="cad-studio-proj-test-") as tmp:
            out_png = Path(tmp) / "part-studio.png"

            def _setup(projects_dir: Path) -> str:
                fixtures.copy_built(projects_dir, "part", "fixture", part="plate")
                return "fixture"

            res = studio_capture.capture_project_still(
                out_png,
                setup_projects=_setup,
                width=1920,
                height=1080,
                camera="hero",
                mode="studio",
                verify_determinism=True,
                verify_roundtrip=True,
            )
            self.assertEqual(res["exceptions"], [])
            self.assertEqual(res["console_errors"], [])
            self.assertEqual(res["http_errors"], [])
            self.assertEqual(res["initial_renderer"], "webgl")
            self.assertEqual(res["renderer"], "threejs-studio")
            self.assertTrue(res["deterministic"], "Repeated 1920x1080 Studio PNG capture must be bit-identical")
            self.assertEqual(res["roundtrip"]["renderer"], "webgl")
            self.assertFalse(res["roundtrip"]["measureDisabled"])
            raw = out_png.read_bytes()
            self.assertEqual(_png_size(raw), (1920, 1080))
            img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            self.assertIsNotNone(img)
            self.assertGreater(float(img.std()), 5.0, "Studio render must be non-blank")

    def test_folding_table_studio_poses_determinism_and_webm(self):
        if not studio_capture.find_browser():
            self.skipTest("No local Chrome or Edge browser installed")
        with TemporaryDirectory(prefix="cad-studio-fold-test-") as tmp:
            res = studio_capture.capture_folding_table(
                tmp,
                width=1280,
                height=720,
                poses=(0.0, 0.5, 1.0),
                record_webm=True,
                webm_frames=18,
                webm_fps=12,
                include_technical=True,
                verify_determinism=True,
            )
            self.assertEqual(res["exceptions"], [])
            self.assertEqual(res["console_errors"], [])
            self.assertEqual(res["http_errors"], [])
            self.assertEqual(len(res["studio"]), 3)
            self.assertTrue(res["determinism"]["match"], "Repeated folding pose capture must be bit-identical")

            imgs = []
            for entry in res["studio"]:
                raw = Path(entry["path"]).read_bytes()
                self.assertEqual(_png_size(raw), (1280, 720))
                img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                self.assertGreater(float(img.std()), 5.0)
                imgs.append(img)
            # Poses 0.0 (Tower), 0.5 (Mid), and 1.0 (Table) must be visibly distinct.
            self.assertGreater(float(cv2.absdiff(imgs[0], imgs[1]).mean()), 1.0)
            self.assertGreater(float(cv2.absdiff(imgs[1], imgs[2]).mean()), 1.0)

            webm = res["webm"]
            self.assertIsNotNone(webm)
            webm_bytes = Path(webm["path"]).read_bytes()
            self.assertGreater(len(webm_bytes), 4096)
            self.assertEqual(webm_bytes[:4], b"\x1a\x45\xdf\xa3", "Expected valid EBML/WebM header")
            cap = cv2.VideoCapture(str(webm["path"]))
            decoded = []
            try:
                self.assertTrue(cap.isOpened())
                while True:
                    ok, frame = cap.read()
                    if not ok:
                        break
                    decoded.append(frame)
            finally:
                cap.release()
            self.assertGreaterEqual(len(decoded), 10, f"Expected multi-frame WebM, got {len(decoded)} frame(s)")
            self.assertGreater(
                float(cv2.absdiff(decoded[0], decoded[len(decoded) // 2]).mean()),
                1.0,
                "WebM video must show visible folding/unfolding motion",
            )
