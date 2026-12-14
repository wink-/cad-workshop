"""Tests for linear MNA circuit simulation, Tellegen balance, AC sweep, and ngspice cross-check."""

from __future__ import annotations

import csv
import json
import math
import os
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree

from setup import privacy
from workshop import evidence
from workshop.simulation import circuit
from workshop.simulation.circuit import mna, ngspice

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_CIRCUIT = ROOT / "examples/simulation/circuit.toml"


class MNASolverTests(TestCase):
    def test_example_rc_filter_dc_tellegen_and_ac_bandwidth(self):
        cfg = tomllib.loads(SAMPLE_CIRCUIT.read_text(encoding="utf8"))
        solved = mna.solve(cfg)

        # DC: C_filt is open -> R_series (100) + R_load (1000) across 5 V.
        self.assertAlmostEqual(solved["nodes"]["vin"], 5.0, places=9)
        self.assertAlmostEqual(solved["nodes"]["vfilt"], 5.0 * 1000.0 / 1100.0, places=9)
        self.assertAlmostEqual(solved["total_heat_load_w"], 25.0 / 1100.0, places=11)
        self.assertLess(solved["power_balance_error_w"], 1e-12)
        self.assertLess(solved["max_kcl_residual_a"], 1e-12)
        self.assertEqual(solved["warnings"], [])

        # Exact -3 dB cutoff: f_3db = 1 / (2 * pi * (100 || 1000) * 1e-6) * sqrt(10^0.3 - 1)
        r_th = (100.0 * 1000.0) / 1100.0
        f_half_power = 1.0 / (2.0 * math.pi * r_th * 1e-6)
        actual_bw = solved["ac"]["bandwidth_3db_hz"]
        self.assertIsNotNone(actual_bw)
        self.assertAlmostEqual(actual_bw / f_half_power, 1.0, places=2)
        # Verify exact -3.0 dB relative to passband at the interpolated cutoff.
        self.assertLess(abs(actual_bw - f_half_power * math.sqrt(10.0**0.3 - 1.0)) / f_half_power, 1e-3)

    def test_current_source_and_inductor_rl_network(self):
        cfg = {
            "analysis": {
                "ac_start_hz": 10.0,
                "ac_stop_hz": 1e5,
                "points_per_decade": 10,
                "output_node": "vout",
                "max_total_power_w": 0.015,
            },
            "components": [
                {"id": "I1", "type": "I", "nodes": ["gnd", "vin"], "value": 0.02, "ac": 1.0},
                {"id": "R1", "type": "R", "nodes": ["vin", "0"], "value": 100.0},
                {"id": "L1", "type": "L", "nodes": ["vin", "vout"], "value": 0.01},
                {"id": "R2", "type": "R", "nodes": ["vout", "0"], "value": 100.0, "limit_mw": 5.0},
            ],
        }
        solved = mna.solve(cfg)
        # At DC, L1 shorts vin == vout; R1 || R2 = 50 ohm; 20 mA -> 1.0 V; R2 dissipates 10 mW > 5 mW.
        self.assertAlmostEqual(solved["nodes"]["vin"], 1.0, places=9)
        self.assertAlmostEqual(solved["nodes"]["vout"], 1.0, places=9)
        self.assertAlmostEqual(solved["total_heat_load_w"], 0.02, places=11)
        self.assertLess(solved["power_balance_error_w"], 1e-12)
        self.assertTrue(any("R2" in w and "exceeding limit_mw" in w for w in solved["warnings"]))
        self.assertTrue(any("max_total_power_w" in w for w in solved["warnings"]))
        self.assertIsNotNone(solved["ac"]["bandwidth_3db_hz"])

    def test_invalid_topology_and_schema_rejected(self):
        base = {
            "components": [
                {"id": "V1", "type": "V", "nodes": ["vin", "0"], "value": 5.0},
                {"id": "R1", "type": "R", "nodes": ["vin", "0"], "value": 100.0},
            ]
        }
        bad_cases = [
            {"components": []},
            {"components": [{"id": "R1", "type": "R", "nodes": ["a", "b"], "value": 10.0}]},
            {
                "components": [
                    {"id": "V1", "type": "V", "nodes": ["a", "0"], "value": 5.0},
                    {"id": "R1", "type": "R", "nodes": ["b", "c"], "value": 10.0},
                ]
            },
            {
                "components": [
                    {"id": "V1", "type": "V", "nodes": ["a", "0"], "value": 5.0},
                    {"id": "C1", "type": "C", "nodes": ["a", "b"], "value": 1e-6},
                ]
            },
            {
                "components": [
                    {"id": "V1", "type": "V", "nodes": ["a", "0"], "value": 5.0},
                    {"id": "V2", "type": "V", "nodes": ["a", "0"], "value": 3.3},
                ]
            },
            {
                "components": [
                    {"id": "V1", "type": "V", "nodes": ["a", "0"], "value": 5.0},
                    {"id": "L1", "type": "L", "nodes": ["a", "0"], "value": 1e-3},
                ]
            },
            {
                "components": [
                    {"id": "V1", "type": "V", "nodes": ["a", "0"], "value": 5.0},
                    {"id": "R1", "type": "R", "nodes": ["a", "0"], "value": -10.0},
                ]
            },
            {
                "components": [
                    {"id": "V1", "type": "V", "nodes": ["a", "a"], "value": 5.0},
                ]
            },
            {**base, "extra": 1},
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                mna.solve(bad)


class CircuitStudyAndNgspiceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="circuit sim ")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.source = cls.root / "source"
        cls.source.mkdir()
        (cls.source / "design.toml").write_text(
            'name = "elec-box"\nkind = "custom"\nunits = "mm"\n', encoding="utf8"
        )
        cls.config = tomllib.loads(SAMPLE_CIRCUIT.read_text(encoding="utf8"))

    def setUp(self):
        self.out = self.root / self._testMethodName
        self.out.mkdir()

    def test_study_run_outputs_and_dc_only_plot(self):
        result = circuit.run(self.config, self.source, self.out, native=False)
        evidence.check_result(result)
        self.assertEqual(result["engine"], "Modified Nodal Analysis (MNA)")
        self.assertAlmostEqual(result["total_heat_load_w"], 25.0 / 1100.0, places=9)
        self.assertEqual(
            result["thermal_coupling"]["total_heat_load_w"], result["total_heat_load_w"]
        )
        cir_text = (self.out / "netlist.cir").read_text(encoding="ascii")
        self.assertIn(".op", cir_text)
        self.assertIn(".ac dec 10 10 1000000", cir_text)
        self.assertTrue((self.out / "circuit.csv").is_file())
        self.assertTrue((self.out / "nodes.csv").is_file())
        self.assertTrue((self.out / "ac_sweep.csv").is_file())
        ElementTree.parse(self.out / "plot.svg")

        with (self.out / "circuit.csv").open(encoding="utf8", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["id"] for r in rows], ["V1", "R_series", "C_filt", "R_load"])
        json.dumps(result, allow_nan=False)

        dc_only = {
            "components": [
                {"id": "V1", "type": "V", "nodes": ["vin", "0"], "value": 12.0},
                {"id": "R1", "type": "R", "nodes": ["vin", "0"], "value": 240.0},
            ]
        }
        dc_out = self.root / "dc_only"
        dc_out.mkdir()
        dc_res = circuit.run(dc_only, self.source, dc_out, native=False)
        evidence.check_result(dc_res)
        self.assertIsNone(dc_res["ac"])
        self.assertFalse((dc_out / "ac_sweep.csv").exists())
        ElementTree.parse(dc_out / "plot.svg")

    def test_native_ngspice_mocked_cross_check(self):
        fake_stdout = (
            "******\n"
            "** ngspice-42 : Circuit level simulator\n"
            "******\n\n"
            "\tNode                                  Voltage\n"
            "\t----                                  -------\n"
            "\tvfilt                                 4.545455e+00\n"
            "\tvin                                   5.000000e+00\n\n"
            "\tSource\tCurrent\n"
            "\t------\t-------\n"
            "\tv1#branch                             -4.545455e-03\n"
        )
        exe = self.root / "ngspice"
        exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf8")
        exe.chmod(0o755)
        with (
            patch("os.environ", {**os.environ, "CAD_NGSPICE": str(exe)}),
            patch.object(
                ngspice.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    [str(exe), "-b", "netlist.cir"], 0, fake_stdout.encode("utf8"), b""
                ),
            ),
        ):
            result = circuit.run(self.config, self.source, self.out, native=True)
        evidence.check_result(result)
        self.assertIn("ngspice 42", result["engine"])
        self.assertLess(result["metrics"]["ngspice max voltage error (V)"], 1e-5)

    def test_native_ngspice_rejects_relative_timeout_and_mismatch(self):
        with (
            patch("os.environ", {**os.environ, "CAD_NGSPICE": "relative-ngspice"}),
            self.assertRaisesRegex(ValueError, "absolute"),
        ):
            circuit.run(self.config, self.source, self.out, native=True)

        exe = self.root / "ngspice-bad"
        exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf8")
        exe.chmod(0o755)

        with (
            patch("os.environ", {**os.environ, "CAD_NGSPICE": str(exe)}),
            patch.object(
                ngspice.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired("ngspice", 45),
            ),
            self.assertRaisesRegex(ValueError, "45 second"),
        ):
            circuit.run(self.config, self.source, self.out, native=True)

        bad_stdout = (
            "ngspice-42\n"
            "Node Voltage\n"
            "vin 5.0\n"
            "vfilt 3.0\n"
        )
        with (
            patch("os.environ", {**os.environ, "CAD_NGSPICE": str(exe)}),
            patch.object(
                ngspice.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    [str(exe), "-b", "netlist.cir"], 0, bad_stdout.encode("utf8"), b""
                ),
            ),
            self.assertRaisesRegex(ValueError, "1e-4 V"),
        ):
            circuit.run(self.config, self.source, self.out, native=True)

    def test_privacy_on_owned_simulation_files(self):
        for rel in (
            "workshop/simulation/circuit/__init__.py",
            "workshop/simulation/circuit/mna.py",
            "workshop/simulation/circuit/ngspice.py",
            "workshop/simulation/circuit/plot.py",
            "tests/test_sim_circuit.py",
        ):
            privacy.verify_text((ROOT / rel).read_bytes())
