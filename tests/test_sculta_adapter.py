"""Unit and conditional live tests for the upgraded Sculta 3D adapter."""

from __future__ import annotations

import argparse
import io
import json
import struct
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from workshop import adapters, core, rollout, stack
from workshop.adapters import sculta
from workshop.app import scad_runtime
from workshop.parts import catalog, design


def _make_box_stl(
    sx: float = 10.0,
    sy: float = 20.0,
    sz: float = 5.0,
    *,
    drop_last: bool = False,
    flip_first: bool = False,
) -> bytes:
    """Build an exact binary STL for a centered-XY, Z=[0..sz] axis-aligned box."""
    x0, x1 = -sx / 2.0, sx / 2.0
    y0, y1 = -sy / 2.0, sy / 2.0
    z0, z1 = 0.0, sz
    v = [
        (x0, y0, z0),
        (x1, y0, z0),
        (x1, y1, z0),
        (x0, y1, z0),
        (x0, y0, z1),
        (x1, y0, z1),
        (x1, y1, z1),
        (x0, y1, z1),
    ]
    tris = [
        # Bottom (-Z)
        (v[0], v[2], v[1]),
        (v[0], v[3], v[2]),
        # Top (+Z)
        (v[4], v[5], v[6]),
        (v[4], v[6], v[7]),
        # Front (-Y)
        (v[0], v[1], v[5]),
        (v[0], v[5], v[4]),
        # Back (+Y)
        (v[3], v[6], v[2]),
        (v[3], v[7], v[6]),
        # Left (-X)
        (v[0], v[4], v[7]),
        (v[0], v[7], v[3]),
        # Right (+X)
        (v[1], v[2], v[6]),
        (v[1], v[6], v[5]),
    ]
    if flip_first:
        a, b, c = tris[0]
        tris[0] = (a, c, b)
    if drop_last:
        tris = tris[:-1]
    buf = bytearray(80)
    buf += struct.pack("<I", len(tris))
    for a, b, c in tris:
        buf += struct.pack("<3f", 0.0, 0.0, 0.0)
        buf += struct.pack("<9f", *a, *b, *c)
        buf += struct.pack("<H", 0)
    return bytes(buf)


def _make_layout(part: str) -> design.Layout:
    printer = catalog.profile(catalog.DEFAULT_PROFILE)
    hw = catalog.lookup("M4")
    data = {
        "name": f"test_{part}",
        "kind": "part",
        "units": "mm",
        "part": part,
        "hardware": hw.id,
        "fit": "normal",
        "bore_tolerance_mm": 0.1,
        "dimensions": design.defaults(hw)[part],
    }
    return design.layout(data, printer)


def _parse_stack_cli(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="cad")
    sub = parser.add_subparsers(dest="command", required=True)
    stack.register(sub)
    return parser.parse_args(argv)


class ScultaAdapterTests(unittest.TestCase):
    def test_layout_to_pipe_all_families_use_exact_extrude2d(self) -> None:
        for part in ("plate", "spacer", "flange", "standoff", "coupon"):
            with self.subTest(part=part):
                layout = _make_layout(part)
                src = sculta.layout_to_pipe(layout)
                self.assertTrue(src.startswith(f"{part} = extrude2d(["), src[:80])
                self.assertIn(f", 0, {sculta._fmt_num(layout.height)}, holes=[", src)
                self.assertNotIn("cut(", src)
                # One closed loop per bore, inside the holes list.
                holes_part = src.split("holes=", 1)[1]
                self.assertEqual(holes_part.count("[("), len(layout.holes))
                sculta.validate_source(src.encode("utf-8"))

        hexagon = sculta.layout_to_pipe(_make_layout("standoff")).split("holes=")[0]
        self.assertEqual(hexagon.count("("), 1 + 6)  # extrude2d( + six vertices

        coarse = sculta.layout_to_pipe(_make_layout("spacer"), chord_mm=0.05)
        fine = sculta.layout_to_pipe(_make_layout("spacer"), chord_mm=0.002)
        self.assertLess(len(coarse), len(fine))
        for bad in (0.0, -1.0, 2.0, float("nan"), True):
            with self.assertRaises(ValueError):
                sculta.layout_to_pipe(_make_layout("spacer"), chord_mm=bad)

    def test_arc_segments_respect_inspection_tolerance(self) -> None:
        import math as _m

        for radius in (1.6, 2.25, 10.0, 40.0):
            n = sculta._arc_segments(radius, 2 * _m.pi, sculta.DEFAULT_CHORD_MM)
            gap = 2 * _m.pi / n
            # inspection.mesh requires diameter * (1 - cos(gap / 2)) <= 0.01 mm
            self.assertLessEqual(2 * radius * (1 - _m.cos(gap / 2)), 0.01)

    def test_export_pipe_mocked_formats_and_validation(self) -> None:
        fake_cli = Path("C:/fake/sculta.exe")
        box_stl = _make_box_stl(10.0, 20.0, 5.0)
        valid_step = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"

        def _fake_run(cmd, **_kwargs):
            out_path = Path(cmd[cmd.index("--out") + 1])
            ext = out_path.suffix.lower()
            if ext == ".stl":
                out_path.write_bytes(box_stl)
            elif ext in (".step", ".stp"):
                out_path.write_bytes(valid_step)
            elif ext == ".3mf":
                with zipfile.ZipFile(out_path, "w") as zf:
                    zf.writestr("3D/3dmodel.model", "<model/>")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with (
                patch.object(sculta, "find_cli", return_value=fake_cli),
                patch.object(sculta.subprocess, "run", side_effect=_fake_run),
            ):
                stl_out = root / "part.stl"
                res_stl = sculta.export_pipe(b"box(10, 20, 5, z0=0)", stl_out)
                self.assertEqual(res_stl["format"], "stl")
                self.assertEqual(res_stl["triangles"], 12)
                self.assertTrue(stl_out.is_file())

                res_compile = sculta.compile_pipe(b"box(10, 20, 5, z0=0)", root / "c.stl")
                self.assertEqual(
                    set(res_compile.keys()),
                    {"backend", "elapsed_ms", "triangles", "file"},
                )

                step_out = root / "part.step"
                res_step = sculta.export_pipe(b"box(10, 20, 5, z0=0)", step_out)
                self.assertEqual(res_step["format"], "step")
                self.assertNotIn("triangles", res_step)
                self.assertTrue(step_out.is_file())

                tmf_out = root / "part.3mf"
                res_3mf = sculta.export_pipe(b"box(10, 20, 5, z0=0)", tmf_out)
                self.assertEqual(res_3mf["format"], "3mf")
                self.assertTrue(tmf_out.is_file())

                with self.assertRaisesRegex(ValueError, "Unsupported Sculta export format"):
                    sculta.export_pipe(b"box(10, 20, 5, z0=0)", root / "part.obj")

                with self.assertRaisesRegex(ValueError, "requires a '.stl'"):
                    sculta.compile_pipe(b"box(10, 20, 5, z0=0)", root / "part.step")

            # Malformed STEP rejected without writing target
            bad_step_out = root / "bad.step"
            def _bad_step(cmd, **_kwargs):
                Path(cmd[cmd.index("--out") + 1]).write_bytes(b"not a step file")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with (
                patch.object(sculta, "find_cli", return_value=fake_cli),
                patch.object(sculta.subprocess, "run", side_effect=_bad_step),
            ):
                with self.assertRaisesRegex(ValueError, "ISO-10303-21"):
                    sculta.export_pipe(b"box(10, 20, 5, z0=0)", bad_step_out)
            self.assertFalse(bad_step_out.exists())

            # Malformed 3MF rejected without writing target
            bad_3mf_out = root / "bad.3mf"
            def _bad_3mf(cmd, **_kwargs):
                with zipfile.ZipFile(cmd[cmd.index("--out") + 1], "w") as zf:
                    zf.writestr("other.xml", "<ok/>")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with (
                patch.object(sculta, "find_cli", return_value=fake_cli),
                patch.object(sculta.subprocess, "run", side_effect=_bad_3mf),
            ):
                with self.assertRaisesRegex(ValueError, "3D/3dmodel.model"):
                    sculta.export_pipe(b"box(10, 20, 5, z0=0)", bad_3mf_out)
            self.assertFalse(bad_3mf_out.exists())

    def test_inspect_stl_bytes_watertight_broken_and_truncated(self) -> None:
        good = sculta.inspect_stl_bytes(_make_box_stl(10.0, 20.0, 5.0))
        self.assertEqual(good["triangles"], 12)
        self.assertEqual(good["bbox_mm"], [10.0, 20.0, 5.0])
        self.assertAlmostEqual(good["volume_mm3"], 1000.0, places=3)
        self.assertEqual(good["open_edges"], 0)
        self.assertEqual(good["non_manifold_edges"], 0)
        self.assertTrue(good["watertight"])

        open_mesh = sculta.inspect_stl_bytes(_make_box_stl(10.0, 20.0, 5.0, drop_last=True))
        self.assertFalse(open_mesh["watertight"])
        self.assertGreater(open_mesh["open_edges"], 0)

        flipped = sculta.inspect_stl_bytes(_make_box_stl(10.0, 20.0, 5.0, flip_first=True))
        self.assertFalse(flipped["watertight"])
        self.assertGreater(flipped["non_manifold_edges"], 0)

        with self.assertRaisesRegex(ValueError, "truncated"):
            sculta.inspect_stl_bytes(b"short")

    def test_compare_mesh_outputs_analytical_incumbent_and_failures(self) -> None:
        box = _make_box_stl(94.0, 50.0, 5.0)
        expected_box = (94.0, 50.0, 5.0)
        expected_vol = 94.0 * 50.0 * 5.0

        analytical_ok = adapters.compare_mesh_outputs(None, box, expected_box, expected_vol)
        self.assertTrue(analytical_ok["passed"])
        self.assertEqual(analytical_ok["comparison_basis"], "analytical_vs_candidate")
        self.assertIsNone(analytical_ok["incumbent_mesh"])
        self.assertEqual(analytical_ok["max_bbox_delta_mm"], 0.0)
        self.assertEqual(analytical_ok["volume_delta_pct"], 0.0)

        inc_ok = adapters.compare_mesh_outputs(box, box, expected_box, expected_vol)
        self.assertTrue(inc_ok["passed"])
        self.assertEqual(inc_ok["comparison_basis"], "incumbent_vs_candidate")
        self.assertIsNotNone(inc_ok["incumbent_mesh"])

        wrong_bbox = _make_box_stl(94.5, 50.0, 5.0)
        bbox_fail = adapters.compare_mesh_outputs(box, wrong_bbox, expected_box, expected_vol)
        self.assertFalse(bbox_fail["passed"])
        self.assertIn("bbox delta", bbox_fail["error"])

        wrong_vol = _make_box_stl(94.0, 50.0, 5.0)
        vol_fail = adapters.compare_mesh_outputs(None, wrong_vol, expected_box, expected_vol * 0.9)
        self.assertFalse(vol_fail["passed"])
        self.assertIn("volume delta", vol_fail["error"])

    def test_prove_mesh_compiler_mocked_with_and_without_incumbent(self) -> None:
        plate_stl = _make_box_stl(*sculta.SYNTHETIC_PLATE_BBOX_MM)

        def _fake_compile(_src: bytes, out_stl: Path, **_kw):
            out_stl.write_bytes(plate_stl)
            return {"backend": "sculta", "elapsed_ms": 18.2, "triangles": 12, "file": out_stl.name}

        with (
            patch.object(sculta, "compile_pipe", side_effect=_fake_compile),
            patch.object(scad_runtime, "compile_parts", return_value={"plate": plate_stl}),
        ):
            out = adapters.prove_mesh_compiler("sculta")
        self.assertEqual(out["slot"], "mesh_compiler")
        self.assertEqual(out["incumbent_id"], "openscad")
        self.assertEqual(out["backend_id"], "sculta")
        self.assertEqual(out["case_name"], sculta.SYNTHETIC_PLATE_NAME)
        self.assertEqual(out["comparison_basis"], "incumbent_vs_candidate")
        self.assertIsNotNone(out["incumbent_ms"])
        self.assertEqual(out["candidate_ms"], 18.2)
        # Bbox matches 94x50x5; volume of unholed box matches incumbent unholed box
        self.assertTrue(out["passed"])

        with (
            patch.object(sculta, "compile_pipe", side_effect=_fake_compile),
            patch.object(scad_runtime, "compile_parts", side_effect=ValueError("unavailable")),
        ):
            out_no_inc = adapters.prove_mesh_compiler("sculta")
        self.assertEqual(out_no_inc["comparison_basis"], "analytical_vs_candidate")
        self.assertIsNone(out_no_inc["incumbent_ms"])
        # Unholed box volume differs from holed synthetic plate analytical volume by >0.25%
        self.assertFalse(out_no_inc["passed"])

        with self.assertRaisesRegex(ValueError, "Unsupported mesh_compiler adapter"):
            adapters.prove_mesh_compiler("openscad")

    def test_cli_rollout_prove_mesh_compiler_mocked(self) -> None:
        mock_proof = {
            "slot": "mesh_compiler",
            "incumbent_id": "openscad",
            "backend_id": "sculta",
            "case_name": sculta.SYNTHETIC_PLATE_NAME,
            "incumbent_ms": 120.5,
            "candidate_ms": 22.1,
            "passed": True,
            "max_bbox_delta_mm": 0.0,
            "volume_delta_pct": 0.012,
            "comparison_basis": "incumbent_vs_candidate",
            "error": "",
        }
        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve()
            buf = io.StringIO()
            with (
                patch.object(core, "data_root", return_value=home),
                patch.object(adapters, "prove_mesh_compiler", return_value=mock_proof),
                redirect_stdout(buf),
            ):
                rc = stack.run(
                    _parse_stack_cli(
                        ["stack", "rollout", "prove", "mesh_compiler", "--backend", "sculta", "--json"]
                    )
                )
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["slot"], "mesh_compiler")
            self.assertEqual(payload["incumbent_id"], "openscad")
            self.assertEqual(payload["backend_id"], "sculta")
            self.assertTrue(payload["passed"])
            self.assertEqual(payload["comparison_basis"], "incumbent_vs_candidate")
            self.assertEqual(payload["rollout"]["proof_summary"]["passes"], 1)

            state = rollout.get_slot(home, "mesh_compiler", "openscad")
            self.assertEqual(state["proof_summary"]["passes"], 1)

    def test_openscad_bundle_exists_checks_both_cache_roots(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_home = Path(td)
            with (
                patch.object(Path, "home", return_value=fake_home),
                patch.object(subprocess, "run", side_effect=AssertionError("no subprocess")),
            ):
                self.assertFalse(stack._openscad_bundle_exists())
                alt = fake_home / ".cache" / "cad-workshop" / "openscad-2021.01-amd64" / "runtime"
                alt.mkdir(parents=True)
                self.assertTrue(stack._openscad_bundle_exists())

    @unittest.skipUnless(sculta.find_cli() is not None, "Sculta CLI not installed")
    def test_live_sculta_exports_stl_step_and_3mf(self) -> None:
        src = sculta.SYNTHETIC_PLATE_PIPE.encode("utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stl_path = root / "plate.stl"
            step_path = root / "plate.step"
            tmf_path = root / "plate.3mf"

            res_stl = sculta.export_pipe(src, stl_path)
            res_step = sculta.export_pipe(src, step_path)
            res_3mf = sculta.export_pipe(src, tmf_path)

            self.assertGreater(res_stl["triangles"], 0)
            info = sculta.inspect_stl_bytes(stl_path.read_bytes())
            self.assertTrue(info["watertight"])
            bbox_err = max(
                abs(a - b) for a, b in zip(info["bbox_mm"], sculta.SYNTHETIC_PLATE_BBOX_MM)
            )
            self.assertLessEqual(bbox_err, 0.001)
            vol_delta_pct = (
                abs(info["volume_mm3"] - sculta.SYNTHETIC_PLATE_VOLUME_MM3)
                / sculta.SYNTHETIC_PLATE_VOLUME_MM3
                * 100.0
            )
            self.assertLessEqual(vol_delta_pct, 0.25)

            self.assertGreater(res_step["bytes"], 0)
            step_text = step_path.read_text(encoding="utf-8")
            self.assertIn("ISO-10303-21;", step_text)
            self.assertIn("END-ISO-10303-21;", step_text)

            self.assertGreater(res_3mf["bytes"], 0)
            with zipfile.ZipFile(tmf_path, "r") as zf:
                self.assertIn("3D/3dmodel.model", zf.namelist())
                self.assertGreater(zf.getinfo("3D/3dmodel.model").file_size, 0)

    @unittest.skipUnless(sculta.find_cli() is not None, "Sculta CLI not installed")
    def test_live_all_part_families_pass_workshop_mesh_inspection(self) -> None:
        from workshop.parts import inspection

        for part in ("spacer", "standoff", "plate", "flange", "coupon"):
            with self.subTest(part=part):
                layout = _make_layout(part)
                with tempfile.TemporaryDirectory() as td:
                    out = Path(td) / "print.stl"
                    sculta.compile_pipe(sculta.layout_to_pipe(layout).encode("utf-8"), out)
                    info = sculta.inspect_stl_bytes(out.read_bytes())
                    self.assertTrue(info["watertight"])
                    vol_pct = abs(info["volume_mm3"] - layout.volume) / layout.volume * 100.0
                    # Inscribed facets at the 0.004 mm chord sit within 0.1% of exact volume.
                    self.assertLessEqual(vol_pct, 0.1)
                    checks = inspection.mesh(inspection.triangles_stl(out), layout)
                    self.assertEqual(checks["edge_pairing"], "passed")
                    self.assertEqual(checks["verified_bores"], len(layout.holes))

    @unittest.skipUnless(sculta.find_cli() is not None, "Sculta CLI not installed")
    def test_live_enclosure_pipe_template_compiles_with_filled_values(self) -> None:
        from workshop.app import enclosure

        config = {
            enclosure.PIPE_TEMPLATE: {
                "lid": "lid = extrude2d([(0, 0), (60, 0), (60, 10), (0, 10)], 0, @lid_mm@, holes=[])\nlid\n"
            }
        }
        with patch.object(enclosure.edit_plan, "check", return_value=1.0):
            parts = enclosure._compile_sculta(config, {"lid_mm": 4}, ["lid"])
        info = sculta.inspect_stl_bytes(parts["lid"])
        self.assertTrue(info["watertight"])
        self.assertEqual([round(v, 6) for v in info["bbox_mm"]], [60.0, 10.0, 4.0])


if __name__ == "__main__":
    unittest.main()
