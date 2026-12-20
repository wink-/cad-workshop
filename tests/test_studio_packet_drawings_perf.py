"""Tests for cabinet Shop Packet checklist parity, mfg-drawing PDF surfacing, and Home thumb cache."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from workshop import core, machine, packet
from workshop.app import Session
from workshop.app import projects as studio_projects
from workshop.review import records

APP_ROOT = Path(__file__).resolve().parents[1] / "workshop" / "app"


def _minimal_pdf_bytes() -> bytes:
    """Return a minimal valid single-page PDF that pypdfium2 renders cleanly."""
    body_objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents 4 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Length 0 >>\nstream\n\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in body_objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _write_mfg_drawing(folder: Path, revision: str, pdf_bytes: bytes, *, stamp: str = "20261220-050000-000001Z", hash_override: str | None = None) -> Path:
    mfg_dir = folder / "out" / f"mfg-drawing-{stamp}"
    mfg_dir.mkdir(parents=True, exist_ok=True)
    (mfg_dir / "drawing.pdf").write_bytes(pdf_bytes)
    digest = hashlib.sha256(pdf_bytes).hexdigest() if hash_override is None else hash_override
    (mfg_dir / "source.json").write_text(
        json.dumps({"schema": 1, "process": "drawing", "source": {"revision": revision}}),
        encoding="utf-8",
    )
    (mfg_dir / "checks.json").write_text(
        json.dumps({"schema": 1, "sha256": {"drawing.pdf": digest}}),
        encoding="utf-8",
    )
    return mfg_dir


class StudioPacketDrawingsPerfTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="studio_pdp_")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.config = machine.defaults()
        self.session = Session(self.home, self.config, demo=True)
        self.session.projects.mkdir(parents=True)

    def _ask(self, op, p=None, **params):
        args = {
            k: p[k]
            for k in ("name", "revision", "sha", "digest", "intent_sha")
            if p and k in p
        }
        return self.session.dispatch({**args, **params, "op": op})

    def test_cabinet_shop_packet_checklist_with_and_without_back(self):
        folder = core.new_project("cabinet", "oak-unit", self.session.projects)
        studio_projects.build(folder, self.config)
        p = self._ask("project", name="oak-unit")
        payload = self._ask("packet", p)
        items = payload["tables"]["checklist"]

        self.assertEqual(len(items), 8)
        for idx, item in enumerate(items, 1):
            self.assertEqual(set(item), {"id", "label", "detail"})
            self.assertEqual(item["id"], f"step-{idx}")
            self.assertEqual(item["label"], f"Step {idx:02d}")
            self.assertTrue(item["detail"])

        combined = "\n".join(item["detail"] for item in items)
        self.assertIn("panels.csv", combined)
        self.assertIn("drilling.csv", combined)
        self.assertIn("rear back panel", combined.lower())
        self.assertIn("setback", combined.lower())
        self.assertIn("adjustable shelves", combined.lower())

        # Now rebuild with back_mm = 0 and verify the rear-back step is skipped cleanly.
        no_back_folder = core.new_project("cabinet", "open-unit", self.session.projects)
        design_path = no_back_folder / "design.toml"
        text = design_path.read_text(encoding="utf-8")
        lines = []
        for line in text.splitlines():
            if line.strip().startswith("back_mm"):
                lines.append("back_mm = 0")
            else:
                lines.append(line)
        design_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        studio_projects.build(no_back_folder, self.config)
        p2 = self._ask("project", name="open-unit")
        payload2 = self._ask("packet", p2)
        items2 = payload2["tables"]["checklist"]

        self.assertEqual(len(items2), 7)
        combined2 = "\n".join(item["detail"] for item in items2).lower()
        self.assertNotIn("rear back panel", combined2)
        self.assertNotIn("back panel", combined2)

    def test_cabinet_checklist_handles_missing_drilling_keys(self):
        class _DummyRec:
            kind = "cabinet"
            data = {
                "material": "birch-ply",
                "thickness_mm": 18,
                "back_mm": 6,
                "back_material": "hardboard",
                "shelves": 1,
                "drilling": {},
            }

        bundle = {
            "rec": _DummyRec(),
            "allowed_files": set(),
            "info": {},
            "brief_md": "",
        }
        items = packet._extract_checklist(bundle)
        self.assertEqual(len(items), 8)
        self.assertIn("drilling.csv", items[4]["detail"])
        self.assertIn("the adjustable shelf", items[7]["detail"])

    def test_mfg_drawing_pdf_surfaced_exported_and_rendered(self):
        folder = core.new_project("part", "flange-dwg", self.session.projects, part="flange")
        studio_projects.build(folder, self.config)

        # Before mfg-drawing exists, drawing_files is absent.
        info_before = studio_projects.describe(folder)
        self.assertNotIn("drawing_files", info_before)
        files_before = list(info_before["files"])

        pdf_bytes = _minimal_pdf_bytes()
        _write_mfg_drawing(folder, info_before["revision"], pdf_bytes)

        info_after = studio_projects.describe(folder)
        self.assertEqual(info_after.get("drawing_files"), ["mfg-drawing/drawing.pdf"])
        # info["files"] must remain untouched.
        self.assertEqual(info_after["files"], files_before)
        self.assertNotIn("mfg-drawing/drawing.pdf", info_after["files"])

        exported = self._ask("file", info_after, file="mfg-drawing/drawing.pdf")
        self.assertEqual(exported, pdf_bytes)

        sheet = self._ask("sheet", info_after, file="mfg-drawing/drawing.pdf", page=0)
        self.assertEqual(sheet["count"], 1)
        png = base64.b64decode(sheet["image"])
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_mfg_drawing_rejects_tampered_stale_and_bad_json(self):
        folder = core.new_project("part", "tampered-dwg", self.session.projects, part="plate")
        studio_projects.build(folder, self.config)
        info = studio_projects.describe(folder)
        pdf_bytes = _minimal_pdf_bytes()

        # 1. Stale revision
        stale_dir = _write_mfg_drawing(folder, "build-20000101-000000-000000Z", pdf_bytes, stamp="20261220-010000-000001Z")
        self.assertNotIn("drawing_files", studio_projects.describe(folder))
        with self.assertRaises(ValueError):
            self._ask("file", info, file="mfg-drawing/drawing.pdf")

        # 2. Tampered PDF bytes (hash mismatch)
        bad_dir = _write_mfg_drawing(folder, info["revision"], pdf_bytes, stamp="20261220-020000-000001Z")
        (bad_dir / "drawing.pdf").write_bytes(pdf_bytes + b"tampered")
        self.assertNotIn("drawing_files", studio_projects.describe(folder))
        with self.assertRaises(ValueError):
            self._ask("file", info, file="mfg-drawing/drawing.pdf")

        # 3. Missing drawing.pdf entry in checks.json
        (bad_dir / "checks.json").write_text(json.dumps({"schema": 1, "sha256": {}}), encoding="utf-8")
        self.assertNotIn("drawing_files", studio_projects.describe(folder))

        # 4. Corrupt JSON in source.json
        (bad_dir / "source.json").write_text("{not-json", encoding="utf-8")
        self.assertNotIn("drawing_files", studio_projects.describe(folder))

        # Ensure helper also returns None directly on broken newest drawing even if stale dir exists.
        rec = records.read(folder)
        self.assertTrue(stale_dir.is_dir())
        self.assertIsNone(studio_projects._current_mfg_drawing(folder, rec))

    def test_static_js_contracts_for_home_cache_and_drawings(self):
        home_js = (APP_ROOT / "js" / "views" / "home.js").read_text(encoding="utf-8")
        self.assertIn("const thumbCache = new Map()", home_js)
        self.assertIn("MAX_THUMB_CACHE = 64", home_js)
        self.assertIn("running < 4", home_js)
        self.assertIn('toDataURL("image/png")', home_js)
        self.assertIn("${p.name}:${p.digest}:${p.kind}", home_js)

        eng_js = (APP_ROOT / "js" / "views" / "engineering.js").read_text(encoding="utf-8")
        self.assertIn("p.drawing_files", eng_js)
        self.assertIn("mfg-drawing/drawing.pdf", eng_js)
        self.assertIn("Engineering drawing (PDF)", eng_js)
        self.assertIn("Manufacturing → Drawing.", eng_js)
        self.assertNotIn('<div class="image">Loading…</div>', home_js)
        self.assertIn('imgEl.textContent = "Loading…"', home_js)

    def test_describe_cache_hits_and_invalidates(self):
        folder = core.new_project("part", "cache-plate", self.session.projects, part="plate")
        studio_projects.build(folder, self.config)
        first = studio_projects.describe(folder)
        second = studio_projects.describe(folder)
        self.assertEqual(first, second)
        self.assertIsNot(first, second)

        # Mutate design.toml -> cache must invalidate immediately
        toml_path = folder / "design.toml"
        toml_path.write_text(
            toml_path.read_text(encoding="utf-8").replace("width_mm = 80", "width_mm = 84"),
            encoding="utf-8",
        )
        third = studio_projects.describe(folder)
        self.assertNotEqual(third["sha"], first["sha"])
        self.assertEqual(third["parameters"]["dimensions.width_mm"], 84)

        # Rebuild then add valid intent.json -> cache must invalidate immediately
        studio_projects.build(folder, self.config)
        rebuilt = studio_projects.describe(folder)
        from workshop import intent

        rec = records.read(folder)
        key = next(iter(intent.measure(rec)))
        spec = intent.create(rec, {key: intent.measure(rec)[key]}, [])
        (folder / "intent.json").write_text(json.dumps(spec), encoding="utf-8")
        fourth = studio_projects.describe(folder)
        self.assertNotEqual(fourth.get("intent_sha"), rebuilt.get("intent_sha"))
