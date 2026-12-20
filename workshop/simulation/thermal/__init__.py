"""Opaque-wall transmission from measured architectural schedules."""

import csv
import itertools
import re
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from math import isclose, isfinite

from ...architecture.types import fields, ident, number
from ...parts.catalog import require
from . import elmer
from .plot import draw

KINDS = ("architecture", "building")
ENGINE = "Elmer"


@dataclass(frozen=True)
class Settings:
    inside_air_c: float
    outside_air_c: float
    inside_film_w_m2k: float
    outside_film_w_m2k: float
    substrate_w_mk: float
    insulation_w_mk: float

    @classmethod
    def read(cls, config):
        fields(config, cls.__annotations__)
        limits = {
            "inside_air_c": (-100, 100),
            "outside_air_c": (-100, 100),
            "inside_film_w_m2k": (0.1, 500),
            "outside_film_w_m2k": (0.1, 500),
            "substrate_w_mk": (0.001, 500),
            "insulation_w_mk": (0.001, 500),
        }
        return cls(**{k: number(v, k, *limits[k]) for k, v in config.items()})


@dataclass(frozen=True)
class Layer:
    name: str
    depth: float  # metres
    k: float  # W/(m K)


def _rows(source, name, columns):
    path = source / name
    require(
        path.is_file() and not path.is_symlink(), f"Missing checked schedule {name}"
    )
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        require(
            set(columns.split()) <= set(reader.fieldnames or []), f"Incomplete {name}"
        )
        for row in reader:
            require(
                None not in row and None not in row.values(), f"Malformed row in {name}"
            )
            yield row


def _positive(row, key):
    n = float(row[key])
    require(isfinite(n) and n > 0, f"Expected positive finite {key}")
    return n


def _groups(source):
    """Reconcile the projected outside area independently from rough openings."""
    insulation = {}
    for row in _rows(source, "finishes.csv", "level surface thickness_mm"):
        if row["surface"] == "insulation":
            key = ident(row["level"])
            require(key not in insulation, "Duplicate insulation thickness")
            insulation[key] = _positive(row, "thickness_mm")
    openings = defaultdict(float)
    for row in _rows(source, "openings.csv", "wall width_mm height_mm"):
        openings[row["wall"]] += (
            _positive(row, "width_mm") * _positive(row, "height_mm") / 1e6
        )
    groups = defaultdict(list)
    seen = set()
    levels = set()
    for row in _rows(
        source, "walls.csv", "id level kind length_mm thickness_mm height_mm net_m2"
    ):
        # Generated perimeter IDs append a wall number to the level identifier.
        uid = row["id"]
        require(
            uid not in seen and re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]{0,89}", uid),
            "Duplicate or invalid wall ID",
        )
        seen.add(uid)
        if row["kind"] == "partition":
            continue
        require(row["kind"] == "exterior", "Unexpected wall schedule category")
        level = ident(row["level"])
        levels.add(level)
        gross = _positive(row, "length_mm") * _positive(row, "height_mm") / 1e6
        area = _positive(row, "net_m2")
        require(
            isclose(area, gross - openings.get(uid, 0), abs_tol=1e-6),
            f"Opening area mismatch on {uid}",
        )
        thickness = _positive(row, "thickness_mm")
        depth = insulation.get(level, 0.0)
        require(depth <= thickness, f"Insulation exceeds the wall thickness on {uid}")
        groups[thickness, depth].append((uid, level, area))
    require(
        groups and openings.keys() <= seen,
        "Expected exterior walls and valid opening hosts",
    )
    require(
        insulation.keys() <= levels,
        "Insulation refers to an unknown exterior wall level",
    )
    return groups


def _building_height_mm(design):
    units = design.get("units", "mm")
    factor = 25.4 if units == "in" else 1.0
    raw = (design.get("building") or {}).get("wall_height")
    height_mm = float(raw) * factor if raw is not None else 2438.4
    require(isfinite(height_mm) and height_mm > 0, "Expected positive finite wall_height")
    return height_mm


def _building_groups(source, design):
    """Derive exterior wall assemblies from a single-storey building's checked schedules."""
    height_mm = _building_height_mm(design)
    walls = []
    seen = set()
    for row in _rows(
        source,
        "walls.csv",
        "wall start_x_mm start_y_mm end_x_mm end_y_mm thickness_mm axis_length_mm",
    ):
        uid = row["wall"]
        require(
            uid not in seen and re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]{0,89}", uid),
            "Duplicate or invalid wall ID",
        )
        seen.add(uid)
        x1, y1 = float(row["start_x_mm"]), float(row["start_y_mm"])
        x2, y2 = float(row["end_x_mm"]), float(row["end_y_mm"])
        require(
            all(isfinite(v) for v in (x1, y1, x2, y2)),
            f"Non-finite wall coordinates on {uid}",
        )
        thickness = _positive(row, "thickness_mm")
        length = _positive(row, "axis_length_mm")
        walls.append((uid, x1, y1, x2, y2, thickness, length))
    require(walls, "Expected exterior walls in walls.csv")
    xs = [v for _, x1, _, x2, _, _, _ in walls for v in (x1, x2)]
    ys = [v for _, _, y1, _, y2, _, _ in walls for v in (y1, y2)]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    require(max_x > min_x and max_y > min_y, "Expected a non-degenerate wall footprint")

    openings = defaultdict(float)
    for row in _rows(source, "openings.csv", "wall width_mm height_mm"):
        openings[row["wall"]] += (
            _positive(row, "width_mm") * _positive(row, "height_mm") / 1e6
        )
    require(openings.keys() <= seen, "Expected valid opening hosts")

    tol = 1e-3
    groups = defaultdict(list)
    for uid, x1, y1, x2, y2, thickness, length in walls:
        on_horiz = abs(y1 - y2) <= tol and (
            abs(y1 - min_y) <= tol or abs(y1 - max_y) <= tol
        )
        on_vert = abs(x1 - x2) <= tol and (
            abs(x1 - min_x) <= tol or abs(x1 - max_x) <= tol
        )
        if not (on_horiz or on_vert):
            continue
        gross = length * height_mm / 1e6
        area = gross - openings.get(uid, 0.0)
        require(isfinite(area) and area > 0, f"Opening area exceeds wall area on {uid}")
        substrate = 38.1
        depth = min(thickness, max(25.0, thickness - substrate))
        groups[thickness, depth].append((uid, "ground", area))
    require(groups, "Expected exterior walls on the building perimeter")
    return groups


def _profile(thickness, depth, s):
    layers = []
    if thickness > depth:
        layers.append(Layer("Substrate", (thickness - depth) / 1000, s.substrate_w_mk))
    if depth:
        layers.append(Layer("Insulation", depth / 1000, s.insulation_w_mk))
    r = (
        1 / s.inside_film_w_m2k
        + sum(v.depth / v.k for v in layers)
        + 1 / s.outside_film_w_m2k
    )
    flux = (s.inside_air_c - s.outside_air_c) / r
    temps = [s.inside_air_c - flux / s.inside_film_w_m2k]
    for v in layers:
        temps.append(temps[-1] - flux * v.depth / v.k)
    require(
        isclose(temps[-1], s.outside_air_c + flux / s.outside_film_w_m2k, abs_tol=1e-8),
        "Film balance failed",
    )
    return layers, 1 / r, flux, temps


def _analytical_nodes(temps):
    result = []
    for a, b in itertools.pairwise(temps):
        result.extend(a + (b - a) * i / elmer.CELLS for i in range(elmer.CELLS))
    return result + [temps[-1]]


def _verify(s, layers, flux, expected, actual):
    """Check all nodal temperatures, both air-film fluxes and both material faces."""
    n = len(expected)
    require(len(actual) == elmer.ROWS * n, "Elmer temperature count mismatch")
    errors = [abs(t - expected[i % n]) for i, t in enumerate(actual)]
    require(
        all(v <= 1e-4 for v in errors),
        "Elmer temperature differs from the resistance solution",
    )
    fluxes = []
    exterior = []
    for row in range(elmer.ROWS):
        values = actual[row * n : (row + 1) * n]
        fluxes.extend(
            [
                s.inside_film_w_m2k * (s.inside_air_c - values[0]),
                s.outside_film_w_m2k * (values[-1] - s.outside_air_c),
            ]
        )
        exterior.append(fluxes[-1])
        for j, layer in enumerate(layers):
            drop = values[j * elmer.CELLS] - values[(j + 1) * elmer.CELLS]
            fluxes.append(layer.k * drop / layer.depth)
    mismatch = max(abs(v - flux) for v in fluxes)
    require(
        mismatch <= 1e-4 + abs(flux) * 1e-5,
        "Elmer heat flux or film balance differs from closed form",
    )
    # Trapezoidal integral along the outside edge, divided by the strip height.
    fem_flux = sum((a + b) / 2 for a, b in itertools.pairwise(exterior)) / (
        len(exterior) - 1
    )
    return max(errors), mismatch, fem_flux


def _save(path, rows):
    with path.open("x", newline="", encoding="utf8") as f:
        writer = csv.writer(f, lineterminator="\n")
        for row in rows:
            writer.writerow(f"{v:.12g}" if type(v) is float else v for v in row)


def run(config, source, output, *, native=False):
    s = Settings.read(config)
    design_path = source / "design.toml"
    is_building = False
    if not (source / "finishes.csv").is_file() and design_path.is_file():
        design = tomllib.loads(design_path.read_text(encoding="utf-8-sig"))
        if design.get("kind") == "building":
            is_building = True
            groups = _building_groups(source, design)
    if not is_building:
        groups = _groups(source)
    walls = [
        [
            "wall",
            "level",
            "case",
            "area_m2",
            "wall_mm",
            "insulation_mm",
            "u_w_m2k",
            "outward_w_m2",
            "outward_w",
            "inside_face_c",
            "outside_face_c",
            "elmer_outward_w",
        ]
    ]
    nodes = [
        ["case", "node", "depth_mm", "y_mm", "analytical_c", "elmer_c", "difference_k"]
    ]
    resistances = [
        ["case", "layer", "resistance_m2k_w", "resistance_percent", "from_c", "to_c"]
    ]
    cases = []
    versions = set()
    errors = []
    for index, ((thickness, depth), faces) in enumerate(sorted(groups.items()), 1):
        name = f"wall-{index:02d}"
        layers, u, flux, temps = _profile(thickness, depth, s)
        boundaries = [s.inside_air_c, *temps, s.outside_air_c]
        paths = [
            ("Indoor film", 1 / s.inside_film_w_m2k),
            *((v.name, v.depth / v.k) for v in layers),
            ("Outdoor film", 1 / s.outside_film_w_m2k),
        ]
        for (label, r), (t1, t2) in zip(
            paths, itertools.pairwise(boundaries), strict=True
        ):
            resistances.append([name, label, r, r * u * 100, t1, t2])
        folder = output / name
        xs = elmer.write(folder, layers, s)
        expected = _analytical_nodes(temps)
        actual = []
        fem_flux = None
        if native:
            version, actual = elmer.solve(folder, len(xs))
            versions.add(version)
            dt, dq, fem_flux = _verify(s, layers, flux, expected, actual)
            errors.append((dt, dq))
        for i in range(len(xs) * elmer.ROWS):
            row, col = divmod(i, len(xs))
            nodes.append(
                [
                    name,
                    i + 1,
                    xs[col] * 1000,
                    row * elmer.SPACING_MM,
                    expected[col],
                    actual[i] if actual else "",
                    actual[i] - expected[col] if actual else "",
                ]
            )
        for uid, level, area in faces:
            walls.append(
                [
                    uid,
                    level,
                    name,
                    area,
                    thickness,
                    depth,
                    u,
                    flux,
                    area * flux,
                    temps[0],
                    temps[-1],
                    fem_flux * area if native else "",
                ]
            )
        cases.append(
            {
                "id": name,
                "area_m2": sum(v for _, _, v in faces),
                "u_w_m2k": u,
                "resistance_m2k_w": 1 / u,
                "flux_w_m2": flux,
                **({"elmer_flux_w_m2": fem_flux} if native else {}),
                "temperatures_c": temps,
                "layers": [
                    {"name": v.name, "mm": v.depth * 1000, "k_w_mk": v.k}
                    for v in layers
                ],
            }
        )
    area = sum(c["area_m2"] for c in cases)
    conductance = sum(c["u_w_m2k"] * c["area_m2"] for c in cases)
    total = sum(c["flux_w_m2"] * c["area_m2"] for c in cases)
    require(
        isclose(total, conductance * (s.inside_air_c - s.outside_air_c), abs_tol=1e-7),
        "Inconsistent wall heat balance",
    )
    _save(output / "wall-heat.csv", walls)
    _save(output / "resistances.csv", resistances)
    _save(output / "temperatures.csv", nodes)
    draw(
        output / "plot.svg",
        max(cases, key=lambda c: c["area_m2"]),
        s,
        area,
        total,
        conductance / area,
    )
    checks = {
        "Opening deductions reconcile to CAD net areas": True,
        "Layer resistances and both air films balance": True,
        "Wall totals match summed conductance times temperature difference": True,
    }
    metrics = {
        "Net opaque wall area (m²)": area,
        "Wall conductance (W/K)": conductance,
        "Area-weighted U-value (W/m²K)": conductance / area,
        "Outward heat flow (W)": total,
        "Lowest inside face (°C)": min(c["temperatures_c"][0] for c in cases),
    }
    engine = "Steady plane-wall thermal resistance"
    if native:
        require(len(versions) == 1, "Elmer version changed between wall cases")
        engine = f"ElmerSolver {versions.pop()} FEM with closed-form comparison"
        metrics["Elmer outward heat flow (W)"] = sum(
            c["elmer_flux_w_m2"] * c["area_m2"] for c in cases
        )
        metrics["Maximum FEM temperature error (K)"] = max(e[0] for e in errors)
        metrics["Maximum FEM flux error (W/m²)"] = max(e[1] for e in errors)
        checks["Every FEM node and each layer and film flux agree with closed form"] = (
            True
        )
    warnings = []
    if is_building:
        warnings.append(
            "Framed building wall cavity assumptions are conceptual for screening "
            "(38.1 mm sheathing/framing equivalent plus remaining thickness as insulation). "
            "Confirm actual stud depth, framing fraction and insulation R-value."
        )
    if any(not d for _, d in groups):
        warnings.append(
            "No modeled insulation on one or more levels. The whole wall depth there uses the substrate conductivity."
        )
    return {
        "engine": engine,
        "metrics": metrics,
        "checks": checks,
        "cases": cases,
        "warnings": warnings,
        "assumptions": [
            f"Uniform indoor air at {s.inside_air_c:g} °C and outdoor air at {s.outside_air_c:g} °C. Positive heat flow points outdoors.",
            f"Inside and outside film coefficients are {s.inside_film_w_m2k:g} and {s.outside_film_w_m2k:g} W/(m² K).",
            f"Inner substrate at {s.substrate_w_mk:g} W/(m K) and outer insulation at {s.insulation_w_mk:g} W/(m K), using scheduled thickness where present.",
            "The Elmer deck models a 100 mm high strip with adiabatic edges. It has the same one-dimensional heat flow as the analytical model.",
        ],
        "limitations": [
            "Steady opaque exterior walls only. Windows, doors, gables, floors, roofs, thermal bridges, wind leakage, solar gains and thermal storage are excluded.",
            "The example conductivities are assumptions. Confirm the actual layers and product data before relying on the estimate.",
            "This partial load cannot size heating or cooling equipment or establish code compliance.",
        ],
    }
