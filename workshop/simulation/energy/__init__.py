"""Sensible design-day energy budget linked to the checked architectural shell."""

import csv
import math
import tomllib
from dataclasses import dataclass

from ... import architecture
from ...parts.catalog import number, require, schema
from . import ep

KINDS = ("architecture", "building")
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


def _read_csv(source, name, required_cols):
    path = source / name
    require(path.is_file() and not path.is_symlink(), f"Missing checked schedule {name}")
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        require(
            set(required_cols.split()) <= set(reader.fieldnames or []),
            f"Incomplete {name}",
        )
        rows = list(reader)
        for row in rows:
            require(
                None not in row and None not in row.values(), f"Malformed row in {name}"
            )
        return rows


def _building_envelope(c, source, data):
    units = data.get("units", "mm")
    factor = 25.4 if units == "in" else 1.0
    raw_height = (data.get("building") or {}).get("wall_height")
    height_mm = float(raw_height) * factor if raw_height is not None else 2438.4
    require(
        math.isfinite(height_mm) and height_mm > 0,
        "Expected positive finite wall_height",
    )
    height = height_mm / 1000.0

    wall_rows = _read_csv(
        source,
        "walls.csv",
        "wall start_x_mm start_y_mm end_x_mm end_y_mm thickness_mm axis_length_mm",
    )
    require(wall_rows, "Expected exterior walls in walls.csv")
    parsed_walls = []
    seen = set()
    for row in wall_rows:
        uid = row["wall"]
        x1, y1 = float(row["start_x_mm"]), float(row["start_y_mm"])
        x2, y2 = float(row["end_x_mm"]), float(row["end_y_mm"])
        length_mm = float(row["axis_length_mm"])
        require(
            uid not in seen
            and all(math.isfinite(v) for v in (x1, y1, x2, y2, length_mm))
            and length_mm > 0,
            f"Invalid wall row in walls.csv: {uid}",
        )
        seen.add(uid)
        parsed_walls.append((uid, x1, y1, x2, y2, length_mm))

    xs = [v for _, x1, _, x2, _, _ in parsed_walls for v in (x1, x2)]
    ys = [v for _, _, y1, _, y2, _ in parsed_walls for v in (y1, y2)]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    width_m = (max_x - min_x) / 1000.0
    depth_m = (max_y - min_y) / 1000.0
    require(width_m > 0 and depth_m > 0, "Expected a non-degenerate building footprint")
    gross = width_m * depth_m

    rooms_path = source / "rooms.csv"
    net = gross
    if rooms_path.is_file() and not rooms_path.is_symlink():
        room_rows = _read_csv(source, "rooms.csv", "room net_m2")
        room_area = sum(float(row["net_m2"]) for row in room_rows)
        if math.isfinite(room_area) and room_area > 0:
            net = room_area
    volume = net * height

    opening_rows = _read_csv(source, "openings.csv", "id kind wall width_mm height_mm")
    openings_by_wall = {uid: [] for uid in seen}
    for row in opening_rows:
        host = row["wall"]
        require(host in seen, f"Opening {row['id']} refers to unknown wall {host}")
        op_w = float(row["width_mm"])
        op_h = float(row["height_mm"])
        require(
            math.isfinite(op_w) and math.isfinite(op_h) and op_w > 0 and op_h > 0,
            f"Invalid opening dimensions on {row['id']}",
        )
        openings_by_wall[host].append((row["kind"], op_w * op_h / 1e6))

    tol = 1e-3
    by_side = {}
    for uid, x1, y1, x2, y2, length_mm in parsed_walls:
        side = None
        if abs(y1 - y2) <= tol and abs(y1 - min_y) <= tol:
            side = "south"
        elif abs(x1 - x2) <= tol and abs(x1 - max_x) <= tol:
            side = "east"
        elif abs(y1 - y2) <= tol and abs(y1 - max_y) <= tol:
            side = "north"
        elif abs(x1 - x2) <= tol and abs(x1 - min_x) <= tol:
            side = "west"
        if side is not None:
            require(side not in by_side, f"Multiple exterior walls on {side} side")
            by_side[side] = (uid, length_mm)
    require(
        len(by_side) == 4,
        "Expected four continuous exterior walls on the building perimeter",
    )

    outline = [(0.0, 0.0), (width_m, 0.0), (width_m, depth_m), (0.0, depth_m)]
    walls = []
    details = []
    facade_h = 0.0
    for side in ("south", "east", "north", "west"):
        uid, length_mm = by_side[side]
        area = length_mm / 1000.0 * height
        wall_ops = openings_by_wall[uid]
        opaque = area - sum(a for _, a in wall_ops)
        require(opaque > 0, f"Opening area exceeds wall area on {uid}")
        parts = [("wall", opaque), *wall_ops]
        conductance = 0.0
        for kind, a in parts:
            u = c[kind.replace("-", "_") + "_u"]
            details.append(("ground", uid, kind, a, u, a * u))
            conductance += a * u
        facade_h += conductance
        walls.append(conductance / area)

    details.append(
        ("ground", "ceiling", "ceiling", gross, c["ceiling_u"], gross * c["ceiling_u"])
    )
    details.append(
        ("ground", "ground", "floor", gross, c["floor_u"], gross * c["floor_u"])
    )
    air = volume * c["air_changes_per_hour"] * 1.204 * 1006 / 3600
    zone = Zone(
        "Level1",
        "ground",
        outline,
        0.0,
        height,
        net,
        volume,
        walls,
        c["floor_u"],
        c["ceiling_u"],
        facade_h + gross * c["ceiling_u"] + air,
        gross * c["floor_u"],
    )
    return [zone], details


def envelope(c, source):
    raw = (source / "design.toml").read_bytes()
    data = tomllib.loads(raw.decode("utf-8-sig"))
    if data.get("kind") == "building":
        return _building_envelope(c, source, data)
    model = architecture.parse(data, raw)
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
