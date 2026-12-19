"""Tests for KiCad PCB parsing, enclosure generation, IPC-2221 sizing, and CLI."""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import tomllib
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from setup import privacy
from tests import fixtures
from workshop import core, custom, electronics
from workshop.electronics import enclosure, kicad, tools

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PCB = ROOT / "examples/electronics/controller.kicad_pcb"


class KiCadParserTests(TestCase):
    def test_parse_controller_example(self):
        parsed = kicad.parse_pcb(SAMPLE_PCB)
        board = parsed["board"]
        self.assertEqual(board["origin_mm"], [100.0, 100.0])
        self.assertEqual(board["width_mm"], 60.0)
        self.assertEqual(board["depth_mm"], 40.0)
        self.assertEqual(board["thickness_mm"], 1.6)
        self.assertEqual(board["max_component_height_mm"], 6.0)
        self.assertEqual(parsed["footprint_count"], 9)
        self.assertEqual(parsed["net_count"], 5)
        self.assertEqual(len(parsed["source_sha256"]), 64)

        holes = {
            (h["x_rel_mm"], h["y_rel_mm"], h["drill_mm"])
            for h in parsed["mounting_holes"]
        }
        self.assertEqual(
            holes,
            {(4.0, 4.0, 3.2), (56.0, 4.0, 3.2), (4.0, 36.0, 3.2), (56.0, 36.0, 3.2)},
        )

        by_ref = {c["ref"]: c for c in parsed["connectors"]}
        self.assertEqual(set(by_ref), {"J1", "PWR1"})
        self.assertEqual(by_ref["J1"]["edge"], "left")
        self.assertAlmostEqual(by_ref["J1"]["offset_mm"], 20.0)
        self.assertAlmostEqual(by_ref["J1"]["width_mm"], 9.5)
        self.assertAlmostEqual(by_ref["J1"]["height_mm"], 3.5)
        self.assertEqual(by_ref["PWR1"]["edge"], "front")
        self.assertAlmostEqual(by_ref["PWR1"]["offset_mm"], 30.0)
        self.assertAlmostEqual(by_ref["PWR1"]["width_mm"], 8.0)
        self.assertAlmostEqual(by_ref["PWR1"]["height_mm"], 6.0)

    def test_kicad6_gr_line_gr_poly_gr_arc_and_defaults(self):
        with TemporaryDirectory() as tmp:
            pcb = Path(tmp) / "legacy6.kicad_pcb"
            pcb.write_text(
                """(kicad_pcb (version 20211014) (generator pcbnew)
  (gr_line (start 10 20) (end 60 20) (layer Edge.Cuts))
  (gr_line (start 60 20) (end 60 50) (layer Edge.Cuts))
  (gr_line (start 60 50) (end 10 50) (layer Edge.Cuts))
  (gr_line (start 10 50) (end 10 20) (layer Edge.Cuts))
  (footprint "MountingHole:MountingHole_3.2mm_M3" (layer F.Cu) (at 15 45)
    (fp_text reference "MH1" (at 0 0) (layer F.SilkS))
    (fp_text value "M3" (at 0 0) (layer F.Fab))
    (pad "1" thru_hole circle (at 0 0) (size 5 5) (drill 3.2) (layers *.Cu *.Mask))
  )
  (footprint "Connector:RJ45" (layer F.Cu) (at 58 35)
    (fp_text reference "ETH1" (at 0 0) (layer F.SilkS))
    (fp_text value "RJ45" (at 0 0) (layer F.Fab))
  )
  (footprint "Connector:HDMI" (layer B.Cu) (at 35 21 180)
    (fp_text reference "HDMI1" (at 0 0) (layer B.SilkS))
    (fp_text value "HDMI_A" (at 0 0) (layer B.Fab))
  )
)""",
                encoding="utf8",
            )
            parsed = kicad.parse_pcb(pcb)
            self.assertEqual(parsed["board"]["width_mm"], 50.0)
            self.assertEqual(parsed["board"]["depth_mm"], 30.0)
            self.assertEqual(parsed["board"]["thickness_mm"], 1.6)
            self.assertEqual(len(parsed["mounting_holes"]), 1)
            self.assertEqual(parsed["mounting_holes"][0]["x_rel_mm"], 5.0)
            self.assertEqual(parsed["mounting_holes"][0]["y_rel_mm"], 5.0)
            conns = {c["ref"]: c for c in parsed["connectors"]}
            self.assertEqual(conns["ETH1"]["edge"], "right")
            self.assertEqual(conns["ETH1"]["offset_mm"], 15.0)
            self.assertEqual(conns["HDMI1"]["edge"], "back")
            self.assertEqual(conns["HDMI1"]["offset_mm"], 25.0)
            joined = " ".join(parsed["assumptions"])
            self.assertIn("thickness defaulted", joined)
            self.assertIn("ETH1", joined)
            self.assertIn("max_component_height_mm defaulted", joined)

            poly_pcb = Path(tmp) / "poly.kicad_pcb"
            poly_pcb.write_text(
                """(kicad_pcb (version 20240108)
  (gr_poly (pts (xy 0 0) (xy 40 0) (xy 40 25) (xy 0 25)) (layer "Edge.Cuts"))
)""",
                encoding="utf8",
            )
            poly_parsed = kicad.parse_pcb(poly_pcb)
            self.assertEqual(poly_parsed["board"]["width_mm"], 40.0)
            self.assertEqual(poly_parsed["board"]["depth_mm"], 25.0)

            arc_pcb = Path(tmp) / "rounded.kicad_pcb"
            arc_pcb.write_text(
                """(kicad_pcb (version 20240108)
  (gr_line (start 2 0) (end 38 0) (layer "Edge.Cuts"))
  (gr_arc (start 38 0) (mid 39.414 0.586) (end 40 2) (layer "Edge.Cuts"))
  (gr_line (start 40 2) (end 40 20) (layer "Edge.Cuts"))
  (gr_line (start 40 20) (end 0 20) (layer "Edge.Cuts"))
  (gr_line (start 0 20) (end 0 2) (layer "Edge.Cuts"))
  (gr_arc (start 0 2) (mid 0.586 0.586) (end 2 0) (layer "Edge.Cuts"))
)""",
                encoding="utf8",
            )
            arc_parsed = kicad.parse_pcb(arc_pcb)
            self.assertAlmostEqual(arc_parsed["board"]["width_mm"], 40.0, places=2)
            self.assertAlmostEqual(arc_parsed["board"]["depth_mm"], 20.0, places=2)

    def test_reject_linked_board(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            link = root / "link.kicad_pcb"
            target = root / "board.kicad_pcb"
            shutil.copyfile(SAMPLE_PCB, target)
            fixtures.link_path(link, target)
            with self.assertRaisesRegex(ValueError, "Linked|regular file"):
                kicad.parse_pcb(link)
            if not link.is_symlink():
                with patch.object(Path, "is_symlink", return_value=True):
                    with self.assertRaisesRegex(ValueError, "Linked"):
                        kicad.parse_pcb(link)

    def test_safety_and_malformed_rejections(self):
        with self.assertRaisesRegex(ValueError, "depth"):
            kicad.parse_sexpr("(" * 65 + "x" + ")" * 65)
        for bad in ("", "(a", "a)", '(a "unterminated)'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                kicad.parse_sexpr(bad)

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            nul_pcb = root / "null.kicad_pcb"
            nul_pcb.write_bytes(b"(kicad_pcb\x00)")
            with self.assertRaisesRegex(ValueError, "Invalid"):
                kicad.parse_pcb(nul_pcb)

            big_pcb = root / "big.kicad_pcb"
            big_pcb.write_text("(kicad_pcb)", encoding="utf8")
            with (
                patch.object(kicad, "MAX_PCB_BYTES", 5),
                self.assertRaisesRegex(ValueError, "MiB"),
            ):
                kicad.parse_pcb(big_pcb)

            open_outline = root / "open.kicad_pcb"
            open_outline.write_text(
                """(kicad_pcb (version 20240108)
  (gr_line (start 0 0) (end 50 0) (layer "Edge.Cuts"))
  (gr_line (start 50 0) (end 50 40) (layer "Edge.Cuts"))
  (gr_line (start 50 40) (end 0 40) (layer "Edge.Cuts"))
)""",
                encoding="utf8",
            )
            with self.assertRaisesRegex(ValueError, "closed loop"):
                kicad.parse_pcb(open_outline)


class EnclosureGenerationTests(TestCase):
    def test_controller_build_validate_and_example_showcase(self):
        with TemporaryDirectory(prefix="elec enc ") as tmp:
            root = Path(tmp)
            base = root / "projects"
            folder = enclosure.create_enclosure_project(SAMPLE_PCB, "ctrl-box", base=base)
            self.assertTrue((folder / "design.toml").is_file())
            self.assertTrue((folder / "brief.md").is_file())
            with self.assertRaises(FileExistsError):
                enclosure.create_enclosure_project(SAMPLE_PCB, "ctrl-box", base=base)

            dest, report = custom.build(folder)
            self.assertEqual(custom.validate(folder), (dest, report))
            self.assertEqual(report["envelope_mm"], [66.8, 46.8, 18.0])
            self.assertEqual(report["checks"]["step"]["verified_bores"], 4)
            self.assertIn("port-j1", report["features"])
            self.assertIn("port-pwr1", report["features"])
            for fid, feat in report["features"].items():
                if feat["op"] == "add":
                    self.assertGreater(feat["change_mm3"], 0, fid)
                else:
                    self.assertLess(feat["change_mm3"], 0, fid)

            # Reuse the real validated custom build to verify example() HTML generation.
            fake_root = root / "repo"
            fake_root.mkdir()
            (fake_root / "examples/electronics").mkdir(parents=True)
            shutil.copyfile(
                SAMPLE_PCB, fake_root / "examples/electronics/controller.kicad_pcb"
            )
            with (
                patch("workshop.core.ROOT", fake_root),
                patch("workshop.electronics.tools.custom.build", return_value=(dest, report)),
                patch(
                    "workshop.electronics.tools.custom.validate",
                    return_value=(dest, report),
                ),
            ):
                ex = electronics.example()
            self.assertTrue(ex["ok"])
            index_path = Path(ex["file"])
            self.assertTrue(index_path.is_file())
            html = index_path.read_text(encoding="utf8")
            self.assertIn(report["name"], html)
            self.assertIn("60 &times; 40 &times; 1.6 mm", html)
            self.assertNotIn(str(fake_root), html)
            self.assertEqual(ex["enclosure"]["verified_bores"], 4)

    def test_profile_minimums_and_bed_limits(self):
        parsed = {
            "source_sha256": "0" * 64,
            "board": {
                "origin_mm": [0.0, 0.0],
                "width_mm": 50.0,
                "depth_mm": 30.0,
                "thickness_mm": 1.6,
                "max_component_height_mm": 8.0,
            },
            "mounting_holes": [
                {"ref": "H1", "x_rel_mm": 5.0, "y_rel_mm": 5.0, "drill_mm": 4.5}
            ],
            "connectors": [],
            "assumptions": [],
        }
        plan = enclosure.plan_enclosure(
            parsed,
            "thin-test",
            wall_mm=0.5,
            floor_mm=0.4,
            standoff_od_mm=5.0,
            profile="generic-pla",
        )
        self.assertGreaterEqual(plan["parameters"]["wall"], 1.35)
        self.assertGreaterEqual(plan["parameters"]["floor"], 0.8)
        self.assertGreaterEqual(plan["parameters"]["standoff_d"], 4.5 + 2.7)
        data = tomllib.loads(enclosure.render_toml(plan))
        resolved = custom.design.resolve(data)
        self.assertEqual(len(resolved.info["through_bores"]), 1)

        oversized = {
            **parsed,
            "board": {**parsed["board"], "width_mm": 250.0},
        }
        with self.assertRaisesRegex(ValueError, "exceeds usable"):
            enclosure.plan_enclosure(oversized, "too-big")


class ToolsAndCLITests(TestCase):
    def test_ipc2221_trace_math_and_warnings(self):
        res = tools.ipc2221_trace(
            current_a=3.0, copper_oz=1.0, temp_rise_c=10.0, length_mm=40.0
        )
        expected_area = (3.0 / (0.048 * (10.0**0.44))) ** (1.0 / 0.725)
        expected_width_mm = (expected_area / 1.378) * 0.0254
        self.assertAlmostEqual(res["area_mil2"], expected_area, places=4)
        self.assertAlmostEqual(res["min_width_mm"], expected_width_mm, places=4)
        self.assertAlmostEqual(res["thickness_mm"], 1.378 * 0.0254, places=5)
        self.assertEqual(res["final_temp_c"], 35.0)
        self.assertEqual(res["warnings"], [])

        internal = tools.ipc2221_trace(
            current_a=3.0, copper_oz=1.0, temp_rise_c=10.0, internal=True
        )
        self.assertAlmostEqual(
            internal["area_mil2"] / res["area_mil2"], 2.0 ** (1.0 / 0.725), places=4
        )

        extreme = tools.ipc2221_trace(
            current_a=45.0, copper_oz=0.25, temp_rise_c=95.0, ambient_c=30.0
        )
        self.assertGreaterEqual(len(extreme["warnings"]), 3)

    def test_optional_binary_discovery(self):
        with TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "fake-bin"
            fake_exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf8")
            fake_exe.chmod(0o755)
            with patch(
                "os.environ",
                {"CAD_KICAD_CLI": str(fake_exe), "CAD_NGSPICE": str(fake_exe)},
            ):
                self.assertEqual(tools.locate_kicad_cli(), str(fake_exe))
                self.assertEqual(tools.locate_ngspice(), str(fake_exe))

        with (
            patch("os.environ", {}),
            patch("workshop.apps.locate", side_effect=KeyError("missing")),
            patch("shutil.which", return_value=None),
        ):
            self.assertEqual(tools.discover_tools(), {"kicad_cli": None, "ngspice": None})

    def test_cli_subcommands(self):
        parser = argparse.ArgumentParser(prog="cad")
        sub = parser.add_subparsers(dest="command", required=True)
        electronics.register(sub)

        with redirect_stdout(io.StringIO()) as out:
            rc = electronics.run(
                parser.parse_args(["electronics", "inspect", str(SAMPLE_PCB), "--json"])
            )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["board"]["width_mm"], 60.0)

        with redirect_stdout(io.StringIO()) as out:
            rc = electronics.run(
                parser.parse_args(["electronics", "inspect", str(SAMPLE_PCB)])
            )
        self.assertEqual(rc, 0)
        self.assertIn("60 × 40 × 1.6 mm", out.getvalue())

        with redirect_stdout(io.StringIO()) as out:
            rc = electronics.run(
                parser.parse_args(
                    ["electronics", "trace", "--current-a", "2.5", "--json"]
                )
            )
        self.assertEqual(rc, 0)
        self.assertAlmostEqual(json.loads(out.getvalue())["current_a"], 2.5)

        with TemporaryDirectory() as tmp:
            projects_base = Path(tmp) / "projects"
            with (
                patch("workshop.core.data_root", return_value=Path(tmp)),
                redirect_stdout(io.StringIO()) as out,
            ):
                rc = electronics.run(
                    parser.parse_args(
                        ["electronics", "enclosure", str(SAMPLE_PCB), "my-ctrl", "--json"]
                    )
                )
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertTrue(payload["ok"])
            self.assertTrue((projects_base / "my-ctrl/design.toml").is_file())

    def test_owned_files_pass_privacy_text_checks(self):
        for rel in (
            "workshop/electronics/__init__.py",
            "workshop/electronics/kicad.py",
            "workshop/electronics/enclosure.py",
            "workshop/electronics/tools.py",
            "examples/electronics/controller.kicad_pcb",
            "examples/simulation/circuit.toml",
            ".agents/skills/workshop-electronics/SKILL.md",
            "docs/electronics.md",
            "tests/test_electronics.py",
        ):
            privacy.verify_text((ROOT / rel).read_bytes())
