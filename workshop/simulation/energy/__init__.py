"""Sensible design-day energy budget linked to the checked architectural shell."""

import csv
import math
import tomllib
from dataclasses import dataclass

from ... import architecture
from ...parts.catalog import number, require, schema
from . import ep

KINDS = ("architecture",)
ENGINE = "EnergyPlus"
LIMITS = {
    "winter_c": (-45, 15),
    "summer_c": (25, 50),
    "soil_c": (-10, 35),
    "heat_setpoint_c": (5, 26),
    "cool_setpoint_c": (18, 32),
    "wall_u": (0.03, 6),
    "ceiling_u": (0.03, 6),
    "floor_u": (0.03, 6),
    "window_u": (0.1, 7),
    "door_u": (0.1, 7),
    "overhead_door_u": (0.1, 7),
    "air_changes_per_hour": (0, 10),
    "equipment_w_m2": (0, 100),
    "heating_cop": (0.5, 10),
    "cooling_cop": (0.5, 10),
}


def validate(c):
    schema(c, LIMITS, "energy")
    for key, limits in LIMITS.items():
        number(c[key], key, *limits)
    require(
        c["winter_c"] < c["heat_setpoint_c"] < c["cool_setpoint_c"] < c["summer_c"],
        "Place the heating and cooling setpoints in ascending order between the design temperatures",
    )


@dataclass
class Zone:
    name: str
    level: str
    outline: list
    z: float
    height: float
    area: float
    volume: float
    walls: list
    floor_u: float
    roof_u: float
    outside_h: float
    soil_h: float


def envelope(c, source):
    raw = (source / "design.toml").read_bytes()
    model = architecture.parse(tomllib.loads(raw.decode("utf-8-sig")), raw)
    levels = list(model.levels.values())
    openings = model.tables["openings.csv"]
    offset_x, offset_y, *_ = levels[0].polygon.bounds
    zones = []
    details = []
    for i, level in enumerate(levels):
        net = model.tables["levels.csv"][i]["net_m2"]
        # Include the intermediate slab edge in the upper level's facade.
        extra = level.slab if i else 0
        height = (level.height + extra) / 1000
        gross = level.polygon.area / 1e6
        volume = level.interior.area * level.height / 1e9
        uncovered = gross - (
            levels[i + 1].polygon.area / 1e6 if i + 1 < len(levels) else 0.0
        )
        floor_u = 0.0 if i else c["floor_u"]
        roof_u = c["ceiling_u"] * max(0.0, uncovered) / gross
        walls = []
        facade_h = 0.0
        for row in model.tables["walls.csv"]:
            if row["level"] != level.id or row["kind"] != "exterior":
                continue
            wall = row["id"]
            area = row["length_mm"] / 1000 * height
            parts = [("wall", row["net_m2"] + row["length_mm"] * extra / 1e6)]
            parts.extend(
                (op["kind"], op["width_mm"] * op["height_mm"] / 1e6)
                for op in openings
                if op["wall"] == wall
            )
            require(
                math.isclose(sum(a for _, a in parts), area, abs_tol=1e-7),
                f"Wall and opening areas disagree at {wall}",
            )
            conductance = 0.0
            for kind, a in parts:
                u = c[kind.replace("-", "_") + "_u"]
                details.append((level.id, wall, kind, a, u, a * u))
                conductance += a * u
            facade_h += conductance
            walls.append(conductance / area)
        require(
            len(walls) == len(level.outline),
            "Expected one thermal surface per exterior wall",
        )
        if uncovered > 0:
            details.append(
                (
                    level.id,
                    "ceiling",
                    "ceiling",
                    uncovered,
                    c["ceiling_u"],
                    uncovered * c["ceiling_u"],
                )
            )
        if floor_u:
            details.append(
                (level.id, "ground", "floor", gross, floor_u, gross * floor_u)
            )
        air = volume * c["air_changes_per_hour"] * 1.204 * 1006 / 3600
        zones.append(
            Zone(
                f"Level{i + 1}",
                level.id,
                [
                    ((x - offset_x) / 1000, (y - offset_y) / 1000)
                    for x, y in level.outline
                ],
                (level.z - levels[0].z - extra) / 1000,
                height,
                net,
                volume,
                walls,
                floor_u,
                roof_u,
                facade_h + gross * roof_u + air,
                gross * floor_u,
            )
        )
    return zones, details


def budget(c, zones):
    """One-hour intervals. Compute both sides of a thermostat deadband."""
    rows = []
    for day in ("winter", "summer"):
        outdoor = c[day + "_c"]
        for hour in range(24):
            heat = cool = gains = 0.0
            for zone in zones:
                q = zone.area * c["equipment_w_m2"] if 8 <= hour < 18 else 0.0

                external = zone.outside_h * outdoor + zone.soil_h * c["soil_c"] + q
                h = zone.outside_h + zone.soil_h
                heat += max(0.0, h * c["heat_setpoint_c"] - external)
                cool += max(0.0, external - h * c["cool_setpoint_c"])
                gains += q
            rows.append((day, hour, outdoor, heat / 1000, cool / 1000, gains / 1000))
    return rows


def _csv(path, fields, rows):
    with path.open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(fields.split())
        for row in rows:
            writer.writerow([round(v, 8) if type(v) == float else v for v in row])


def _plot(path, rows, engine):
    from html import escape

    high = max(
        max(heat + cool, electric) for _, _, _, heat, cool, _, electric, *_ in rows
    )
    maximum = max(0.25, math.ceil(high * 4) / 4)
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1020 448" width="1020" height="448">',
        "<title>Hourly sensible loads and electricity for two synthetic design days</title>",
        '<rect width="1020" height="448" fill="#fff"/>',
        '<g font-family="DejaVu Sans, sans-serif" fill="#173449">',
    ]

    def label(x, y, text, size=13, anchor="start", weight=400):
        svg.append(
            f'<text x="{x}" y="{y}" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}">{escape(text)}</text>'
        )

    label(34, 36, "Hourly energy demand", 24, weight=700)
    label(986, 35, engine, 14, "end")
    label(
        34,
        62,
        "Two synthetic days at constant outdoor temperature. Hourly means in kW. Equipment runs 08:00–18:00.",
    )
    for x, color, text in (
        (34, "#be4f27", "Delivered heat"),
        (229, "#29799d", "Cooling removed"),
        (445, "#142f42", "Electricity including equipment"),
    ):
        svg.append(
            f'<rect x="{x}" y="84" width="24" height="{3 if x == 445 else 11}" fill="{color}"/>'
        )
        label(x + 31, 94, text)
    for i, title in enumerate(("Winter", "Summer")):
        block = rows[i * 24 : (i + 1) * 24]
        left = 70 + 495 * i
        label(left, 134, f"{title}   /   {block[0][2]:g} °C outside", 16, weight=700)
        for j in range(5):
            y = 350 - j * 47
            svg.append(f'<path d="M{left} {y}h408" stroke="#d8e3e8"/>')
            label(left - 8, y + 4, f"{maximum * j / 4:.2f}", 11, "end")
        points = []
        for hour, row in enumerate(block):
            x = left + 17 * hour
            y = 350
            for value, color in ((row[3], "#be4f27"), (row[4], "#29799d")):
                height = 188 * value / maximum
                y -= height
                svg.append(
                    f'<rect x="{x + 1}" y="{y:.3f}" width="15" height="{height:.3f}" fill="{color}"/>'
                )
            electric_y = 350 - 188 * row[6] / maximum
            points.extend([f"{x},{electric_y:.3f}", f"{x + 17},{electric_y:.3f}"])
        svg.append(
            '<polyline points="'
            + " ".join(points)
            + '" fill="none" stroke="#142f42" stroke-width="2.6"/>'
        )
        for hour in range(0, 25, 4):
            label(left + 17 * hour, 371, f"{hour:02d}:00", 11, "middle")
        label(
            left,
            410,
            f"{sum(r[6] for r in block):.2f} kWh electricity over 24 hours",
            16,
            weight=700,
        )
    svg.append("</g></svg>")
    path.write_text("\n".join(svg), encoding="utf8", newline="\n")


def run(config, source, output, *, native=False):
    validate(config)
    c = config
    zones, details = envelope(c, source)
    reference = budget(c, zones)
    rows = reference
    engine = "Steady-state sensible heat balance"
    checks = {
        "Net walls plus exterior rough openings reconcile": True,
        "Complete hourly energy balance for both days": True,
    }
    warnings = []
    if native:
        text, rows, zone_rows, version, count = ep.solve(c, zones, reference, output)
        engine = f"{ENGINE} {version}"
        checks.update(
            {
                "EnergyPlus finished with zero severe errors": True,
                "Every simulated surface matches its design area": True,
                "Hourly weather, units, equipment energy and thermostats checked": True,
            }
        )
        if count:
            warnings.append(
                f"EnergyPlus reported {count} warnings. Run model.idf separately to review the diagnostics."
            )
        _csv(
            output / "native-zones.csv",
            "day hour_start zone level mean_air_c heat_kwh cool_kwh equipment_kwh",
            zone_rows,
        )
    else:
        text = ep.idf(c, zones)
    (output / "model.idf").write_text(text, encoding="ascii", newline="\n")
    _csv(
        output / "envelope.csv",
        "level boundary assembly area_m2 u_w_m2k ua_w_k",
        details,
    )
    _csv(
        output / "zones.csv",
        "zone level net_m2 air_volume_m3 outside_with_air_w_k ground_w_k",
        ((z.name, z.level, z.area, z.volume, z.outside_h, z.soil_h) for z in zones),
    )
    hourly = []
    for row, base in zip(rows, reference, strict=True):
        electric = row[3] / c["heating_cop"] + row[4] / c["cooling_cop"] + row[5]
        require(
            all(math.isfinite(v) and v >= 0 for v in (*row[3:], electric)),
            "Invalid hourly load",
        )
        hourly.append((*row, electric, *base[3:5]))
    require(len(hourly) == 48, "Missing design-day hour")
    _csv(
        output / "hourly.csv",
        "day hour_start outside_c heat_kwh cool_kwh equipment_kwh electricity_kwh reference_heat_kwh reference_cool_kwh",
        hourly,
    )
    _plot(output / "plot.svg", hourly, engine)
    metrics = {
        "Conditioned net area (m²)": sum(z.area for z in zones),
        "Outdoor heat transfer including air (W/K)": sum(z.outside_h for z in zones),
        "Ground heat transfer (W/K)": sum(z.soil_h for z in zones),
        "Peak hourly heating (kW)": max(r[3] for r in rows),
        "Peak hourly cooling (kW)": max(r[4] for r in rows),
        "Peak hourly electricity (kW)": max(r[6] for r in hourly),
    }
    comparison = {}
    for day in ("Winter", "Summer"):
        hours = [row for row in hourly if row[0] == day.lower()]
        for key, k in (("heating", 3), ("cooling", 4), ("electricity", 6)):
            energy = sum(r[k] for r in hours)
            metrics[f"{day} {key} (kWh/day)"] = energy
            if native and k != 6:
                ref = sum(r[k + 4] for r in hours)
                comparison[day.lower() + "_" + key] = {
                    "reference_kwh": round(ref, 6),
                    "difference_kwh": round(energy - ref, 6),
                }
                if abs(energy - ref) > max(0.5, 0.1 * ref):
                    warnings.append(
                        f"{day} {key} differs from the steady-state estimate by {energy - ref:+.2f} kWh. Check envelope inputs and thermal response."
                    )
    assumptions = [
        f"Synthetic 24 h winter and summer days at {c['winter_c']:g} and {c['summer_c']:g} °C. Soil {c['soil_c']:g} °C. Setpoints {c['heat_setpoint_c']:g} to {c['cool_setpoint_c']:g} °C.",
        f"All {len(zones)} levels conditioned separately to flat ceilings. Interlevel surfaces adiabatic. Exterior openings contribute area-weighted U-values.",
        f"Outdoor air {c['air_changes_per_hour']:g} ACH. Equipment {c['equipment_w_m2']:g} W/m² net from 08:00 to 18:00, fully sensible.",
        f"Electricity includes equipment plus heating at COP {c['heating_cop']:g} and cooling at COP {c['cooling_cop']:g}.",
        "EnergyPlus uses equivalent 100 mm layers at 650 kg/m³ and 900 J/(kg K). The independent balance neglects thermal storage.",
    ]
    return {
        "engine": engine,
        "metrics": {k: round(v, 6) for k, v in metrics.items()},
        "assumptions": assumptions,
        "limitations": [
            "Screening scenarios only. Replace the example U-values, air leakage and temperatures. No annual, utility bill or equipment sizing claim.",
            "Excludes solar gain, ground dynamics, door cycling, occupants, moisture, bridges, fans and distribution losses.",
        ],
        "checks": checks,
        "warnings": warnings,
        "comparison": comparison,
    }
