"""Unit tests for the sub-part and revision mesh cache."""

from __future__ import annotations

import gzip
import json
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workshop.app import cache
from workshop.cabinet import solids as cabinet_solids


def _sample_local_mesh(scale: float = 1.0) -> dict:
    return {
        "points": [
            [0.0, 0.0, 0.0],
            [scale, 0.0, 0.0],
            [scale, scale, 0.0],
            [0.0, scale, 0.0],
        ],
        "faces": [[0, 1, 2], [0, 2, 3]],
        "edges": [[0, 1], [1, 2], [2, 3], [3, 0]],
    }


def _signed_volume(points: list[list[float]], faces: list[list[int]]) -> float:
    total = 0.0
    for i0, i1, i2 in faces:
        ax, ay, az = points[i0]
        bx, by, bz = points[i1]
        cx, cy, cz = points[i2]
        total += (
            ax * (by * cz - bz * cy)
            - ay * (bx * cz - bz * cx)
            + az * (bx * cy - by * cx)
        ) / 6.0
    return total


class PreviewCacheTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_engine_fingerprint_and_part_key(self):
        self.assertIsInstance(cache.ENGINE_FINGERPRINT, str)
        self.assertIn("schema=1", cache.ENGINE_FINGERPRINT)
        self.assertIn("cad-workshop=", cache.ENGINE_FINGERPRINT)
        self.assertIn("build123d=", cache.ENGINE_FINGERPRINT)
        self.assertIn("cadquery-ocp=", cache.ENGINE_FINGERPRINT)

        k1 = cache.part_key("cabinet", {"size": [100, 200, 18], "holes": [{"x": 5, "y": 10}]})
        k2 = cache.part_key("cabinet", {"holes": [{"y": 10, "x": 5}], "size": [100, 200, 18]})
        self.assertEqual(k1, k2)
        self.assertEqual(len(k1), 64)
        self.assertEqual(k1, k1.lower())
        self.assertRegex(k1, r"^[0-9a-f]{64}$")

        k3 = cache.part_key("wood", {"holes": [{"y": 10, "x": 5}], "size": [100, 200, 18]})
        self.assertNotEqual(k1, k3)

        with patch.object(cache, "ENGINE_FINGERPRINT", "schema=2|test"):
            k4 = cache.part_key("cabinet", {"size": [100, 200, 18], "holes": [{"x": 5, "y": 10}]})
        self.assertNotEqual(k1, k4)

        for bad_key in ("", ".", "..", "../escape", "sub/key", r"sub\key"):
            with self.assertRaises(ValueError):
                cache.get_part_mesh(bad_key)
            with self.assertRaises(ValueError):
                cache.put_part_mesh(bad_key, _sample_local_mesh())

    def test_part_lru_eviction_and_deep_copy_isolation(self):
        src = _sample_local_mesh(10.0)
        cache.put_part_mesh("k-0", src)
        src["points"][0][0] = 999.0
        src["faces"].append([0, 1, 3])

        got = cache.get_part_mesh("k-0")
        self.assertIsNotNone(got)
        self.assertEqual(got["points"][0][0], 0.0)
        self.assertEqual(len(got["faces"]), 2)
        got["points"][1][0] = -123.0
        self.assertEqual(cache.get_part_mesh("k-0")["points"][1][0], 10.0)

        cache.clear()
        for idx in range(cache.PART_MEMORY_LIMIT):
            cache.put_part_mesh(f"part-{idx}", _sample_local_mesh(float(idx + 1)))
        self.assertEqual(cache.stats()["part_entries"], cache.PART_MEMORY_LIMIT)

        # Refresh part-0 so part-1 becomes the least-recently-used entry.
        self.assertIsNotNone(cache.get_part_mesh("part-0"))
        cache.put_part_mesh("part-overflow", _sample_local_mesh(999.0))

        self.assertEqual(cache.stats()["part_entries"], cache.PART_MEMORY_LIMIT)
        self.assertIsNotNone(cache.get_part_mesh("part-0"))
        self.assertIsNone(cache.get_part_mesh("part-1"))
        self.assertIsNotNone(cache.get_part_mesh("part-overflow"))

    def test_revision_lru_eviction_and_isolation(self):
        meshes = [
            cache.analytical_box_mesh(
                (10, 20, 30),
                (1, 2, 3),
                id="p1",
                detail="p1 detail",
                role="gable",
                color=[0.5, 0.5, 0.5],
                offset=[1.0, 2.0, 3.0],
            )
        ]
        cache.put_revision_mesh("rev-a", False, meshes)
        meshes[0]["points"][0][0] = 777.0
        meshes[0]["color"][0] = 0.0

        self.assertIsNone(cache.get_revision_mesh("rev-a", framing=True))
        loaded = cache.get_revision_mesh("rev-a", framing=False)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded[0]["points"][0][0], 1.0)
        self.assertEqual(loaded[0]["color"], [0.5, 0.5, 0.5])
        loaded[0]["offset"][0] = 999.0
        self.assertEqual(cache.get_revision_mesh("rev-a", framing=False)[0]["offset"], [1.0, 2.0, 3.0])

        cache.clear()
        for idx in range(cache.REVISION_MEMORY_LIMIT):
            cache.put_revision_mesh(f"rev-{idx}", False, [_sample_local_mesh(float(idx))])
        self.assertIsNotNone(cache.get_revision_mesh("rev-0", False))
        cache.put_revision_mesh("rev-overflow", False, [_sample_local_mesh(100.0)])

        s = cache.stats()
        self.assertEqual(s["rev_entries"], cache.REVISION_MEMORY_LIMIT)
        self.assertIsNotNone(cache.get_revision_mesh("rev-0", False))
        self.assertIsNone(cache.get_revision_mesh("rev-1", False))
        self.assertEqual(s["hits"], s["part_hits"] + s["rev_hits"])
        self.assertEqual(s["misses"], s["part_misses"] + s["rev_misses"])

    def test_translate_mesh_invariance_and_meta(self):
        local = _sample_local_mesh(25.0)
        color = [0.2, 0.4, 0.6]
        offset = [1.5, -2.5, 3.0]
        m1 = cache.translate_mesh(
            local,
            (100.0, -20.0, 5.25),
            id="panel-a",
            detail="panel-a detail",
            role="joist",
            color=color,
            offset=offset,
        )
        m2 = cache.translate_mesh(local, (-10.0, 0.0, 0.0), id="panel-b")

        self.assertEqual(
            m1["points"],
            [
                [100.0, -20.0, 5.25],
                [125.0, -20.0, 5.25],
                [125.0, 5.0, 5.25],
                [100.0, 5.0, 5.25],
            ],
        )
        self.assertEqual(
            m2["points"],
            [
                [-10.0, 0.0, 0.0],
                [15.0, 0.0, 0.0],
                [15.0, 25.0, 0.0],
                [-10.0, 25.0, 0.0],
            ],
        )
        self.assertEqual(m1["faces"], local["faces"])
        self.assertEqual(m1["edges"], local["edges"])
        self.assertEqual(m1["id"], "panel-a")
        self.assertEqual(m1["role"], "joist")
        self.assertEqual(m1["color"], [0.2, 0.4, 0.6])
        self.assertEqual(m1["offset"], [1.5, -2.5, 3.0])

        color[0] = 0.99
        m1["faces"][0][0] = 99
        self.assertEqual(m1["color"][0], 0.2)
        self.assertEqual(local["faces"][0][0], 0)

    def test_analytical_box_mesh_bounds_and_topology(self):
        box = cache.analytical_box_mesh(
            (120.0, 45.5, 18.0),
            (10.0, -5.5, 2.0),
            id="shelf",
            role="gable",
            detail="shelf detail",
            offset=[0.0, 0.0, 0.0],
        )
        self.assertEqual(len(box["points"]), 8)
        self.assertEqual(len(box["faces"]), 12)
        self.assertEqual(len(box["edges"]), 12)
        self.assertEqual([tuple(f) for f in box["faces"]], list(cabinet_solids._BOX_FACES))
        self.assertEqual([tuple(e) for e in box["edges"]], list(cabinet_solids._BOX_EDGES))

        xs = [p[0] for p in box["points"]]
        ys = [p[1] for p in box["points"]]
        zs = [p[2] for p in box["points"]]
        self.assertEqual((min(xs), max(xs)), (10.0, 130.0))
        self.assertEqual((min(ys), max(ys)), (-5.5, 40.0))
        self.assertEqual((min(zs), max(zs)), (2.0, 20.0))
        self.assertAlmostEqual(_signed_volume(box["points"], box["faces"]), 120.0 * 45.5 * 18.0)

        for tri in box["faces"]:
            self.assertTrue(all(0 <= idx < 8 for idx in tri))
        for edge in box["edges"]:
            self.assertEqual(len(edge), 2)
            self.assertTrue(all(0 <= idx < 8 for idx in edge))
        self.assertEqual(box["id"], "shelf")
        self.assertEqual(box["role"], "gable")

    def test_disk_persistence_corrupted_recovery_and_pruning(self):
        with TemporaryDirectory(prefix="cache test ") as tmp:
            cache_dir = Path(tmp) / "cache"
            key = cache.part_key("cabinet", {"size": [100, 50, 18]})
            mesh = _sample_local_mesh(50.0)
            cache.put_part_mesh(key, mesh, cache_dir=cache_dir)

            gz_path = cache_dir / "parts" / f"{key}.json.gz"
            self.assertTrue(gz_path.is_file())

            cache.clear()
            loaded = cache.get_part_mesh(key, cache_dir=cache_dir)
            self.assertEqual(loaded, mesh)
            self.assertEqual(cache.stats()["part_hits"], 1)
            self.assertEqual(cache.stats()["part_entries"], 1)

            # Corrupt gzip payload -> miss + recovery on subsequent put.
            cache.clear()
            gz_path.write_bytes(b"not-valid-gzip")
            self.assertIsNone(cache.get_part_mesh(key, cache_dir=cache_dir))
            self.assertEqual(cache.stats()["part_misses"], 1)
            self.assertFalse(gz_path.exists())

            # Valid gzip with wrong JSON structure -> miss.
            gz_path.write_bytes(gzip.compress(json.dumps({"points": [1, 2], "faces": []}).encode("utf-8")))
            self.assertIsNone(cache.get_part_mesh(key, cache_dir=cache_dir))
            self.assertEqual(cache.stats()["part_misses"], 2)

            # Re-populate recovers cleanly.
            cache.put_part_mesh(key, mesh, cache_dir=cache_dir)
            cache.clear()
            self.assertEqual(cache.get_part_mesh(key, cache_dir=cache_dir), mesh)

            # Entry-count pruning (> 256 files).
            parts_dir = cache_dir / "parts"
            for item in parts_dir.glob("*.json.gz"):
                item.unlink()
            cache.clear()
            base_ns = 1_700_000_000_000_000_000
            for idx in range(260):
                k = f"entry-{idx:04d}"
                cache.put_part_mesh(k, mesh, cache_dir=cache_dir)
                p = parts_dir / f"{k}.json.gz"
                if p.exists():
                    os.utime(p, ns=(base_ns + idx * 1_000_000, base_ns + idx * 1_000_000))
            # Final put triggers pruning with deterministic mtimes.
            cache.put_part_mesh("entry-final", mesh, cache_dir=cache_dir)
            remaining = {p.name for p in parts_dir.glob("*.json.gz")}
            self.assertLessEqual(len(remaining), cache.PART_DISK_LIMIT)
            self.assertIn("entry-final.json.gz", remaining)
            self.assertNotIn("entry-0000.json.gz", remaining)

            # Byte-size pruning (> PART_DISK_BYTES).
            for item in parts_dir.glob("*.json.gz"):
                item.unlink()
            big_mesh = {
                "points": [[float(i), 0.0, 0.0] for i in range(100)],
                "faces": [[0, 1, 2]],
                "edges": [[0, 1]],
            }
            with patch.object(cache, "PART_DISK_BYTES", 300):
                cache.put_part_mesh("old-big", big_mesh, cache_dir=cache_dir)
                old_p = parts_dir / "old-big.json.gz"
                os.utime(old_p, ns=(base_ns, base_ns))
                cache.put_part_mesh("new-big", big_mesh, cache_dir=cache_dir)
                new_p = parts_dir / "new-big.json.gz"
                self.assertTrue(new_p.exists())
                self.assertFalse(old_p.exists())

    def test_hardlink_and_symlink_rejection(self):
        with TemporaryDirectory(prefix="cache link ") as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            cache_dir = root / "cache"
            parts_dir = cache_dir / "parts"
            parts_dir.mkdir(parents=True)

            # Hardlink rejection (works without symlink privileges on all platforms).
            secret = outside / "secret.json.gz"
            secret.write_bytes(gzip.compress(json.dumps(_sample_local_mesh()).encode("utf-8")))
            linked_file = parts_dir / "hardlink-key.json.gz"
            os.link(secret, linked_file)
            with self.assertRaises(ValueError):
                cache.get_part_mesh("hardlink-key", cache_dir=cache_dir)
            with self.assertRaises(ValueError):
                cache.put_part_mesh("hardlink-key", _sample_local_mesh(), cache_dir=cache_dir)
            linked_file.unlink()

            # Symlink rejection for file, parts dir, and cache_dir.
            sym_file = parts_dir / "sym-key.json.gz"
            try:
                sym_file.symlink_to(secret)
            except OSError:
                self.skipTest("Creating symlinks is unavailable in this environment")
            with self.assertRaises(ValueError):
                cache.get_part_mesh("sym-key", cache_dir=cache_dir)
            with self.assertRaises(ValueError):
                cache.put_part_mesh("sym-key", _sample_local_mesh(), cache_dir=cache_dir)
            sym_file.unlink()

            sym_cache = root / "sym-cache"
            sym_cache.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                cache.put_part_mesh("k1", _sample_local_mesh(), cache_dir=sym_cache)
            with self.assertRaises(ValueError):
                cache.get_part_mesh("k1", cache_dir=sym_cache)

            sym_parts_parent = root / "sym-parts-parent"
            sym_parts_parent.mkdir()
            (sym_parts_parent / "parts").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                cache.put_part_mesh("k1", _sample_local_mesh(), cache_dir=sym_parts_parent)
            with self.assertRaises(ValueError):
                cache.get_part_mesh("k1", cache_dir=sym_parts_parent)

    def test_multithreaded_access(self):
        errors: list[BaseException] = []
        with TemporaryDirectory(prefix="cache mt ") as tmp:
            cache_dir = Path(tmp) / "cache"
            barrier = threading.Barrier(8)

            def worker(tid: int) -> None:
                try:
                    barrier.wait(timeout=5)
                    for step in range(40):
                        idx = (tid * 7 + step) % 20
                        k = cache.part_key("wood", {"idx": idx})
                        local = _sample_local_mesh(float(idx + 1))
                        cache.put_part_mesh(k, local, cache_dir=cache_dir)
                        got = cache.get_part_mesh(k, cache_dir=cache_dir)
                        if got is not None:
                            translated = cache.translate_mesh(
                                got, (float(tid), float(step), 0.0), id=f"p-{idx}"
                            )
                            self.assertEqual(len(translated["points"]), 4)
                        box = cache.analytical_box_mesh((10, 20, 30), (tid, step, 0), id=f"b-{idx}")
                        cache.put_revision_mesh(f"rev-{idx}", step % 2 == 0, [box])
                        rev = cache.get_revision_mesh(f"rev-{idx}", step % 2 == 0)
                        if rev is not None:
                            self.assertEqual(len(rev), 1)
                        _ = cache.stats()
                except BaseException as exc:  # pragma: no cover - captured for assertion
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=15)

        self.assertEqual(errors, [])
        self.assertGreater(cache.stats()["hits"], 0)
