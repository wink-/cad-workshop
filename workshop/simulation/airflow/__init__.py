"""Dry air through one nominal straight bore, under fully developed conditions."""

import csv
import json
import math
from dataclasses import dataclass, replace

import numpy as np

from ... import core
from ...parts.catalog import number, require, schema
from . import foam

KINDS = ("part",)
ENGINE = "OpenFOAM"


@dataclass(frozen=True)
class Flow:
    radius: float
    length: float
    dp: float
    density: float
    viscosity: float

    @property
    def speed(self):
        return self.dp * self.radius**2 / (8 * self.viscosity * self.length)

    @property
    def rate(self):
        return math.pi * self.radius**2 * self.speed

    @property
    def reynolds(self):
        return self.density * self.speed * 2 * self.radius / self.viscosity

    def profile(self, r):
        return 2 * self.speed * (1 - (r / self.radius) ** 2)


def passage(source, key):
    """Cross-check a numbered nominal bore with the exact STEP face rims."""
    from build123d import GeomType

    from ...review.delta import step_solid

    design = core.read_toml(source / "design.toml")
    require(
        design.get("kind") == "part",
        "Airflow requires a catalog part with a circular through bore",
    )
    info = json.loads((source / "checks.json").read_bytes())
    with (source / "bores.csv").open(encoding="utf8", newline="") as f:
        records = list(csv.DictReader(f))
    try:
        require(
            len(records)
            == info["checks"]["step"]["verified_bores"]
            == len(info["target_bores_mm"])
            and info["part"] == design["part"]
            and info["project"] == design["name"],
            "Inconsistent part or bore schedule",
        )
        require(
            type(key) is int and 1 <= key <= len(records),
            "Choose an integer bore_id from bores.csv",
        )
        row = records[key - 1]
        x, y, d = (float(row[k]) for k in ("x_mm", "y_mm", "target_mm"))
        length = number(info["envelope_mm"][2], "length_mm")
        require(
            row["id"] == str(key)
            and d == info["target_bores_mm"][key - 1]
            and row["purpose"] in ("fastener", "center", "gauge"),
            "Incorrect bore identity or diameter",
        )
        bounds = [float(row[k]) for k in ("lower_mm", "upper_mm") if row[k]]
    except (IndexError, KeyError, TypeError) as exc:
        raise ValueError("Missing nominal bore information. Rebuild the part.") from exc
    expected_bounds = []
    if row["purpose"] == "fastener":
        tolerance = number(info.get("bore_tolerance_mm"), "bore_tolerance_mm", 0.001, 1)
        expected_bounds = [round(d - tolerance, 6), round(d + tolerance, 6)]
    require(
        bounds == expected_bounds and all(b > 0 for b in bounds),
        "Check the bore diameter limits",
    )
    require(0.1 <= d <= 100, "Use a nominal bore between 0.1 and 100 mm")
    body = step_solid((source / "model.step").read_bytes())
    rings = [
        (*e.arc_center, 2 * e.radius)
        for e in body.edges()
        if e.geom_type == GeomType.CIRCLE and e.is_closed
    ]
    for z in (0, length):
        require(
            any(np.allclose(r, (x, y, z, d), atol=0.001, rtol=0) for r in rings),
            "Nominal bore rims and STEP geometry disagree",
        )
    return {
        "bore_id": key,
        "center_mm": [x, y],
        "diameter_mm": d,
        "length_mm": length,
        "diameter_limits_mm": bounds,
    }


def operating_point(config, bore):
    """Ideal dry air, with Sutherland's viscosity law near room temperature."""
    dp = number(config["pressure_drop_pa"], "pressure_drop_pa", 1e-6, 1000)
    absolute = number(
        config["outlet_absolute_pressure_pa"],
        "outlet_absolute_pressure_pa",
        50000,
        200000,
    )
    kelvin = 273.15 + number(config["air_temperature_c"], "air_temperature_c", -30, 80)
    density = absolute / (287.05 * kelvin)
    viscosity = 1.716e-5 * (kelvin / 273.15) ** 1.5 * (273.15 + 111) / (kelvin + 111)
    flow = Flow(
        bore["diameter_mm"] * 0.0005, bore["length_mm"] * 0.001, dp, density, viscosity
    )
    require(
        dp <= 0.01 * absolute,
        "Pressure difference exceeds 1% of outlet absolute pressure",
    )
    sound = math.sqrt(1.4 * 287.05 * kelvin)
    require(
        flow.reynolds <= 1000 and 2 * flow.speed <= 0.1 * sound,
        "Outside the laminar, low-Mach study. Reduce pressure_drop_pa.",
    )
    return flow, sound


def radial_balance(flow, n):
    """A separate finite-volume solution of the cylindrical momentum equation."""
    edges = np.linspace(0, flow.radius, n + 1)
    centers = (edges[:-1] + edges[1:]) / 2
    annuli = np.diff(edges**2)
    # r du/dr at each interface. The symmetry flux is zero. The final
    # unknown is half a cell from the no-slip boundary.
    conductance = edges / edges[1]
    conductance[-1] *= 2
    off = np.diag(conductance[1:-1], 1)
    matrix = np.diag(conductance[:-1] + conductance[1:]) - off - off.T
    rhs = annuli * flow.dp / (2 * flow.length * flow.viscosity)
    speeds = np.linalg.solve(matrix, rhs)
    rate = float(math.pi * (annuli @ speeds))
    require(
        np.all(speeds > 0)
        and np.all(np.diff(speeds) < 0)
        and np.allclose(matrix @ speeds, rhs, rtol=1e-8, atol=0),
        "Failed radial momentum balance",
    )
    return centers, speeds, rate


def table(path, columns, rows):
    with path.open("w", newline="", encoding="utf8") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)


def run(config, source, output, *, native=False):
    from .plot import plot

    schema(
        config,
        [
            "bore_id",
            "pressure_drop_pa",
            "air_temperature_c",
            "outlet_absolute_pressure_pa",
        ],
        "airflow",
    )
    bore = passage(source, config["bore_id"])
    flow, sound = operating_point(config, bore)
    samples = {"nominal": flow}
    bounds = bore["diameter_limits_mm"]
    if bounds:
        samples = {
            "lower": replace(flow, radius=bounds[0] * 0.0005),
            **samples,
            "upper": replace(flow, radius=bounds[1] * 0.0005),
        }
        for sample in samples.values():
            require(
                sample.reynolds <= 1000 and 2 * sample.speed <= 0.1 * sound,
                "Tolerance range leaves the laminar, low-Mach regime. Reduce pressure_drop_pa.",
            )
    _, _, coarse = radial_balance(flow, 24)
    r, u, fine = radial_balance(flow, 48)
    error = abs(fine / flow.rate - 1)
    ratio = abs(coarse - flow.rate) / abs(fine - flow.rate) if error else 0
    require(
        error < 0.001 and 3.95 < ratio < 4.05,
        "Radial mesh convergence or flow check failed",
    )
    shear = flow.dp * flow.radius / (2 * flow.length)
    require(
        math.isclose(
            64
            / flow.reynolds
            * flow.length
            / (2 * flow.radius)
            * flow.density
            * flow.speed**2
            / 2,
            flow.dp,
            rel_tol=1e-10,
        ),
        "Darcy pressure-loss cross-check failed",
    )
    case = foam.write_case(output / "openfoam", flow)
    simulation = foam.solve(case, flow) if native else None
    table(
        output / "velocity.csv",
        ["radius_mm", "exact_m_s", "finite_volume_m_s"],
        zip(r * 1000, flow.profile(r), u, strict=True),
    )
    z = np.linspace(0, flow.length, 41)
    table(
        output / "pressure.csv",
        ["axis_mm", "pressure_above_outlet_pa"],
        zip(z * 1000, flow.dp * (1 - z / flow.length), strict=True),
    )
    warnings = []
    table(
        output / "sensitivity.csv",
        ["case", "diameter_mm", "flow_l_min", "bulk_velocity_m_s", "reynolds"],
        [
            (k, round(s.radius * 2000, 12), s.rate * 60000, s.speed, s.reynolds)
            for k, s in samples.items()
        ],
    )
    metrics = {
        "Nominal diameter (mm)": bore["diameter_mm"],
        "Passage length (mm)": bore["length_mm"],
        "Pressure drop (Pa)": flow.dp,
        "Poiseuille flow (L/min)": flow.rate * 60000,
        "Bulk speed (m/s)": flow.speed,
        "Peak speed (m/s)": 2 * flow.speed,
        "Reynolds number": flow.reynolds,
        "Peak Mach number": 2 * flow.speed / sound,
        "Wall shear (Pa)": shear,
        "Air density (kg/m³)": flow.density,
        "Dynamic viscosity (Pa s)": flow.viscosity,
        "Radial solver error (%)": 100 * error,
    }
    if bounds:
        metrics["Lower diameter flow (L/min)"] = samples["lower"].rate * 60000
        metrics["Upper diameter flow (L/min)"] = samples["upper"].rate * 60000
    checks = {
        "Bore schedule and both nominal STEP rims match": True,
        "Laminar and low-Mach limits": True,
        "Darcy pressure balance": True,
        "Second-order radial refinement and flow within 0.1%": True,
    }
    if flow.length < 10 * 2 * flow.radius:
        warnings.append(
            "Short passage. Inlet contraction, developing flow and outlet losses can dominate in a real installation."
        )
    engine = "Hagen–Poiseuille with radial finite-volume verification"
    if simulation:
        engine = (
            "OpenFOAM "
            + simulation["version"]
            + " icoFoam with Hagen–Poiseuille verification"
        )
        checks["OpenFOAM mesh, end time and Courant number"] = True
        checks.update(dict.fromkeys(simulation["errors"], True))
        metrics.update(
            {
                "OpenFOAM flow (L/min)": simulation["outflow_m3_s"] * 60000,
                "OpenFOAM flow error (%)": 100
                * simulation["errors"]["Volume flow vs Poiseuille"],
                "Maximum Courant number": simulation["max_courant"],
            }
        )
        table(
            output / "native-velocity.csv",
            ["radius_mm", "exact_m_s", "openfoam_axial_mean_m_s"],
            [
                (x * 1000, flow.profile(x), v)
                for x, v in zip(simulation["r_m"], simulation["u_m_s"], strict=True)
            ],
        )
        table(
            output / "native-pressure.csv",
            ["axis_mm", "exact_pa", "openfoam_radial_mean_pa"],
            [
                (x * 1000, flow.dp * (1 - x / flow.length), v)
                for x, v in zip(simulation["z_m"], simulation["p_pa"], strict=True)
            ],
        )
    (output / "plot.svg").write_text(
        plot(flow, bore, r, u, simulation), encoding="utf8"
    )
    return {
        "engine": engine,
        "metrics": metrics,
        "checks": checks,
        "warnings": warnings,
        "bore": bore,
        "grid": {
            "coarse_flow_m3_s": coarse,
            "fine_flow_m3_s": fine,
            "error_ratio": ratio,
        },
        "case": case,
        "openfoam": simulation,
        "assumptions": [
            f"Nominal bore {config['bore_id']} is open, smooth and straight, with fully developed flow along +Z and a stationary no-slip wall.",
            f"Dry air at {config['air_temperature_c']:g} °C and {config['outlet_absolute_pressure_pa']:g} Pa absolute. Ideal-gas density and Sutherland viscosity are held constant.",
            "Pressure drop covers only friction along the measured length. Diameter limits in the schedule are evaluated separately when available.",
        ],
        "limitations": [
            "One isolated passage. No external plenum, fastener, entry, exit, neighboring bores, leakage or printed surface roughness.",
            "This benchmark checks the idealized flow equations. Measure the actual bore and test the assembled system before choosing operating conditions.",
        ],
    }
