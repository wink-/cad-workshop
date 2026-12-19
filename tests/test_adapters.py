"""Unit and conditional live integration tests for neutral-exchange adapters."""

from __future__ import annotations

import os
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from workshop import adapters
from workshop.adapters import sculta, solidcraft
from workshop.parts import catalog, design, geometry, inspection


def _make_layout(part: str, hardware: str = "M4"):
    hw = catalog.lookup(hardware)
    profile = catalog.profile("generic-pla")
    data = {
        "name": f"test-{part}",
        "kind": "part",
        "units": "mm",
        "part": part,
        "hardware": hardware,
        "fit": "normal",
        "bore_tolerance_mm": 0.1,
        "dimensions": design.defaults(hw)[part],
    }
    nominal = design.layout(data, profile)
    return nominal, nominal.printable(profile)


def _fixture_export(nominal, printable):
    """Have a simulated CLI emit actual geometry with the requested dimensions."""
    def fake_run(cmd, **kwargs):
        layout = printable if Path(cmd[2]).stem == "printable" else nominal
        with TemporaryDirectory() as tmp:
            geometry.export(Path(tmp), layout, layout)
            for idx, token in enumerate(cmd):
                if token == "--out":
                    dest = Path(cmd[idx + 1])
                    src = "model.step" if dest.suffix == ".step" else "print.stl"
                    dest.write_bytes((Path(tmp) / src).read_bytes())
        return subprocess.CompletedProcess(cmd, 0, "", "")
    return fake_run


def _write_unit_cube_stl(path: Path) -> None:
    """Write a watertight outward-wound 12-triangle binary STL cube [0,1]^3."""
    verts = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [1.0, 1.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
            [1.0, 0.0, 1.0],
            [1.0, 1.0, 1.0],
            [0.0, 1.0, 1.0],
        ],
        dtype=np.float32,
    )
    faces = [
        (0, 2, 1), (0, 3, 2),  # -Z
        (4, 5, 6), (4, 6, 7),  # +Z
        (0, 1, 5), (0, 5, 4),  # -Y
        (2, 3, 7), (2, 7, 6),  # +Y
        (0, 4, 7), (0, 7, 3),  # -X
        (1, 2, 6), (1, 6, 5),  # +X
    ]
    dtype = np.dtype(
        [("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("attribute", "<u2")]
    )
    records = np.zeros(len(faces), dtype=dtype)
    for idx, (a, b, c) in enumerate(faces):
        tri = verts[[a, b, c]]
        n = np.cross(tri[1] - tri[0], tri[2] - tri[0])
        length = float(np.linalg.norm(n))
        records["normal"][idx] = n / length if length > 0 else 0.0
        records["vertices"][idx] = tri
    with Path(path).open("wb") as stream:
        stream.write(b"Unit cube STL".ljust(80, b"\0"))
        stream.write(pack("<I", len(faces)))
        records.tofile(stream)


class TestAdapterRegistry(unittest.TestCase):
    def test_list_adapters_zero_subprocesses(self):
        with (
            patch.object(subprocess, "run", side_effect=AssertionError("subprocess.run called")),
            patch.object(subprocess, "Popen", side_effect=AssertionError("subprocess.Popen called")),
            patch.object(
                subprocess,
                "check_output",
                side_effect=AssertionError("subprocess.check_output called"),
            ),
        ):
            all_adapters = adapters.list_adapters()
            brep_adapters = adapters.list_adapters("brep_kernel")
            mesh_adapters = adapters.list_adapters("mesh_compiler")

        self.assertEqual(
            {item["id"] for item in all_adapters},
            {"build123d", "solidcraft", "openscad", "sculta"},
        )
        for item in all_adapters:
            self.assertEqual(
                set(item.keys()),
                {"id", "name", "slot", "role", "available", "detail", "description"},
            )
            self.assertIn(item["available"], (True, False, None))
            self.assertTrue(item["detail"])

        self.assertEqual([a["id"] for a in brep_adapters], ["build123d", "solidcraft"])
        self.assertEqual([a["id"] for a in mesh_adapters], ["openscad", "sculta"])

        b123d = adapters.get_adapter("brep_kernel", "build123d")
        self.assertEqual(b123d["role"], "incumbent")
        self.assertTrue(b123d["available"])

        self.assertEqual(
            adapters.SLOT_INCUMBENTS,
            {"assembly": "solidcraft", "brep_kernel": "build123d", "mesh_compiler": "openscad"},
        )
        self.assertEqual(adapters.get_adapter("assembly", "solidcraft")["role"], "incumbent")
        self.assertFalse(adapters.is_candidate("assembly", "solidcraft"))
        self.assertTrue(adapters.is_candidate("brep_kernel", "solidcraft"))

    def test_openscad_under_wsl_is_unverified_until_probed(self):
        with TemporaryDirectory() as tmp:
            system_root = Path(tmp)
            (system_root / "System32").mkdir()
            (system_root / "System32" / "wsl.exe").write_bytes(b"stub")
            with (
                patch("workshop.stack._openscad_bundle_exists", return_value=False),
                patch.object(adapters.sys, "platform", "win32"),
                patch.dict(os.environ, {"SystemRoot": str(system_root)}),
                patch.object(subprocess, "run", side_effect=AssertionError("passive must not spawn")),
            ):
                passive = adapters.get_adapter("mesh_compiler", "openscad")
                self.assertIsNone(passive["available"])
                self.assertIn("--probe", passive["detail"])
            with (
                patch("workshop.stack._openscad_bundle_exists", return_value=False),
                patch.object(adapters.sys, "platform", "win32"),
                patch.dict(os.environ, {"SystemRoot": str(system_root)}),
                patch("workshop.app.scad_runtime.status", return_value={"ready": True}) as status,
            ):
                probed = adapters.list_adapters("mesh_compiler", probe=True)
                self.assertTrue(next(a for a in probed if a["id"] == "openscad")["available"])
                status.assert_called_once()
            with (
                patch("workshop.stack._openscad_bundle_exists", return_value=False),
                patch.object(adapters.sys, "platform", "linux"),
            ):
                self.assertFalse(adapters.get_adapter("mesh_compiler", "openscad")["available"])

    def test_probe_requires_a_working_matching_cli(self):
        for slot, module, ident in (
            ("mesh_compiler", sculta, "sculta"),
            ("brep_kernel", solidcraft, "solidcraft-cli"),
        ):
            with (
                self.subTest(slot=slot),
                patch.object(module, "find_cli", return_value=Path("candidate.exe")),
                patch.object(adapters, "_openscad_available", return_value=False),
                patch.object(subprocess, "run") as run,
            ):
                self.assertTrue(adapters.list_adapters(slot)[1]["available"])
                run.assert_not_called()
                for returncode, output, available in (
                    (0, ident + " 1.2.3\n", True),
                    (0, "another_tool 1.2.3", False),
                    (1, ident + " 1.2.3", False),
                    (0, "/private/project/trial.txt", False),
                ):
                    run.return_value = subprocess.CompletedProcess([], returncode, output, "")
                    status = adapters.list_adapters(slot, probe=True)[1]
                    self.assertIs(status["available"], available)
                    self.assertNotIn("private", status["detail"])
                    self.assertEqual(run.call_args.args[0][-1], "--version")
                    self.assertGreater(run.call_args.kwargs["timeout"], 0)
                run.side_effect = subprocess.TimeoutExpired([], 10)
                self.assertFalse(adapters.list_adapters(slot, probe=True)[1]["available"])

    def test_sculta_script_probe_requires_node(self):
        with (
            patch.object(sculta, "find_cli", return_value=Path("sculta.mjs")),
            patch.object(adapters, "_openscad_available", return_value=False),
            patch.object(sculta.shutil, "which", return_value=None),
            patch.object(subprocess, "run") as run,
        ):
            status = adapters.list_adapters("mesh_compiler", probe=True)[1]
            self.assertFalse(status["available"])
            self.assertIn("Node.js", status["detail"])
            run.assert_not_called()

    def test_get_adapter_unknown_raises(self):
        with self.assertRaises(ValueError):
            adapters.get_adapter("brep_kernel", "nonexistent")
        with self.assertRaises(ValueError):
            adapters.get_adapter("unknown_slot", "build123d")

    def test_export_part_unknown_backend_raises(self):
        nominal, printable = _make_layout("spacer")
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                adapters.export_part_with_adapter("bogus", Path(tmp), nominal, printable)


class TestSolidCraftSpecsAndExport(unittest.TestCase):
    def test_layout_to_commands_spacer(self):
        nominal, _ = _make_layout("spacer")
        spec = solidcraft.layout_to_commands(nominal)
        cmds = spec["commands"]
        self.assertEqual(len(cmds), 2)
        self.assertEqual(cmds[0]["command"], "solid.cylinder")
        self.assertEqual(cmds[0]["params"]["operation"], "new")
        self.assertEqual(cmds[0]["params"]["body_name"], "Part")
        self.assertAlmostEqual(cmds[0]["params"]["radius"], nominal.width / 2.0)
        self.assertAlmostEqual(cmds[0]["params"]["height"], nominal.height)
        self.assertEqual(cmds[0]["params"]["base"], [0.0, 0.0, 0.0])

        self.assertEqual(cmds[1]["command"], "solid.cylinder")
        self.assertEqual(cmds[1]["params"]["operation"], "cut")
        self.assertAlmostEqual(cmds[1]["params"]["radius"], nominal.holes[0].diameter / 2.0)
        self.assertAlmostEqual(cmds[1]["params"]["height"], nominal.height + 2.0)
        self.assertEqual(cmds[1]["params"]["base"], [0.0, 0.0, -1.0])

    def test_layout_to_commands_flange(self):
        nominal, _ = _make_layout("flange")
        spec = solidcraft.layout_to_commands(nominal)
        cmds = spec["commands"]
        self.assertEqual(len(cmds), 1 + len(nominal.holes))
        self.assertEqual(cmds[0]["command"], "solid.cylinder")
        self.assertEqual(cmds[0]["params"]["operation"], "new")
        for idx, hole in enumerate(nominal.holes, start=1):
            self.assertEqual(cmds[idx]["command"], "solid.cylinder")
            self.assertEqual(cmds[idx]["params"]["operation"], "cut")
            self.assertAlmostEqual(cmds[idx]["params"]["base"][0], hole.x)
            self.assertAlmostEqual(cmds[idx]["params"]["base"][1], hole.y)
            self.assertAlmostEqual(cmds[idx]["params"]["base"][2], -1.0)
            self.assertAlmostEqual(cmds[idx]["params"]["radius"], hole.diameter / 2.0)

    def test_layout_to_commands_plate_with_fillet(self):
        nominal, _ = _make_layout("plate")
        spec = solidcraft.layout_to_commands(nominal)
        cmds = spec["commands"]
        self.assertEqual(len(cmds), 2 + len(nominal.holes))
        self.assertEqual(cmds[0]["command"], "solid.box")
        self.assertEqual(cmds[0]["params"]["body_name"], "Part")
        self.assertEqual(
            cmds[0]["params"]["corner"],
            [-nominal.width / 2.0, -nominal.depth / 2.0, 0.0],
        )
        self.assertEqual(cmds[1]["command"], "solid.fillet")
        self.assertEqual(len(cmds[1]["params"]["edges"]), 4)
        self.assertAlmostEqual(cmds[1]["params"]["radius"], nominal.dims["corner_mm"])

    def test_layout_to_commands_standoff_polygon(self):
        nominal, _ = _make_layout("standoff")
        spec = solidcraft.layout_to_commands(nominal)
        cmds = spec["commands"]
        self.assertEqual(len(nominal.polygon), 6)
        self.assertEqual(len(nominal.holes), 1)
        self.assertEqual(len(cmds), 3 + len(nominal.holes))
        self.assertEqual(cmds[0]["command"], "sketch.create")
        self.assertEqual(cmds[0]["params"], {"plane": "XY", "name": "Profile"})
        self.assertEqual(cmds[1]["command"], "sketch.line")
        self.assertTrue(cmds[1]["params"]["closed"])
        self.assertEqual(len(cmds[1]["params"]["points"]), 6)
        self.assertEqual(cmds[2]["command"], "solid.extrude")
        self.assertAlmostEqual(cmds[2]["params"]["distance"], nominal.height)
        self.assertEqual(cmds[2]["params"]["operation"], "new")
        self.assertEqual(cmds[2]["params"]["body_name"], "Part")
        self.assertEqual(cmds[3]["command"], "solid.cylinder")
        self.assertEqual(cmds[3]["params"]["operation"], "cut")
        self.assertAlmostEqual(cmds[3]["params"]["radius"], nominal.holes[0].diameter / 2.0)
        self.assertEqual(cmds[3]["params"]["targets"], ["Part"])

    def test_layout_to_commands_coupon_polygon(self):
        nominal, _ = _make_layout("coupon")
        spec = solidcraft.layout_to_commands(nominal)
        cmds = spec["commands"]
        self.assertEqual(len(nominal.polygon), 5)
        self.assertEqual(len(nominal.holes), 5)
        self.assertEqual(len(cmds), 3 + len(nominal.holes))
        self.assertEqual(cmds[0]["command"], "sketch.create")
        self.assertEqual(cmds[0]["params"], {"plane": "XY", "name": "Profile"})
        self.assertEqual(cmds[1]["command"], "sketch.line")
        self.assertTrue(cmds[1]["params"]["closed"])
        self.assertEqual(len(cmds[1]["params"]["points"]), 5)
        self.assertEqual(cmds[2]["command"], "solid.extrude")
        self.assertAlmostEqual(cmds[2]["params"]["distance"], nominal.height)
        self.assertEqual(cmds[2]["params"]["operation"], "new")
        self.assertEqual(cmds[2]["params"]["body_name"], "Part")
        for idx, hole in enumerate(nominal.holes, start=3):
            self.assertEqual(cmds[idx]["command"], "solid.cylinder")
            self.assertEqual(cmds[idx]["params"]["operation"], "cut")
            self.assertAlmostEqual(cmds[idx]["params"]["base"][0], hole.x)
            self.assertAlmostEqual(cmds[idx]["params"]["base"][1], hole.y)
            self.assertAlmostEqual(cmds[idx]["params"]["base"][2], -1.0)
            self.assertAlmostEqual(cmds[idx]["params"]["radius"], hole.diameter / 2.0)
            self.assertEqual(cmds[idx]["params"]["targets"], ["Part"])

    def test_mocked_export_and_3mf_normalization(self):
        nominal, printable = _make_layout("spacer")
        self.assertEqual(nominal, printable)
        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_cli = tmp_path / "solidcraft-cli.exe"
            fake_cli.write_bytes(b"stub")
            out_dir = tmp_path / "out"

            fake_run = _fixture_export(nominal, printable)

            with (
                patch.object(solidcraft, "find_cli", return_value=fake_cli),
                patch.object(subprocess, "run", side_effect=fake_run) as run_mock,
            ):
                info = solidcraft.export_part(out_dir, nominal, printable, mesh="native", timeout_s=0.75)

            self.assertEqual(run_mock.call_count, 1)
            cmd = run_mock.call_args.args[0]
            self.assertEqual(cmd.count("--out"), 2)
            self.assertEqual(cmd[cmd.index("--param-check") + 1], "strict")
            self.assertEqual(run_mock.call_args.kwargs["timeout"], 0.75)
            self.assertIn("--chord", cmd)
            self.assertIn("compact", cmd)
            self.assertEqual(info["backend"], "solidcraft")
            self.assertEqual(info["mesh"], "native")
            self.assertEqual(info["files"], ["model.step", "print.3mf", "print.stl"])
            self.assertTrue((out_dir / "model.step").is_file())
            self.assertTrue((out_dir / "print.stl").is_file())
            self.assertTrue((out_dir / "print.3mf").is_file())

            tris_3mf = inspection.triangles_3mf(out_dir / "print.3mf")
            tris_stl = inspection.triangles_stl(out_dir / "print.stl")
            self.assertEqual(tris_3mf.shape, tris_stl.shape)
            self.assertGreater(len(tris_stl), 12)
            np.testing.assert_allclose(tris_3mf, tris_stl, atol=1e-5)

    def test_export_part_single_vs_dual_invocation(self):
        nominal, same_printable = _make_layout("spacer")
        compensated = replace(catalog.profile("generic-pla"), hole_correction_mm=0.2)
        diff_printable = nominal.printable(compensated)
        self.assertEqual(nominal, same_printable)
        self.assertNotEqual(nominal, diff_printable)

        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_cli = tmp_path / "solidcraft-cli.exe"
            fake_cli.write_bytes(b"stub")

            fake_run = _fixture_export(nominal, diff_printable)

            with (
                patch.object(solidcraft, "find_cli", return_value=fake_cli),
                patch.object(subprocess, "run", side_effect=fake_run) as run_mock,
            ):
                solidcraft.export_part(tmp_path / "same", nominal, same_printable, mesh="native")
                self.assertEqual(run_mock.call_count, 1)
                single_cmd = run_mock.call_args.args[0]
                self.assertEqual(single_cmd.count("--out"), 2)
                self.assertIn("--chord", single_cmd)

            with (
                patch.object(solidcraft, "find_cli", return_value=fake_cli),
                patch.object(subprocess, "run", side_effect=fake_run) as run_mock,
            ):
                solidcraft.export_part(tmp_path / "diff", nominal, diff_printable, mesh="native")
                self.assertEqual(run_mock.call_count, 2)
                step_cmd = run_mock.call_args_list[0].args[0]
                stl_cmd = run_mock.call_args_list[1].args[0]
                self.assertEqual(step_cmd.count("--out"), 1)
                self.assertTrue(step_cmd[step_cmd.index("--out") + 1].endswith(".step"))
                self.assertEqual(stl_cmd.count("--out"), 1)
                self.assertTrue(stl_cmd[stl_cmd.index("--out") + 1].endswith(".stl"))
                self.assertIn("--chord", stl_cmd)

    def test_neutral_mesh_mode_exports_step_only_and_tessellates(self):
        nominal, same_printable = _make_layout("spacer")
        compensated = replace(catalog.profile("generic-pla"), hole_correction_mm=0.2)
        diff_printable = nominal.printable(compensated)

        with TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_cli = tmp_path / "solidcraft-cli.exe"
            fake_cli.write_bytes(b"stub")
            meshed_from = []

            fake_run = _fixture_export(nominal, diff_printable)
            tessellate = solidcraft._tessellate_step

            def fake_tessellate(step_path, path_3mf, path_stl):
                meshed_from.append(Path(step_path).name)
                tessellate(step_path, path_3mf, path_stl)

            for label, printable, calls, mesh_name in (
                ("same", same_printable, 1, "model.step"),
                ("diff", diff_printable, 2, "printable.step"),
            ):
                with (
                    patch.object(solidcraft, "find_cli", return_value=fake_cli),
                    patch.object(solidcraft, "_tessellate_step", side_effect=fake_tessellate),
                    patch.object(subprocess, "run", side_effect=fake_run) as run_mock,
                ):
                    info = solidcraft.export_part(tmp_path / label, nominal, printable)
                self.assertEqual(info["mesh"], "neutral")
                self.assertEqual(run_mock.call_count, calls)
                for call in run_mock.call_args_list:
                    cmd = call.args[0]
                    self.assertEqual(cmd.count("--out"), 1)
                    self.assertTrue(cmd[cmd.index("--out") + 1].endswith(".step"))
                    self.assertNotIn("--chord", cmd)
                self.assertEqual(meshed_from[-1], mesh_name)
                for name in ("model.step", "print.stl", "print.3mf"):
                    self.assertTrue((tmp_path / label / name).is_file())

        with self.assertRaises(ValueError):
            solidcraft.export_part(Path("."), nominal, same_printable, mesh="bogus")

    def test_wrong_geometry_keeps_prior_exports(self):
        nominal, printable = _make_layout("spacer")
        wrong, _ = _make_layout("plate")
        with (
            TemporaryDirectory() as tmp,
            patch.object(solidcraft, "find_cli", return_value=Path("test.exe")),
            patch.object(subprocess, "run", side_effect=_fixture_export(wrong, wrong)),
        ):
            root = Path(tmp)
            geometry.export(root, nominal, printable)
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            for mode in solidcraft.MESH_MODES:
                with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "bounds"):
                    solidcraft.export_part(root, nominal, printable, mesh=mode)
                self.assertEqual(before, {p.name: p.read_bytes() for p in root.iterdir()})

    def test_partial_replacement_restores_existing_files(self):
        replace_file = Path.replace
        with TemporaryDirectory() as tmp:
            target = Path(tmp)
            stage = target / "stage"
            stage.mkdir()
            files = ["model.step", "print.3mf", "print.stl"]
            for name in files:
                (stage / name).write_bytes(b"new")
            (target / files[0]).write_bytes(b"previous")

            def fail_last(src, dest):
                if src == stage / files[-1]:
                    raise PermissionError("sharing violation")
                return replace_file(src, dest)

            with patch.object(Path, "replace", fail_last), self.assertRaises(PermissionError):
                solidcraft._publish_outputs(stage, target, files)
            self.assertEqual((target / files[0]).read_bytes(), b"previous")
            self.assertFalse((target / files[1]).exists())

    def test_find_cli_env_override_rejects_missing_and_symlink(self):
        with TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist.exe"
            with patch.dict(os.environ, {solidcraft.ENV_CLI: str(missing)}, clear=False):
                self.assertIsNone(solidcraft.find_cli())

    def test_sanitize_error_redacts_home(self):
        home = str(Path.home())
        msg = solidcraft.sanitize_error(f"failed reading {home}\\secret\\file.json")
        self.assertNotIn(home, msg)
        self.assertIn("<home>", msg)
        self.assertNotIn("secret", msg)
        for example in (
            r"C:\CAD Trials\secret folder\item.step", "/mnt/shared CAD/secret file.stl",
            r"\\share\drawings\secret folder", "/tmp/trial/secret.3mf",
        ):
            message = solidcraft.sanitize_error(f"bad file {example}\nInvalid bore")
            self.assertEqual(message, "bad file <path> Invalid bore")


class TestComparePartOutputs(unittest.TestCase):
    def test_compare_pass_and_mismatch(self):
        nominal, printable = _make_layout("spacer")
        other_nom, other_prt = _make_layout("flange")
        with TemporaryDirectory() as tmp:
            inc_dir = Path(tmp) / "inc"
            cand_ok = Path(tmp) / "cand_ok"
            cand_bad = Path(tmp) / "cand_bad"
            inc_dir.mkdir()
            cand_ok.mkdir()
            cand_bad.mkdir()

            geometry.export(inc_dir, nominal, printable)
            geometry.export(cand_ok, nominal, printable)
            geometry.export(cand_bad, other_nom, other_prt)

            ok_result = adapters.compare_part_outputs(inc_dir, cand_ok, nominal, printable)
            self.assertTrue(ok_result["passed"], ok_result["error"])
            self.assertEqual(ok_result["error"], "")
            self.assertEqual(ok_result["max_bbox_delta_mm"], 0.0)
            self.assertEqual(ok_result["volume_delta_pct"], 0.0)
            self.assertIn("step", ok_result["incumbent_checks"])
            self.assertIn("step", ok_result["candidate_checks"])

            bad_result = adapters.compare_part_outputs(inc_dir, cand_bad, nominal, printable)
            self.assertFalse(bad_result["passed"])
            self.assertTrue(bad_result["error"])
            self.assertIsNotNone(bad_result["max_bbox_delta_mm"])
            self.assertGreater(bad_result["max_bbox_delta_mm"], 0.1)


class TestScultaGuards(unittest.TestCase):
    def test_validate_source_accepts_valid_pipe(self):
        text = sculta.validate_source(b"box(10, 10, 10)\n")
        self.assertIn("box(10, 10, 10)", text)

    def test_validate_source_rejects_empty(self):
        with self.assertRaises(ValueError):
            sculta.validate_source(b"")

    def test_validate_source_rejects_oversized(self):
        with self.assertRaises(ValueError):
            sculta.validate_source(b"a" * (sculta.MAX_SOURCE_BYTES + 1))

    def test_validate_source_rejects_nul_byte(self):
        with self.assertRaises(ValueError):
            sculta.validate_source(b"box(1,1,1)\x00")

    def test_validate_source_rejects_unsafe_directives(self):
        for payload in (
            b'import("secret.stl")',
            b'include ("other.sculta")',
            b'read("file.txt")',
            b'IMPORT("UPPER.stl")',
        ):
            with self.assertRaises(ValueError, msg=repr(payload)):
                sculta.validate_source(payload)

    def test_compile_pipe_rejects_bad_source_before_cli(self):
        with TemporaryDirectory() as tmp:
            with patch.object(sculta, "find_cli", side_effect=AssertionError("should not probe")):
                with self.assertRaises(ValueError):
                    sculta.compile_pipe(b'import("x")', Path(tmp) / "out.stl")

    def test_validate_binary_stl_checks_header_and_length(self):
        with TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.stl"
            _write_unit_cube_stl(good)
            self.assertEqual(sculta.validate_binary_stl(good), 12)

            short = Path(tmp) / "short.stl"
            short.write_bytes(b"too short")
            with self.assertRaises(ValueError):
                sculta.validate_binary_stl(short)

            bad_len = Path(tmp) / "bad_len.stl"
            bad_len.write_bytes(b"hdr".ljust(80, b"\0") + pack("<I", 5))
            with self.assertRaises(ValueError):
                sculta.validate_binary_stl(bad_len)


@unittest.skipIf(solidcraft.find_cli() is None, "solidcraft-cli not installed")
class TestSolidCraftLive(unittest.TestCase):
    def test_live_export_all_part_families_pass_inspection(self):
        for part in ("spacer", "flange", "plate", "standoff", "coupon"):
            with self.subTest(part=part):
                nominal, printable = _make_layout(part, hardware="M4")
                with TemporaryDirectory() as tmp:
                    inc_dir = Path(tmp) / "inc"
                    cand_dir = Path(tmp) / "cand"
                    inc_dir.mkdir()
                    cand_dir.mkdir()

                    geometry.export(inc_dir, nominal, printable)
                    res = adapters.export_part_with_adapter(
                        "solidcraft", cand_dir, nominal, printable
                    )
                    self.assertEqual(res["backend"], "solidcraft")
                    self.assertEqual(
                        res["files"], ["model.step", "print.3mf", "print.stl"]
                    )
                    checks = inspection.inspect(cand_dir, nominal, printable)
                    self.assertEqual(checks["step"]["solids"], 1)
                    self.assertEqual(checks["3mf"]["edge_pairing"], "passed")
                    self.assertEqual(checks["stl"]["edge_pairing"], "passed")

                    cmp_res = adapters.compare_part_outputs(
                        inc_dir, cand_dir, nominal, printable
                    )
                    self.assertTrue(cmp_res["passed"], cmp_res["error"])
                    # Neutral meshing keeps print files the same density as the incumbent.
                    inc_tris = cmp_res["incumbent_checks"]["stl"]["triangles"]
                    cand_tris = checks["stl"]["triangles"]
                    self.assertLessEqual(cand_tris, inc_tris * 1.5)

    def test_live_native_mesh_mode_passes_inspection(self):
        nominal, printable = _make_layout("plate", hardware="M4")
        with TemporaryDirectory() as tmp:
            cand_dir = Path(tmp)
            res = solidcraft.export_part(cand_dir, nominal, printable, mesh="native")
            self.assertEqual(res["mesh"], "native")
            checks = inspection.inspect(cand_dir, nominal, printable)
            self.assertEqual(checks["stl"]["edge_pairing"], "passed")


if __name__ == "__main__":
    unittest.main()
