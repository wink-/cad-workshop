"""Engineering summaries and portable result tables for the cantilever study."""

import csv

import numpy as np

from ...parts.catalog import require
from .calculix import load_vector, locations, mises
from .plot import plot


def beam(case):
    """Euler–Bernoulli bending or uniaxial tension of the gross rectangular envelope."""
    length, width, height = case["size_mm"]
    f = case["load_n"]
    young = case["young_mpa"]
    x = np.linspace(0, length, 41)
    if case["direction"] == "-z":
        inertia = width * height**3 / 12
        u = f * x**2 * (3 * length - x) / (6 * young * inertia)
        s = f * (length - x) * (height / 2) / inertia
    else:
        s = np.full_like(x, f / (width * height))
        u = s * x / young
    require(
        u[-1] > 0 and np.isfinite(u).all() and np.isfinite(s).all(),
        "Invalid gross section response",
    )
    return x, u, s


def write_csv(path, keys, rows):
    with path.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(keys)
        writer.writerows(rows)


def fields(case, level, output, name, engine):
    from .. import fea_view

    grid = level.grid
    vm = mises(level.stress)
    xyz = locations(grid)
    imax = np.argmax(vm, axis=1)
    peak = vm[np.arange(len(vm)), imax]
    order = np.argsort(-peak, kind="stable")
    lower, upper = case["bounds"]
    length, _, height = case["size_mm"]
    band = min(length / 5, height)
    rows = []
    for elem in order[:25]:
        ip = imax[elem]
        x, y, z = xyz[elem, ip]
        zone = (
            "clamp"
            if x - lower[0] < band
            else "loaded"
            if upper[0] - x < band
            else "interior"
        )
        rows.append(
            [elem + 1, ip + 1, x, y, z, zone, peak[elem], *level.stress[elem, ip]]
        )
    keys = (
        "element",
        "integration_point",
        "x_mm",
        "y_mm",
        "z_mm",
        "zone",
        "von_mises_mpa",
        "sxx_mpa",
        "syy_mpa",
        "szz_mpa",
        "sxy_mpa",
        "sxz_mpa",
        "syz_mpa",
    )
    write_csv(output / "hotspots.csv", keys, rows)
    reactions = zip(grid.fixed, level.reactions, strict=True)
    write_csv(
        output / "reactions.csv",
        ("node", "x_mm", "y_mm", "z_mm", "fx_n", "fy_n", "fz_n"),
        ([i + 1, *grid.points[i], *v] for i, v in reactions),
    )
    point = rows[0]
    info = {
        "element": int(point[0]),
        "integration_point": int(point[1]),
        "xyz_mm": [float(v) for v in point[2:5]],
        "zone": point[5],
        "von_mises_mpa": float(point[6]),
        "boundary_band_mm": band,
    }
    mask = (xyz[:, :, 0] > lower[0] + band) & (xyz[:, :, 0] < upper[0] - band)
    if mask.any():
        info["interior_peak_mpa"] = float(vm[mask].max())
    job = {
        "name": name,
        "points": grid.points,
        "cells": grid.cells,
        "fixed": grid.fixed,
        "loaded": np.flatnonzero(grid.weights),
        "load": load_vector(case),
    }
    payload = {
        "ip": imax,
        "displacement": level.displacement,
        "stress": peak,
        "engine": engine,
    }
    (output / "model.html").write_bytes(fea_view.html(job, payload))
    return info


def report(case, engine, levels, output, name):
    stations = beam(case)
    x, u, s = stations
    write_csv(
        output / "beam.csv",
        ("distance_from_clamp_mm", "gross_displacement_mm", "gross_normal_stress_mpa"),
        zip(x, u, s, strict=True),
    )
    tip = float(u[-1])
    peak = float(s.max())
    reaction = case["load_n"]
    warnings = []
    length, width, height = case["size_mm"]
    assumptions = [
        f"Linear isotropic {case['material']} with E = {case['young_mpa']:g} MPa and Poisson ratio {case['poisson_ratio']:g}.",
        f"Fixed X-min end and {reaction:g} N total along {case['direction']} at X-max. Displacement is positive along the force.",
    ]
    limitations = [
        "Small-displacement static loading. No contact, buckling, fatigue, plasticity, safety factor or printed-layer effects.",
        "Material data and limits are illustrative. Verify the actual part, restraints and loading independently.",
    ]
    checks = {
        "Single valid STEP solid with two planar end regions": True,
        "Finite gross-section response": True,
    }
    result = {
        "engine": engine,
        "assumptions": assumptions,
        "limitations": limitations,
        "warnings": warnings,
        "checks": checks,
        "gross_tip_mm": tip,
        "gross_stress_mpa": peak,
        "volume_mm3": case["volume_mm3"],
        "dimensions_mm": case["size_mm"],
    }
    extra = {}
    if levels:
        summaries = [
            {"mesh_mm": h, **level.summary}
            for h, level in zip((case["mesh_mm"], case["fine_mm"]), levels, strict=True)
        ]
        write_csv(
            output / "refinement.csv",
            summaries[0].keys(),
            (row.values() for row in summaries),
        )
        result["meshes"] = summaries
        coarse, fine = summaries
        tip = fine["tip_displacement_mm"]
        peak = fine["peak_stress_mpa"]
        reaction = fine["reaction_n"]
        change_u = 100 * abs(tip - coarse["tip_displacement_mm"]) / tip
        change_s = 100 * abs(peak - coarse["peak_stress_mpa"]) / peak
        extra = {
            "Maximum displacement (mm)": fine["max_displacement_mm"],
            "Fine elements": fine["elements"],
            "Tip change (%)": change_u,
            "Peak stress change (%)": change_s,
        }
        result["hotspot"] = hotspot = fields(case, levels[1], output, name, engine)
        checks.update(
            {
                "Positive C3D10 Jacobians and ordered midside nodes": True,
                "Mesh volume and both face areas within 2% of STEP": True,
                "Two mesh densities with increasing element count": True,
                "Fixed DOFs and complete integration-point output": True,
                "Force and moment equilibrium on both meshes": True,
            }
        )
        assumptions.extend(
            [
                "The nominal STEP solid has straight-sided quadratic tetrahedra. End traction is distributed by consistent triangle loads.",
                "Tip displacement is the area-weighted mean on the loaded face. Stress is the largest sampled von Mises value on the finer mesh.",
                f"Peak at element {hotspot['element']}, point {hotspot['integration_point']}, XYZ ("
                + ", ".join(f"{v:.3f}" for v in hotspot["xyz_mm"])
                + ") mm.",
            ]
        )
        limitations.extend(
            [
                "Two meshes indicate sensitivity only. Point stresses at clamp edges and other singularities may never converge.",
                "Curved boundaries are faceted. Check mesh quality and refine near holes, restraints and load introductions.",
            ]
        )
        if hotspot["zone"] != "interior":
            warnings.append(
                "Peak stress is near a restrained or loaded end. Inspect that boundary condition for stress singularities."
            )
        if change_u > 2 or change_s > 10:
            warnings.append(
                "Refinement changed displacement by over 2% or stress by over 10%. Check a finer mesh before relying on these values."
            )
        if fine["min_mean_ratio"] < 0.15:
            warnings.append("Low tetrahedron quality. Check local mesh sizing.")
        if case["poisson_ratio"] > 0.45:
            warnings.append(
                "Nearly incompressible material. Check displacement for volumetric locking."
            )
    else:
        engine = (
            "Euler–Bernoulli gross-section estimate"
            if case["direction"] == "-z"
            else "Uniaxial gross-section estimate"
        )
        result["engine"] = engine
        assumptions.append(
            f"Constant solid rectangle spanning {length:g} mm with width {width:g} mm and thickness {height:g} mm."
        )
        limitations.append(
            "Only the STEP bounding dimensions enter the beam formula. It excludes holes, corner rounds, local stress concentration and shear deformation."
        )
        if abs(case["volume_mm3"] / (length * width * height) - 1) > 0.0001:
            warnings.append(
                "The solid differs from its bounding prism. Run --native for the actual geometry before judging stress or fit."
            )
        if length < 10 * height or length < 3 * width:
            warnings.append(
                "The shape is short or wide for a slender beam. Check three-dimensional response."
            )
    stress_ratio = peak / case["yield_mpa"]
    travel_ratio = tip / case["displacement_limit_mm"]
    if stress_ratio >= 1:
        warnings.append(
            "Stress reaches the specified yield level. The elastic model cannot predict post-yield behavior."
        )
    if travel_ratio > 1:
        warnings.append("The specified mean tip displacement limit is exceeded.")
    if tip / length > 0.05:
        warnings.append(
            "Predicted travel exceeds 5% of length. Recheck the small-displacement assumption."
        )
    result.update(
        tip_displacement_mm=tip,
        peak_stress_mpa=peak,
        reaction_n=reaction,
        yield_ratio=stress_ratio,
        displacement_ratio=travel_ratio,
    )
    result["metrics"] = {
        "Tip displacement (mm)": tip,
        ("Peak von Mises (MPa)" if levels else "Nominal normal stress (MPa)"): peak,
        "Reaction (N)": reaction,
        "Yield ratio": stress_ratio,
        "Displacement ratio": travel_ratio,
        "Volume (mm³)": case["volume_mm3"],
        **extra,
    }
    (output / "plot.svg").write_bytes(plot(case, stations, levels))
    return result
