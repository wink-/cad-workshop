"""EnergyPlus model generation and native design-day readback."""

import math
import os
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from shapely import Polygon

from ...parts.catalog import require

VARIABLES = (
    "Zone Ideal Loads Zone Sensible Heating Energy",
    "Zone Ideal Loads Zone Sensible Cooling Energy",
    "Zone Electric Equipment Electricity Energy",
    "Zone Mean Air Temperature",
    "Site Outdoor Air Drybulb Temperature",
)


def idf(c, zones, version="26.2"):
    lines = ["! CAD Workshop  |  sensible loads, two synthetic days, no weather file"]

    def add(key, *args):
        fields = [format(v, ".12g") if type(v) == float else str(v) for v in args]
        lines.append(key + ", " + ", ".join(fields) + ";")

    add("Version", version)
    add("SimulationControl", "No", "No", "No", "Yes", "No")
    add("Building", "Workshop", 0, "Suburbs", 0.01, 0.05, "MinimalShadowing", 40, 6)
    add("Site:Location", "Controlled test", 40, 0, 0, 0)
    add("Timestep", 6)
    add("GlobalGeometryRules", "UpperLeftCorner", "CounterClockWise", "World")
    for day, month in (("Winter", 1), ("Summer", 7)):
        t = c[day.lower() + "_c"]
        add(
            "SizingPeriod:DesignDay",
            day,
            month,
            21,
            day + "DesignDay",
            t,
            0,
            "DefaultMultipliers",
            "",
            "Wetbulb",
            t - 2,
            "",
            "",
            "",
            "",
            101325,
            0,
            0,
            "No",
            "No",
            "No",
            "ASHRAEClearSky",
            "",
            "",
            "",
            "",
            0,
        )
    add("ScheduleTypeLimits", "Any")
    for key, val in (
        ("Always", 1),
        ("Heating", c["heat_setpoint_c"]),
        ("Cooling", c["cool_setpoint_c"]),
        ("Dual", 4),
    ):
        add("Schedule:Constant", key, "Any", val)
    add(
        "Schedule:Compact",
        "Work",
        "Any",
        "Through: 12/31",
        "For: AllDays",
        "Until: 08:00",
        0,
        "Until: 18:00",
        1,
        "Until: 24:00",
        0,
    )
    add("ThermostatSetpoint:DualSetpoint", "Comfort", "Heating", "Cooling")
    add("SurfaceProperty:OtherSideCoefficients", "Ambient", 0, 0, 0, 1, 0, 0, 0)
    add("SurfaceProperty:OtherSideCoefficients", "Soil", 0, c["soil_c"], 1, 0, 0, 0, 0)

    def surface(name, label, kind, u, vertices):
        key = name + label
        boundary = "OtherSideCoefficients" if u else "Adiabatic"
        out = ("Soil" if kind == "Floor" else "Ambient") if u else ""
        resistance = 1 / u - 1 / 8 if u else 1
        add(
            "Material",
            key + " layer",
            "MediumRough",
            0.10,
            0.10 / resistance,
            650,
            900,
            0.9,
            0.6,
            0.6,
        )
        add("SurfaceProperty:ConvectionCoefficients", key, "Inside", "Value", 8)
        add("Construction", key + " build", key + " layer")
        add(
            "BuildingSurface:Detailed",
            key,
            kind,
            key + " build",
            name,
            "",
            boundary,
            out,
            "NoSun",
            "NoWind",
            "autocalculate",
            len(vertices),
            *(v for point in vertices for v in point),
        )

    for z in zones:
        name = z.name
        add("Zone", name, 0, 0, 0, 0, 1, 1, z.height, "autocalculate", "autocalculate")

        bottom = [(x, y, z.z) for x, y in z.outline]
        top = [(x, y, z.z + z.height) for x, y in z.outline]
        surface(name, "Base", "Floor", z.floor_u, bottom[::-1])
        surface(name, "Top", "Roof", z.roof_u, top)
        for j, u in enumerate(z.walls):
            nxt = (j + 1) % len(top)
            surface(
                name,
                f"Wall{j + 1}",
                "Wall",
                u,
                [top[j], bottom[j], bottom[nxt], top[nxt]],
            )
        add(
            "ZoneInfiltration:DesignFlowRate",
            name + " leakage",
            name,
            "Always",
            "Flow/Zone",
            c["air_changes_per_hour"] * z.volume / 3600,
            "",
            "",
            "",
            1,
            0,
            0,
            0,
            "Standard",
        )
        add(
            "ElectricEquipment",
            name + " equipment",
            name,
            "Work",
            "EquipmentLevel",
            c["equipment_w_m2"] * z.area,
            "",
            "",
            0,
            0,
            0,
        )
        add(
            "ZoneControl:Thermostat",
            name + " control",
            name,
            "Dual",
            "ThermostatSetpoint:DualSetpoint",
            "Comfort",
        )
        add(
            "ZoneHVAC:EquipmentConnections",
            name,
            name + " list",
            name + " supply",
            "",
            name + " air",
            name + " return",
        )
        add(
            "ZoneHVAC:EquipmentList",
            name + " list",
            "SequentialLoad",
            "ZoneHVAC:IdealLoadsAirSystem",
            name + " ideal",
            1,
            1,
        )
        add(
            "ZoneHVAC:IdealLoadsAirSystem",
            name + " ideal",
            "Always",
            name + " supply",
            "",
            "",
            50,
            13,
            0.0156,
            0.0077,
            "NoLimit",
            "",
            "",
            "NoLimit",
            "",
            "",
            "",
            "",
            "None",
            "",
            "None",
        )
    add("Output:SQLite", "Simple")
    for item in VARIABLES:
        add("Output:Variable", "*", item, "Hourly")
    return "\n".join(lines) + "\n"


def _execute(command, cwd, timeout):
    try:
        proc = subprocess.run(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(
            "Could not complete EnergyPlus within its execution limit"
        ) from exc
    require(
        proc.returncode == 0,
        "EnergyPlus failed. Check the solver version and rerun model.idf in a separate directory for its logs.",
    )
    return proc.stdout.decode("utf-8", errors="replace")


def _software(folder):
    executable = os.environ.get("CAD_ENERGYPLUS") or shutil.which("energyplus")
    require(
        executable and Path(executable).is_absolute() and Path(executable).is_file(),
        "Set CAD_ENERGYPLUS to the absolute EnergyPlus executable or install energyplus on PATH",
    )
    banner = _execute([executable, "--version"], folder, 15)
    result = re.search(
        r"EnergyPlus, Version ((\d+\.\d+)\.\d+(?:-[A-Za-z0-9]+)?)", banner
    )
    require(result, "Expected the EnergyPlus command-line executable")
    return executable, result[1], result[2]


def _areas(db, zones):
    areas = dict(db.execute("SELECT SurfaceName,GrossArea FROM Surfaces"))
    expected = {}
    for zone in zones:
        shell = Polygon(zone.outline)
        expected[zone.name + "Base"] = expected[zone.name + "Top"] = shell.area
        for j, (a, b) in enumerate(
            zip(zone.outline, zone.outline[1:] + zone.outline[:1]), 1
        ):
            expected[zone.name + "Wall" + str(j)] = math.dist(a, b) * zone.height
    require(
        len(areas) == len(expected)
        and all(
            math.isclose(areas.get(k.upper(), -1), a, abs_tol=1e-5)
            for k, a in expected.items()
        ),
        "EnergyPlus surface areas differ from the architectural envelope",
    )


def _results(db, c, zones, baseline, version):
    """Require a complete weather and load series before accepting any energy totals."""
    banner = db.execute("SELECT EnergyPlusVersion FROM Simulations").fetchone()
    require(
        banner and f"Version {version}" in banner[0],
        "Unexpected EnergyPlus result version",
    )
    _areas(db, zones)
    query = """SELECT e.EnvironmentName,t.Hour,d.KeyValue,d.Name,d.Units,r.Value
                FROM ReportData r JOIN ReportDataDictionary d USING (ReportDataDictionaryIndex)
                JOIN Time t USING (TimeIndex) JOIN EnvironmentPeriods e USING (EnvironmentPeriodIndex)
                WHERE d.ReportingFrequency='Hourly' AND t.Interval=60 AND COALESCE(t.WarmupFlag,0)=0"""
    values = {}
    for period, hour, key, name, units, val in db.execute(query):
        ident = period.lower(), hour - 1, key.upper(), name
        require(
            name in VARIABLES
            and units == ("J" if name in VARIABLES[:3] else "C")
            and ident not in values
            and val is not None
            and math.isfinite(val),
            "Unexpected EnergyPlus field, unit or value",
        )
        values[ident] = val
    rows = []
    detail = []
    heating, cooling, equipment, temperature, ambient = VARIABLES
    for day, hour, outdoor, _, _, plug in baseline:
        require(
            math.isclose(
                values.pop((day, hour, "ENVIRONMENT", ambient)), outdoor, abs_tol=0.001
            ),
            "Incorrect EnergyPlus design-day temperature",
        )
        heat = cool = power = 0.0
        for z in zones:
            zone = z.name.upper()
            temp = values.pop((day, hour, zone, temperature))
            require(
                c["heat_setpoint_c"] - 0.25 <= temp <= c["cool_setpoint_c"] + 0.25,
                "EnergyPlus missed the thermostat band",
            )
            amounts = [
                values.pop((day, hour, zone + suffix, item)) / 3.6e6
                for suffix, item in [
                    (" IDEAL", heating),
                    (" IDEAL", cooling),
                    ("", equipment),
                ]
            ]
            require(min(amounts) >= 0, "Unexpected negative energy")
            heat += amounts[0]
            cool += amounts[1]
            power += amounts[2]
            detail.append((day, hour, z.name, z.level, temp, *amounts))
        require(
            math.isclose(power, plug, rel_tol=1e-7, abs_tol=1e-6),
            "Incorrect EnergyPlus equipment schedule",
        )
        rows.append((day, hour, outdoor, heat, cool, power))
    require(not values and len(rows) == 48, "Unexpected EnergyPlus time series")
    return rows, detail


def solve(c, zones, baseline, output):
    with TemporaryDirectory(prefix="energyplus-", dir=output) as temp:
        folder = Path(temp)
        program, version, release = _software(folder)
        text = idf(c, zones, release)
        (folder / "model.idf").write_text(text, encoding="ascii")
        _execute([program, "-d", "simulation", "model.idf"], folder, 120)
        results = folder / "simulation"
        try:
            status = (results / "eplusout.end").read_text(encoding="utf8")
            done = re.search(
                r"EnergyPlus Completed Successfully--\s*(\d+) Warnings?;\s*0 Severe Errors",
                status,
            )
            require(done, "EnergyPlus did not finish without severe errors")
            uri = (results / "eplusout.sql").resolve().as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                rows, detail = _results(db, c, zones, baseline, version)
        except (sqlite3.Error, OSError, KeyError, TypeError) as exc:
            raise ValueError("Missing or invalid EnergyPlus SQL output") from exc
    return text, rows, detail, version, int(done[1])
