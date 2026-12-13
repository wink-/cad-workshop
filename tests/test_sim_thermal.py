"""Known wall assemblies, signed flux, CAD reconciliation and native result checks."""

import csv
import json
import os
import subprocess
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree

from workshop import architecture
from workshop.simulation import thermal

ROOT = Path(__file__).resolve().parents[1]


def rows(path):
    with path.open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


class ThermalStudy(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="wall study ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "source"
        self.src.mkdir()
        self.out = self.root / "out"
        self.out.mkdir()
        self.config = {
            "inside_air_c": 20,
            "outside_air_c": 0,
            "inside_film_w_m2k": 10,
            "outside_film_w_m2k": 10,
            "substrate_w_mk": 0.5,
            "insulation_w_mk": 0.05,
        }
        (self.src / "walls.csv").write_text(
            "id,level,kind,length_mm,height_mm,thickness_mm,net_m2\n"
            "ground-w1,ground,exterior,4000,3000,200,10\n"
            "middle,ground,partition,1000,3000,100,3\n"
        )
        (self.src / "openings.csv").write_text(
            "wall,width_mm,height_mm\nground-w1,1000,2000\n"
        )
        (self.src / "finishes.csv").write_text(
            "level,surface,thickness_mm\nground,insulation,100\n"
        )

    def test_layered_wall_known_solution(self):
        r = thermal.run(self.config, self.src, self.out)
        # 0.1 + 0.1 / 0.5 + 0.1 / 0.05 + 0.1 = 2.4 m²K/W.
        (case,) = r["cases"]
        self.assertAlmostEqual(case["resistance_m2k_w"], 2.4)
        self.assertAlmostEqual(case["area_m2"], 10)
        self.assertAlmostEqual(case["temperatures_c"][1], 17.5)
        self.assertAlmostEqual(r["metrics"]["Outward heat flow (W)"], 200 / 2.4)
        self.assertEqual(len(rows(self.out / "wall-heat.csv")), 1)
        self.assertEqual(len(rows(self.out / "temperatures.csv")), 27)
        layers = rows(self.out / "resistances.csv")
        self.assertAlmostEqual(sum(float(x["resistance_percent"]) for x in layers), 100)
        self.assertTrue(all(r["checks"].values()))
        json.dumps(r, allow_nan=False)
        ElementTree.parse(self.out / "plot.svg")
        folder = self.out / "wall-01"
        self.assertEqual(
            (folder / "mesh" / "mesh.header").read_text().splitlines()[0], "27 16 20"
        )
        self.assertIn(
            "External Temperature = 293.15", (folder / "wall.sif").read_text()
        )
        self.assertEqual(
            sum(
                " 2 404 " in x
                for x in (folder / "mesh" / "mesh.elements").read_text().splitlines()
            ),
            8,
        )

    def test_multiple_sections_cooling_and_missing_insulation(self):
        with (self.src / "walls.csv").open("a") as fp:
            fp.write("loft-w3,loft,exterior,3000,3000,150,9\n")
        self.config.update(inside_air_c=0, outside_air_c=20)
        result = thermal.run(self.config, self.src, self.out)
        self.assertEqual(len(result["cases"]), 2)
        self.assertTrue(result["warnings"])
        self.assertAlmostEqual(
            result["metrics"]["Outward heat flow (W)"], -20 * (10 / 2.4 + 9 / 0.5)
        )

    def test_equal_temperature_and_fully_insulated_section(self):
        self.config["outside_air_c"] = 20
        (self.src / "finishes.csv").write_text(
            "level,surface,thickness_mm\nground,insulation,200\n"
        )
        result = thermal.run(self.config, self.src, self.out)
        self.assertEqual(result["metrics"]["Outward heat flow (W)"], 0)
        self.assertEqual(result["cases"][0]["temperatures_c"], [20, 20])
        self.assertAlmostEqual(result["cases"][0]["u_w_m2k"], 1 / 4.2)

    def test_real_garage_areas_and_example_settings(self):
        design = tomllib.loads(
            (ROOT / "examples/architecture/garage.toml").read_text(encoding="utf8")
        )
        model = architecture.parse(design)
        for name, data in architecture.tables(model).items():
            (self.src / name).write_bytes(data)
        cfg = tomllib.loads(
            (ROOT / "examples/simulation/thermal.toml").read_text(encoding="utf8")
        )
        result = thermal.run(cfg, self.src, self.out)
        self.assertAlmostEqual(
            result["metrics"]["Net opaque wall area (m²)"], 168.15377728
        )
        self.assertAlmostEqual(
            result["metrics"]["Outward heat flow (W)"], 1537.81154, places=4
        )

    def test_reject_bad_data_and_config(self):
        for changes in (
            {"inside_air_c": True},
            {"outside_air_c": float("inf")},
            {"insulation_w_mk": -0.1},
            {"inside_film_w_m2k": 0},
            {"command": "solver"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                thermal.run({**self.config, **changes}, self.src, self.out)
        with self.assertRaises(ValueError):
            thermal.run({}, self.src, self.out)
        (self.src / "finishes.csv").write_text(
            "level,surface,thickness_mm\nground,insulation,300\n"
        )
        with self.assertRaisesRegex(ValueError, "Insulation exceeds"):
            thermal.run(self.config, self.src, self.out)
        (self.src / "openings.csv").write_text(
            "wall,width_mm,height_mm\nground-w1,800,2000\n"
        )
        with self.assertRaisesRegex(ValueError, "Opening area mismatch"):
            thermal.run(self.config, self.src, self.out)

    def test_solver_timeout_fails_the_study(self):
        solver = thermal.elmer
        with (
            patch.object(solver, "executable", return_value=self.root / "solver"),
            patch.object(
                solver.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired("ElmerSolver", 45),
            ) as invoke,
            self.assertRaisesRegex(ValueError, "45 second"),
        ):
            thermal.run(self.config, self.src, self.out, native=True)
        self.assertEqual(invoke.call_args.kwargs["timeout"], 45)
        self.assertFalse(invoke.call_args.kwargs["cwd"].exists())

    def test_native_never_falls_back_or_accepts_bad_nodes(self):
        with (
            patch("os.environ", dict(os.environ, CAD_ELMER_SOLVER="relative-name")),
            self.assertRaisesRegex(ValueError, "absolute"),
        ):
            thermal.run(self.config, self.src, self.out, native=True)
        p = self.root / "result"
        p.write_text(
            " ASCII 3\n Number Of Nodes: 2\ntemperature\nPerm: 2 2\n1 1\n2 2\n293.15\n273.15\n"
        )
        self.assertEqual(thermal.elmer._read(p, 2), [20.0, 0.0])
        p.write_text(p.read_text().replace("1 1", "1 2"))
        with self.assertRaisesRegex(ValueError, "numbering"):
            thermal.elmer._read(p, 2)
        s = thermal.Settings.read(self.config)
        layers, _, q, temps = thermal._profile(200, 100, s)
        expected = thermal._analytical_nodes(temps)
        actual = expected * 3
        actual[0] += 1
        with self.assertRaisesRegex(ValueError, "temperature"):
            thermal._verify(s, layers, q, expected, actual)
