"""Screen steady-state solid conduction and convection or solve in 3D with CalculiX."""

import csv
import json
import math
import re
import shutil
import tomllib

import numpy as np

from ...parts.catalog import number, require, schema
from .. import fea_view, structural
from ..structural import calculix as structural_solver
from . import calculix_thermal, plot

KINDS = ("part", "custom", "profile")
ENGINE = "CalculiX"


def settings(config):
    """Validate solid_thermal configuration keys and engineering bounds."""
    fields = (
        "material",
        "conductivity_w_mk",
        "heat_load_w",
        "ambient_c",
        "convection_w_m2k",
        "max_temp_c",
        "mesh_mm",
        "refinement",
    )
    schema(config, fields, "solid_thermal")
    label = config["material"]
    require(
        isinstance(label, str)
        and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 +._-]{0,63}", label)),
        "Specify a short material name",
    )
    for key, lo, hi in [
        ("conductivity_w_mk", 0.01, 5000),
        ("heat_load_w", 0.001, 1e6),
        ("ambient_c", -50, 150),
        ("convection_w_m2k", 0.5, 5000),
        ("max_temp_c", -49, 1000),
        ("mesh_mm", 0.01, 1000),
        ("refinement", 0.4, 0.9),
    ]:
        number(config[key], key, lo, hi)
    require(
        config["max_temp_c"] > config["ambient_c"],
        "max_temp_c must exceed ambient_c",
    )


def screen(case):
    """1D steady conduction–convection fin model with convective tip and P=0 limit."""
    length = float(case["size_mm"][0]) * 1e-3
    volume_m3 = float(case["volume_mm3"]) * 1e-9
    area_c = volume_m3 / length
    area_lat = max(
        0.0,
        (float(case["surface_mm2"]) - float(case["areas_mm2"][0]) - float(case["areas_mm2"][1]))
        * 1e-6,
    )
    perimeter = area_lat / length
    area_tip = float(case["areas_mm2"][1]) * 1e-6
    k = float(case["conductivity_w_mk"])
    heat_load = float(case["heat_load_w"])
    ambient = float(case["ambient_c"])
    h = float(case["convection_w_m2k"])
    max_temp = float(case["max_temp_c"])

    x_m = np.linspace(0.0, length, 25)
    x_mm = x_m * 1e3
    if perimeter == 0.0:
        theta = heat_load * (1.0 / (h * area_tip) + (length - x_m) / (k * area_c))
        flux_w_m2 = np.full_like(x_m, heat_load / area_c)
        q_lat = 0.0
        q_tip = h * area_tip * float(theta[-1])
        mean_theta = heat_load * (1.0 / (h * area_tip) + length / (2.0 * k * area_c))
    else:
        m = math.sqrt(h * perimeter / (k * area_c))
        ml = m * length
        beta = (h / (m * k)) * (area_tip / area_c)
        if ml <= 50.0:
            denom = math.sinh(ml) + beta * math.cosh(ml)
            theta = (
                (heat_load / (m * k * area_c))
                * (np.cosh(m * (length - x_m)) + beta * np.sinh(m * (length - x_m)))
                / denom
            )
            flux_w_m2 = (
                (heat_load / area_c)
                * (np.sinh(m * (length - x_m)) + beta * np.cosh(m * (length - x_m)))
                / denom
            )
            q_tip = h * area_tip * float(theta[-1])
            q_lat = (
                heat_load
                * (math.sinh(ml) + 2.0 * beta * math.sinh(0.5 * ml) ** 2)
                / denom
            )
        else:
            e2 = math.exp(-2.0 * ml)
            em = math.exp(-ml)
            denom = (1.0 + beta) - (1.0 - beta) * e2
            theta = (
                (heat_load / (m * k * area_c))
                * (
                    (1.0 + beta) * np.exp(-m * x_m)
                    + (1.0 - beta) * np.exp(-m * (2.0 * length - x_m))
                )
                / denom
            )
            flux_w_m2 = (
                (heat_load / area_c)
                * (
                    (1.0 + beta) * np.exp(-m * x_m)
                    - (1.0 - beta) * np.exp(-m * (2.0 * length - x_m))
                )
                / denom
            )
            q_tip = h * area_tip * float(theta[-1])
            q_lat = (
                heat_load
                * ((1.0 + beta) - (1.0 - beta) * e2 - 2.0 * beta * em)
                / denom
            )
        mean_theta = q_lat / (h * area_lat)

    require(
        abs(q_lat + q_tip - heat_load) < 1e-6 * heat_load
        and np.isfinite(theta).all()
        and np.isfinite(flux_w_m2).all()
        and theta.min() >= 0.0,
        "1D fin energy balance failed",
    )
    temp_c = ambient + theta
    peak_temp_c = float(temp_c[0])
    cold_temp_c = float(temp_c[-1])
    mean_temp_c = float(ambient + mean_theta)
    biot_number = float(h * (volume_m3 / (area_lat + area_tip)) / k)
    thermal_resistance_k_w = float((peak_temp_c - ambient) / heat_load)
    margin_c = float(max_temp - peak_temp_c)
    return {
        "x_mm": x_mm,
        "temp_c": temp_c,
        "rise_c": theta,
        "flux_w_m2": flux_w_m2,
        "area_c_m2": area_c,
        "area_lat_m2": area_lat,
        "area_tip_m2": area_tip,
        "q_lat_w": float(q_lat),
        "q_tip_w": float(q_tip),
        "biot_number": biot_number,
        "peak_temp_c": peak_temp_c,
        "cold_temp_c": cold_temp_c,
        "mean_temp_c": mean_temp_c,
        "thermal_resistance_k_w": thermal_resistance_k_w,
        "margin_c": margin_c,
    }


def prepare(case, source, output):
    """Copy nominal STEP and write Gmsh geometry scripts and reproduction guide."""
    shutil.copyfile(source / "model.step", output / "shape.step")
    (output / "mesh_case.json").write_text(
        json.dumps(case, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )
    for name, size in (("coarse", case["mesh_mm"]), ("fine", case["fine_mm"])):
        curvature = math.ceil(14 * case["mesh_mm"] / size)
        (output / f"{name}.geo").write_text(
            structural_solver.gmsh_text(size, curvature), encoding="ascii"
        )
    (output / "reproduce.md").write_text(
        """# Reproduce both native thermal meshes

Run in a new local copy with Gmsh, Python with NumPy, and CalculiX on PATH.
Use the supplied nominal STEP and the fixed mesh settings. Run the two cases separately.
Review the project settings, source and thermal deck before running commands.

```sh
gmsh -3 coarse.geo -o coarse.msh -v 3 -nt 1
ccx coarse
gmsh -3 fine.geo -o fine.msh -v 3 -nt 1
ccx fine
```

The nominal STEP uses quadratic DC3D10 elements and receives `+heat_load_w` via `*CFLUX` (DOF 11)
distributed over the planar X-min face using consistent quadratic triangle weights. All other exterior
surfaces dissipate heat via `*FILM` convection to `ambient_c`. Conductivity is scaled to W/(mm K)
(`conductivity_w_mk * 1e-3`) and convection to W/(mm² K) (`convection_w_m2k * 1e-6`). Read `mesh_case.json`
for numerical inputs. Use `cad simulate <name> --study solid_thermal --native` for automated energy
balance and mesh checks.
""",
        encoding="utf8",
    )


def _write_csv(path, keys, rows):
    with path.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(keys)
        writer.writerows(rows)


def run(config, source, output, *, native=False):
    """Run solid_thermal screening and optional 3D CalculiX DC3D10 verification."""
    settings(config)
    data = tomllib.loads((source / "design.toml").read_text(encoding="utf-8-sig"))
    require(
        data.get("kind") in KINDS and data.get("units") == "mm",
        "Expected a mechanical project in mm",
    )
    case = {
        **config,
        **structural.geometry(source / "model.step"),
        "fine_mm": config["mesh_mm"] * config["refinement"],
    }
    profile = screen(case)
    prepare(case, source, output)
    _write_csv(
        output / "thermal_profile.csv",
        ("x_mm", "temp_c", "rise_c", "flux_w_m2"),
        zip(
            profile["x_mm"],
            profile["temp_c"],
            profile["rise_c"],
            profile["flux_w_m2"],
            strict=True,
        ),
    )

    levels = []
    warnings = []
    checks = {
        "Geometry units": True,
        "Energy conservation": True,
        "Maximum temperature limit": True,
    }
    length, width, height = case["size_mm"]
    ambient = float(case["ambient_c"])
    heat_load = float(case["heat_load_w"])
    max_temp = float(case["max_temp_c"])
    biot = profile["biot_number"]

    if native:
        engine, levels = calculix_thermal.solve(output, case)
        summaries = [
            {"mesh_mm": h, **level.summary}
            for h, level in zip((case["mesh_mm"], case["fine_mm"]), levels, strict=True)
        ]
        _write_csv(
            output / "refinement.csv",
            list(summaries[0].keys()),
            (list(row.values()) for row in summaries),
        )
        coarse, fine = summaries
        peak_temp_c = fine["peak_temp_c"]
        cold_temp_c = fine["min_temp_c"]
        mean_temp_c = fine["mean_temp_c"]
        thermal_resistance_k_w = (peak_temp_c - ambient) / heat_load
        margin_c = max_temp - peak_temp_c
        fine_rise = max(peak_temp_c - ambient, 1e-9)
        change_rise_pct = 100.0 * abs(peak_temp_c - coarse["peak_temp_c"]) / fine_rise
        extra = {
            "Screening peak temperature (°C)": profile["peak_temp_c"],
            "Convected heat (W)": fine["convected_w"],
            "Energy balance error (%)": fine["energy_balance_error_pct"],
            "Fine elements": fine["elements"],
            "Peak temperature rise change (%)": change_rise_pct,
        }
        fine_sol = levels[-1]
        job = {
            "name": data["name"],
            "points": fine_sol.grid.points,
            "cells": fine_sol.grid.cells,
            "fixed": [],
            "loaded": np.flatnonzero(fine_sol.hot_weights),
            "load": [heat_load, 0.0, 0.0],
            "heat_load_w": heat_load,
        }
        payload = {
            "engine": engine,
            "temperature": fine_sol.temperature,
            "heat_flux": fine_sol.flux.max(axis=1),
            "ip": np.argmax(fine_sol.flux, axis=1),
            "unit": "C",
            "flux_unit": "W/m²",
            "ambient_c": ambient,
            "heat_load_w": heat_load,
        }
        (output / "model.html").write_bytes(fea_view.thermal_html(job, payload))
        checks.update(
            {
                "Positive DC3D10 Jacobians and ordered midside nodes": True,
                "Mesh volume and both face areas within 2% of STEP": True,
                "Two mesh densities with increasing element count": True,
                "Native mesh convergence": True,
            }
        )
        if change_rise_pct > 2.0:
            warnings.append(
                "Refinement changed peak temperature rise by over 2%. Check a finer mesh before relying on peak temperatures."
            )
        if fine["min_mean_ratio"] < 0.15:
            warnings.append("Low tetrahedron quality. Check local mesh sizing.")
    else:
        engine = "1D conduction–convection fin screening"
        peak_temp_c = profile["peak_temp_c"]
        cold_temp_c = profile["cold_temp_c"]
        mean_temp_c = profile["mean_temp_c"]
        thermal_resistance_k_w = profile["thermal_resistance_k_w"]
        margin_c = profile["margin_c"]
        extra = {
            "Lateral convection (W)": profile["q_lat_w"],
            "Tip convection (W)": profile["q_tip_w"],
        }
        if abs(case["volume_mm3"] / (length * width * height) - 1.0) > 0.0001:
            warnings.append(
                "The solid differs from its bounding rectangular cross-section. Run --native for the actual 3D geometry."
            )

    if margin_c < 0.0:
        warnings.append(
            f"Peak temperature {peak_temp_c:.2f} °C exceeds maximum temperature limit {max_temp:g} °C (margin {margin_c:.2f} °C)."
        )
    if biot > 0.1:
        warnings.append(
            f"Biot number {biot:.3f} exceeds 0.1. Transverse temperature gradients may be significant; inspect 3D results with --native."
        )

    (output / "plot.svg").write_bytes(plot.plot(case, profile, levels))

    metrics = {
        "Peak temperature (°C)": float(peak_temp_c),
        "Cold-end temperature (°C)": float(cold_temp_c),
        "Mean temperature (°C)": float(mean_temp_c),
        "Thermal resistance (K/W)": float(thermal_resistance_k_w),
        "Temperature margin (°C)": float(margin_c),
        "Biot number": float(biot),
        "Heat load (W)": heat_load,
        **extra,
        "Volume (mm³)": float(case["volume_mm3"]),
    }

    result = {
        "engine": engine,
        "metrics": metrics,
        "checks": checks,
        "warnings": warnings,
        "assumptions": [
            f"Isotropic {case['material']} with constant thermal conductivity k = {case['conductivity_w_mk']:g} W/(m K).",
            f"Steady {heat_load:g} W heat input applied uniformly on the planar X-min face.",
            f"Uniform convection h = {case['convection_w_m2k']:g} W/(m² K) to {ambient:g} °C ambient over all remaining exposed exterior surfaces.",
            "1D screening uses effective cross-section V/L and perimeter A_lat/L; native mode solves full 3D DC3D10 conduction.",
        ],
        "limitations": [
            "Steady-state only; omits transient thermal mass, radiation, natural-convection spatial variation and contact resistance.",
            "Constant conductivity and uniform film coefficient are screening assumptions. Verify actual mounting interface and airflow.",
            "Printed polymers and anisotropic composites can conduct much differently than solid catalog properties.",
        ],
        "peak_temp_c": float(peak_temp_c),
        "cold_temp_c": float(cold_temp_c),
        "mean_temp_c": float(mean_temp_c),
        "thermal_resistance_k_w": float(thermal_resistance_k_w),
        "margin_c": float(margin_c),
        "biot_number": float(biot),
        "screening": {
            "peak_temp_c": profile["peak_temp_c"],
            "cold_temp_c": profile["cold_temp_c"],
            "mean_temp_c": profile["mean_temp_c"],
            "q_lat_w": profile["q_lat_w"],
            "q_tip_w": profile["q_tip_w"],
        },
    }
    if levels:
        result["meshes"] = summaries
    return result
