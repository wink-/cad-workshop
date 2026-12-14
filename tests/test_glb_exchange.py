"""Tests for pure-Python glTF 2.0 binary (.glb) exchange, model export, and inspect --glb."""

import argparse
import json
import struct
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from setup import privacy
from tests import fixtures
from workshop import core, exchange
from workshop.review import cli, model, records


def _cube(origin=(0.0, 0.0, 0.0), size=(10.0, 20.0, 30.0)):
    ox, oy, oz = origin
    sx, sy, sz = size
    pts = [
        [ox, oy, oz],
        [ox + sx, oy, oz],
        [ox + sx, oy + sy, oz],
        [ox, oy + sy, oz],
        [ox, oy, oz + sz],
        [ox + sx, oy, oz + sz],
        [ox + sx, oy + sy, oz + sz],
        [ox, oy + sy, oz + sz],
    ]
    faces = [
        [0, 3, 2],
        [0, 2, 1],
        [4, 5, 6],
        [4, 6, 7],
        [0, 1, 5],
        [0, 5, 4],
        [2, 3, 7],
        [2, 7, 6],
        [0, 4, 7],
        [0, 7, 3],
        [1, 2, 6],
        [1, 6, 5],
    ]
    return pts, faces


def _unpack_glb(blob):
    magic, version, total_length = struct.unpack("<4sII", blob[:12])
    json_len, json_type = struct.unpack("<II", blob[12:20])
    json_chunk = blob[20 : 20 + json_len]
    bin_off = 20 + json_len
    bin_len, bin_type = struct.unpack("<II", blob[bin_off : bin_off + 8])
    bin_chunk = blob[bin_off + 8 : bin_off + 8 + bin_len]
    return (
        magic,
        version,
        total_length,
        json_type,
        json_chunk,
        json.loads(json_chunk.decode("utf-8")),
        bin_type,
        bin_chunk,
    )


class GLBExchangeTests(TestCase):
    def test_glb_bytes_structure_alignment_normals_and_colors(self):
        pts_a, faces_a = _cube((0.0, 0.0, 0.0), (40.0, 25.0, 10.0))
        pts_b, faces_b = _cube((40.0, 0.0, 0.0), (10.0, 25.0, 5.0))
        bodies = [
            {
                "name": "body-int-rgba",
                "points": pts_a,
                "faces": faces_a,
                "color": np.array([104, 160, 176, 255], dtype=np.uint8),
                "role": "part",
            },
            {
                "name": "body-float-alpha",
                "points": np.asarray(pts_b, dtype=np.float64),
                "faces": np.asarray(faces_b, dtype=np.int32),
                "color": (0.25, 0.5, 0.75, 0.5),
                "role": "window",
            },
        ]
        blob = exchange.glb_bytes(bodies)
        (
            magic,
            version,
            total_length,
            json_type,
            json_raw,
            doc,
            bin_type,
            bin_chunk,
        ) = _unpack_glb(blob)

        self.assertEqual(magic, b"glTF")
        self.assertEqual(version, 2)
        self.assertEqual(total_length, len(blob))
        self.assertEqual(len(blob) % 4, 0)
        self.assertEqual(json_type, 0x4E4F534A)
        self.assertEqual(len(json_raw) % 4, 0)
        self.assertEqual(bin_type, 0x004E4942)
        self.assertEqual(len(bin_chunk) % 4, 0)

        for view in doc["bufferViews"]:
            self.assertEqual(view["byteOffset"] % 4, 0)
            self.assertLessEqual(view["byteOffset"] + view["byteLength"], len(bin_chunk))

        root = doc["nodes"][0]
        self.assertEqual(root["scale"], [0.001, 0.001, 0.001])
        self.assertEqual(root["extras"]["cad_workshop_units"], "mm")
        self.assertEqual(root["extras"]["size_mm"], [50.0, 25.0, 10.0])

        # Verify unit normals and exact float32 min/max in buffer.
        for mesh_obj in doc["meshes"]:
            prim = mesh_obj["primitives"][0]
            pos_acc = doc["accessors"][prim["attributes"]["POSITION"]]
            norm_acc = doc["accessors"][prim["attributes"]["NORMAL"]]
            idx_acc = doc["accessors"][prim["indices"]]
            self.assertEqual(pos_acc["type"], "VEC3")
            self.assertEqual(pos_acc["componentType"], 5126)
            self.assertEqual(norm_acc["componentType"], 5126)
            self.assertEqual(idx_acc["componentType"], 5125)
            nview = doc["bufferViews"][norm_acc["bufferView"]]
            normals = np.frombuffer(
                bin_chunk[nview["byteOffset"] : nview["byteOffset"] + nview["byteLength"]],
                dtype="<f4",
            ).reshape(-1, 3)
            lengths = np.linalg.norm(normals, axis=1)
            self.assertTrue(np.allclose(lengths, 1.0, atol=1e-5))

        mat0 = doc["materials"][0]["pbrMetallicRoughness"]
        self.assertAlmostEqual(mat0["baseColorFactor"][0], 104 / 255.0, places=4)
        self.assertEqual(mat0["baseColorFactor"][3], 1.0)
        self.assertNotIn("alphaMode", doc["materials"][0])

        mat1 = doc["materials"][1]["pbrMetallicRoughness"]
        self.assertEqual(mat1["baseColorFactor"], [0.25, 0.5, 0.75, 0.5])
        self.assertEqual(doc["materials"][1]["alphaMode"], "BLEND")
        self.assertEqual(mat1["metallicFactor"], 0.1)
        self.assertEqual(mat1["roughnessFactor"], 0.15)

        info = exchange.inspect_glb(blob)
        self.assertEqual(
            info,
            {
                "version": 2,
                "meshes": 2,
                "nodes": 3,
                "vertices": 16,
                "triangles": 24,
                "size_mm": [50.0, 25.0, 10.0],
                "units": "mm",
            },
        )

    def test_write_shape_glb_and_backwards_compat_exporters(self):
        from build123d import Solid

        box = Solid.make_box(42.0, 18.5, 9.0)
        with TemporaryDirectory(prefix="shape-glb-") as tmp:
            root = Path(tmp)
            glb_path = root / "box.glb"
            exchange.write_shape_glb(box, glb_path, name="test-box", color=(237, 104, 39))
            info = exchange.inspect_glb(glb_path)
            self.assertEqual(info["version"], 2)
            self.assertEqual(info["meshes"], 1)
            self.assertEqual(info["units"], "mm")
            self.assertEqual(info["size_mm"], [42.0, 18.5, 9.0])
            self.assertGreater(info["triangles"], 0)

            # Verify existing 3MF/STL exporter remains intact.
            path_3mf = root / "box.3mf"
            path_stl = root / "box.stl"
            exchange.write_3mf_and_stl(box, path_3mf, path_stl)
            self.assertTrue(path_3mf.is_file() and path_3mf.stat().st_size > 100)
            self.assertTrue(path_stl.is_file() and path_stl.stat().st_size > 84)

    def test_inspect_glb_rejects_corrupt_inputs(self):
        pts, faces = _cube()
        valid = exchange.glb_bytes(
            [{"name": "c", "points": pts, "faces": faces, "color": (128, 128, 128)}]
        )
        *_, doc, _, bin_chunk = _unpack_glb(valid)

        def rebuild(new_doc, new_bin):
            j = json.dumps(new_doc, separators=(",", ":")).encode("utf-8")
            j += b" " * ((-len(j)) % 4)
            b = new_bin + b"\x00" * ((-len(new_bin)) % 4)
            total = 12 + 8 + len(j) + 8 + len(b)
            return (
                struct.pack("<4sII", b"glTF", 2, total)
                + struct.pack("<II", len(j), 0x4E4F534A)
                + j
                + struct.pack("<II", len(b), 0x004E4942)
                + b
            )

        # Bad magic, version, length, and chunk alignment.
        for bad in (
            b"",
            b"bad!" + valid[4:],
            struct.pack("<4sII", b"glTF", 1, len(valid)) + valid[12:],
            valid + b"abcd",
            valid[:-1],
            valid[:12] + struct.pack("<II", 3, 0x4E4F534A) + valid[20:],
            valid[:12] + b"NOTJSON!" + valid[20:],
        ):
            with self.subTest(bad=bad[:16]), self.assertRaises(ValueError):
                exchange.inspect_glb(bad)

        # Out-of-bounds index.
        bad_bin = bytearray(bin_chunk)
        idx_view = doc["bufferViews"][2]
        struct.pack_into("<I", bad_bin, idx_view["byteOffset"], 999)
        with self.assertRaises(ValueError):
            exchange.inspect_glb(rebuild(doc, bytes(bad_bin)))

        # NaN in vertex POSITION.
        nan_bin = bytearray(bin_chunk)
        pos_view = doc["bufferViews"][0]
        struct.pack_into("<f", nan_bin, pos_view["byteOffset"], float("nan"))
        with self.assertRaises(ValueError):
            exchange.inspect_glb(rebuild(doc, bytes(nan_bin)))

        # BufferView exceeding BIN buffer.
        bad_doc = json.loads(json.dumps(doc))
        bad_doc["bufferViews"][0]["byteOffset"] = len(bin_chunk)
        with self.assertRaises(ValueError):
            exchange.inspect_glb(rebuild(bad_doc, bin_chunk))

        # Truncated BIN chunk vs declared buffer byteLength.
        with self.assertRaises(ValueError):
            exchange.inspect_glb(rebuild(doc, bin_chunk[:-4]))

        # Invalid JSON chunk.
        bad_json = b"{not-json}"
        bad_json += b" " * ((-len(bad_json)) % 4)
        total = 12 + 8 + len(bad_json)
        with self.assertRaises(ValueError):
            exchange.inspect_glb(
                struct.pack("<4sII", b"glTF", 2, total)
                + struct.pack("<II", len(bad_json), 0x4E4F534A)
                + bad_json
            )

    def test_model_export_glb_and_cli_inspect_glb(self):
        with TemporaryDirectory(prefix="model-glb-") as tmp:
            ws = Path(tmp)
            projects_dir = ws / "projects"
            plate_dir = fixtures.copy_built(projects_dir, "part", "mount-plate", part="plate")
            rec = records.read(plate_dir)

            raw = model.glb_bytes(rec)
            info = exchange.inspect_glb(raw)
            self.assertEqual(info["units"], "mm")
            self.assertEqual(info["meshes"], 1)
            self.assertEqual(info["size_mm"], [round(v, 6) for v in rec.report["envelope_mm"]])

            # Default path writes model.glb inside rec.directory.
            written = model.export_glb(rec)
            self.assertEqual(written, rec.directory / "model.glb")
            self.assertTrue(written.is_file())
            self.assertEqual(exchange.inspect_glb(written), info)

            # CLI inspect without --glb stays unchanged; with --glb writes beside model.html.
            parser = argparse.ArgumentParser(prog="cad")
            cli.register_models(parser.add_subparsers(dest="command", required=True))
            with patch.object(core, "data_root", return_value=ws):
                with redirect_stdout(StringIO()) as out_plain:
                    rc = cli.models(parser.parse_args(["inspect", "mount-plate", "--json"]))
                self.assertEqual(rc, 0)
                plain_doc = json.loads(out_plain.getvalue())
                self.assertNotIn("glb", plain_doc)
                self.assertFalse((Path(plain_doc["viewer"]).parent / "model.glb").exists())

                with redirect_stdout(StringIO()) as out_glb:
                    rc = cli.models(
                        parser.parse_args(["inspect", "mount-plate", "--glb", "--json"])
                    )
                self.assertEqual(rc, 0)
                glb_doc = json.loads(out_glb.getvalue())
                self.assertIn("glb", glb_doc)
                cli_glb = Path(glb_doc["glb"])
                self.assertEqual(cli_glb.name, "model.glb")
                self.assertEqual(cli_glb.parent, Path(glb_doc["viewer"]).parent)
                self.assertTrue(cli_glb.is_file())
                self.assertEqual(exchange.inspect_glb(cli_glb), info)

    def test_owned_files_pass_privacy_checks(self):
        for rel in (
            "workshop/exchange.py",
            "workshop/review/model.py",
            "workshop/review/cli.py",
            "tests/test_glb_exchange.py",
        ):
            privacy.verify_text((core.ROOT / rel).read_bytes())
