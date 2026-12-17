"""Tests for fast geometry-only interactive previews and project mesh caching."""

import copy
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tests import fixtures
from workshop import core, intent, machine
from workshop.app import Session, cache, dimensions, preview, projects
from workshop.review import records


class FastPreviewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="workshop fast-preview tpl ")
        cls.addClassCleanup(tmp.cleanup)
        tpl = Path(tmp.name).resolve() / "projects"
        cls._templates = {
            "part": fixtures.copy_built(tpl, "part", "plate-demo", part="plate"),
            "cabinet": fixtures.copy_built(tpl, "cabinet", "cab-demo"),
            "wood": fixtures.copy_built(tpl, "wood", "wood-demo"),
            "custom": fixtures.copy_built(tpl, "custom", "custom-demo"),
            "building": fixtures.copy_built(tpl, "building", "shed-demo"),
            "plan": fixtures.copy_built(tpl, "plan", "plan-demo", units="in"),
        }

    def setUp(self):
        cache.clear()
        tmp = TemporaryDirectory(prefix="workshop fast-preview ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.session = Session(self.home, machine.defaults(), demo=True)
        self.session.projects.mkdir()

    def _copy_project(self, kind):
        src = self._templates[kind]
        dst = shutil.copytree(src, self.session.projects / src.name)
        return dst, self.session.dispatch({"op": "project", "name": src.name})

    def _ask(self, op, p, **params):
        args = {
            k: p[k]
            for k in ("name", "revision", "sha", "digest", "intent_sha")
            if k in p
        }
        return self.session.dispatch({**args, **params, "op": op})

    def _assert_full_build_parity(self, kind, changes, *, check_mesh_ids=True):
        folder, p = self._copy_project(kind)
        before_toml = (folder / "design.toml").read_bytes()
        before_revs = records.history(folder)

        fast = self._ask("preview", p, changes=changes)
        self.assertTrue(fast["fast_preview"])
        self.assertIsNone(fast["intent"])
        self.assertIsInstance(fast["elapsed_ms"], float)
        self.assertEqual(before_toml, (folder / "design.toml").read_bytes())
        self.assertEqual(records.history(folder), before_revs)

        # Save using the fast-preview token to obtain the authoritative full build.
        saved = self._ask("save", p, changes=changes, preview=fast["preview"])
        self.assertEqual(len(saved["revisions"]), len(before_revs) + 1)
        self.assertEqual(fast["metrics"], saved["metrics"])
        self.assertEqual(fast["findings"], saved["findings"])
        rec = records.read(folder)
        self.assertEqual(fast["preview"], rec.identity()["source_sha256"])

        if kind == "plan":
            self.assertEqual(fast["mesh"], [])
            self.assertEqual(
                fast["drawing"], rec.files["review.svg"].decode("utf-8-sig")
            )
        else:
            self.assertIsNone(fast["drawing"])
            self.assertTrue(fast["mesh"])
            for entry in fast["mesh"]:
                self.assertTrue(entry["points"])
                self.assertTrue(entry["faces"])
            if check_mesh_ids:
                full_mesh = projects.mesh(rec)
                self.assertEqual(
                    [m["id"] for m in fast["mesh"]],
                    [m["id"] for m in full_mesh],
                )
        return folder, p, fast, saved, rec

    def test_parity_part(self):
        self._assert_full_build_parity("part", {"dimensions.width_mm": "90"})

    def test_parity_custom(self):
        self._assert_full_build_parity("custom", {"parameters.width": "96"})

    def test_parity_cabinet(self):
        _, _, fast, _, _ = self._assert_full_build_parity(
            "cabinet", {"width_mm": "860"}, check_mesh_ids=False
        )
        ids = [m["id"] for m in fast["mesh"]]
        self.assertIn("left", ids)
        self.assertIn("right", ids)
        self.assertIn("back", ids)

    def test_parity_wood(self):
        _, _, fast, _, _ = self._assert_full_build_parity(
            "wood", {"width_mm": "3700"}, check_mesh_ids=False
        )
        self.assertTrue(fast["mesh"])

    def test_parity_building(self):
        self._assert_full_build_parity("building", {"building.pitch": "7"})

    def test_parity_plan(self):
        self._assert_full_build_parity("plan", {"doors.D1.width": "34"})

    def test_subpart_and_revision_cache_hits(self):
        # Cabinet width change translates the drilled right panel without rebuilding its local geometry.
        folder, p = self._copy_project("cabinet")
        self._ask("preview", p, changes={"width_mm": "860"})
        s1 = cache.stats()
        self.assertGreater(s1["part_misses"], 0)

        self._ask("preview", p, changes={"width_mm": "900"})
        s2 = cache.stats()
        # Both left and right panels keep identical size & hole layout -> 2 part cache hits.
        self.assertGreaterEqual(s2["part_hits"], s1["part_hits"] + 2)

        # Disk cache survives in-memory clear() on the same workspace.
        cache.clear()
        self.assertTrue((self.home / ".cad" / "cache" / "parts").is_dir())
        self._ask("preview", p, changes={"width_mm": "900"})
        s3 = cache.stats()
        self.assertGreaterEqual(s3["part_hits"], 2)
        self.assertEqual(s3["part_misses"], 0)

        # Revision mesh cache hits and protects against caller mutation.
        rec = records.read(folder)
        m1 = projects.mesh(rec)
        s4 = cache.stats()
        self.assertEqual(s4["rev_misses"], 1)
        m1[0]["points"][0][0] = 999999.0
        m2 = projects.mesh(rec)
        s5 = cache.stats()
        self.assertEqual(s5["rev_hits"], 1)
        self.assertNotEqual(m2[0]["points"][0][0], 999999.0)

    def test_intent_fallback_and_restore(self):
        folder, p = self._copy_project("part")
        rec = records.read(folder)
        intent.create(rec, {"step.x_mm": 80}, [])
        p = self.session.dispatch({"op": "project", "name": p["name"]})

        full = self._ask("preview", p, changes={"dimensions.width_mm": "90"})
        self.assertNotIn("fast_preview", full)
        self.assertIsNotNone(full["intent"])
        self.assertFalse(full["intent"]["ok"])
        self.assertIn("<svg", full["drawing"])

        # Remove intent, fast-preview + save + restore works cleanly.
        (folder / "intent.json").unlink()
        p = self.session.dispatch({"op": "project", "name": p["name"]})
        fast = self._ask("preview", p, changes={"dimensions.width_mm": "90"})
        self.assertTrue(fast["fast_preview"])
        saved = self._ask(
            "save", p, changes={"dimensions.width_mm": "90"}, preview=fast["preview"]
        )
        diff = self._ask("compare", saved, base=p["revision"])["diff"]
        restored = self._ask(
            "restore",
            saved,
            base=p["revision"],
            baseline=diff["before"]["record_sha256"],
        )
        self.assertEqual(restored["metrics"]["envelope_mm"], [80, 50, 5])

    def test_unsupported_kind_fallback(self):
        folder, p = self._copy_project("part")
        rec = records.read(folder)
        fake_before = copy.copy(rec)
        object.__setattr__(fake_before, "data", {**rec.data, "kind": "profile"})
        raw = dimensions.change(
            (folder / "design.toml").read_bytes(), "dimensions.width_mm", "90"
        )
        self.assertIsNone(
            preview.fast_preview(folder, {}, self.session.config, fake_before, raw)
        )

    def test_invalid_edits_and_safe_cache_dir(self):
        _, p_part = self._copy_project("part")
        for key, value in [
            ("dimensions.width_mm", "2"),
            ("dimensions.width_mm", "nan"),
            ("name", "9"),
        ]:
            with self.assertRaises(ValueError):
                self._ask("preview", p_part, changes={key: value})

        _, p_cab = self._copy_project("cabinet")
        with self.assertRaises(ValueError):
            self._ask("preview", p_cab, changes={"height_mm": "20"})

        _, p_wood = self._copy_project("wood")
        with self.assertRaises(ValueError):
            self._ask("preview", p_wood, changes={"width_mm": "10"})

        _, p_custom = self._copy_project("custom")
        with self.assertRaises(ValueError):
            self._ask("preview", p_custom, changes={"parameters.wall": "0.1"})

        _, p_bld = self._copy_project("building")
        with self.assertRaises(ValueError):
            self._ask("preview", p_bld, changes={"building.pitch": "40"})

        _, p_plan = self._copy_project("plan")
        with self.assertRaises(ValueError):
            self._ask("preview", p_plan, changes={"doors.D1.width": "200"})

        # Non-'projects' parent yields cache_dir=None.
        with TemporaryDirectory(prefix="workshop outside ") as outside:
            other = Path(outside).resolve() / "proj"
            other.mkdir()
            self.assertIsNone(projects._safe_cache_dir(other))

        # Symlinked .cad yields cache_dir=None.
        outside_target = self.home / "outside-cad"
        outside_target.mkdir()
        try:
            (self.home / ".cad").symlink_to(outside_target, target_is_directory=True)
        except OSError:
            pass
        else:
            folder = self.session.projects / p_cab["name"]
            self.assertIsNone(projects._safe_cache_dir(folder))
