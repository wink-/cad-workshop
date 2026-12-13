"""Known-envelope, checked design profile and EnergyPlus adapter tests."""

import csv
import json
import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from workshop.simulation import energy

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
ROOM = """
name = "room"
kind = "architecture"
units = "mm"
[[levels]]
id = "ground"
z_mm = 0
height_mm = 2500
wall_mm = 100
slab_mm = 100
outline = [[0,0],[4000,0],[4000,3000],[0,3000]]
"""


class EnergyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.output = self.base / "output"
        self.output.mkdir()
        self.design = self.base / "design.toml"
        self.design.write_text(ROOM, encoding="utf8")
        self.config = tomllib.loads(
            (EXAMPLES / "simulation/energy.toml").read_text(encoding="utf8")
        )

    def rows(self, file):
        with (self.output / file).open(encoding="utf8", newline="") as f:
            return list(csv.DictReader(f))

    def design_example(self, name):
        self.design.write_bytes((EXAMPLES / f"architecture/{name}.toml").read_bytes())

    def test_known_envelope(self):
        self.config.update(
            wall_u=1,
            ceiling_u=0.5,
            floor_u=0.25,
            air_changes_per_hour=0,
            equipment_w_m2=0,
        )
        result = energy.run(self.config, self.base, self.output)
        json.dumps(result, allow_nan=False)
        metrics = result["metrics"]
        # 14 m perimeter, 2.5 m high, 12 m² floor and ceiling.
        self.assertEqual(metrics["Outdoor heat transfer including air (W/K)"], 41)
        self.assertEqual(metrics["Ground heat transfer (W/K)"], 3)
        heat = (41 * 30 + 3 * 8) * 24 / 1000
        cool = (41 * 10 - 3 * 12) * 24 / 1000
        self.assertAlmostEqual(metrics["Winter heating (kWh/day)"], heat)
        self.assertAlmostEqual(metrics["Summer cooling (kWh/day)"], cool)
        self.assertAlmostEqual(metrics["Winter electricity (kWh/day)"], heat / 2.5)
        self.assertAlmostEqual(metrics["Summer electricity (kWh/day)"], cool / 3.2)
        self.assertEqual(metrics["Summer heating (kWh/day)"], 0)
        self.assertEqual(metrics["Winter cooling (kWh/day)"], 0)
        text = (self.output / "model.idf").read_text(encoding="ascii")
        self.assertEqual(text.count("SizingPeriod:DesignDay,"), 2)
        self.assertEqual(text.count("BuildingSurface:Detailed,"), 6)
        self.assertIn("ZoneHVAC:IdealLoadsAirSystem,", text)
        self.assertNotIn(str(self.base), text)
        ElementTree.parse(self.output / "plot.svg")

    def test_garage_openings_and_work_hours(self):
        self.design_example("garage")
        energy.run(self.config, self.base, self.output)
        data = self.rows("envelope.csv")

        def area(kind):
            return sum(float(r["area_m2"]) for r in data if r["assembly"] == kind)

        self.assertAlmostEqual(area("overhead-door"), 4.8768 * 2.4384)
        self.assertAlmostEqual(area("door"), 2.15)  # excludes internal utility door
        self.assertAlmostEqual(area("window"), 11.16)
        self.assertAlmostEqual(area("floor"), 7.3152 * 10.9728)
        self.assertAlmostEqual(area("ceiling"), area("floor"))
        self.assertAlmostEqual(
            sum(float(r["area_m2"]) for r in data if "-w" in r["boundary"]),
            2 * (7.3152 + 10.9728) * (2.848 + 0.2 + 2.4384),
        )
        zones = self.rows("zones.csv")
        self.assertEqual(len(zones), 2)
        power = sum(float(r["net_m2"]) for r in zones) * 5 / 1000
        hourly = self.rows("hourly.csv")
        self.assertEqual(len(hourly), 48)
        for row in hourly:
            self.assertAlmostEqual(
                float(row["equipment_kwh"]),
                power if 8 <= int(row["hour_start"]) < 18 else 0,
            )
        self.assertAlmostEqual(
            float(hourly[7]["heat_kwh"]) - float(hourly[8]["heat_kwh"]), power
        )
        self.assertAlmostEqual(
            float(hourly[32]["cool_kwh"]) - float(hourly[31]["cool_kwh"]), power
        )

    def test_courtyard_floor_and_infiltration(self):
        self.design_example("courtyard")
        (zone,), details = energy.envelope(self.config, self.base)
        self.assertGreater(len(zone.walls), 4)
        self.assertAlmostEqual(sum(r[3] for r in details if r[2] == "ceiling"), 63.48)
        conduction = sum(r[5] for r in details if r[2] != "floor")
        self.assertAlmostEqual(
            zone.outside_h, conduction + zone.volume * 0.5 * 1.204 * 1006 / 3600
        )

    def test_partial_upper_storey(self):
        self.design.write_text(
            ROOM
            + """
[[levels]]
id = "loft"
z_mm = 2700
height_mm = 2200
wall_mm = 100
slab_mm = 200
outline = [[0,0],[2000,0],[2000,3000],[0,3000]]
""",
            encoding="utf8",
        )
        (ground, loft), details = energy.envelope(self.config, self.base)
        self.assertAlmostEqual(ground.roof_u, 0.5 * self.config["ceiling_u"])
        self.assertAlmostEqual(loft.roof_u, self.config["ceiling_u"])
        self.assertEqual(loft.floor_u, 0)
        self.assertEqual(ground.height, loft.z)
        self.assertEqual(loft.height, 2.4)
        self.assertEqual([r[3] for r in details if r[2] == "ceiling"], [6, 6])

    def test_documented_door_upgrade(self):
        self.design_example("garage")

        def winter_heat(c):
            zones, _ = energy.envelope(c, self.base)
            return sum(row[3] for row in energy.budget(c, zones)[:24])

        saving = winter_heat(self.config) - winter_heat(
            self.config | {"overhead_door_u": 1}
        )
        self.assertAlmostEqual(saving, 4.8768 * 2.4384 * 30 * 24 / 1000)

    def test_invalid_inputs(self):
        for bad in [
            {"heat_setpoint_c": 24},
            {"cool_setpoint_c": 19},
            {"winter_c": 16},
            {"wall_u": 0},
            {"air_changes_per_hour": -1},
            {"heating_cop": True},
            {"soil_c": float("nan")},
            {"equipment_w_m2": float("inf")},
            {"program": "foo"},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                energy.run(self.config | bad, self.base, self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_no_silent_fallback(self):
        with (
            patch("os.environ", dict(os.environ, CAD_ENERGYPLUS=str(self.base / "missing"))),
            self.assertRaisesRegex(ValueError, "CAD_ENERGYPLUS"),
        ):
            energy.run(self.config, self.base, self.output, native=True)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_no_acceptance_of_missing_results(self):
        with (
            patch.object(
                energy.ep, "_software", return_value=("energyplus", "26.2.0", "26.2")
            ),
            patch.object(energy.ep, "_execute"),
            self.assertRaisesRegex(ValueError, "invalid EnergyPlus"),
        ):
            energy.run(self.config, self.base, self.output, native=True)
        self.assertEqual(list(self.output.iterdir()), [])
