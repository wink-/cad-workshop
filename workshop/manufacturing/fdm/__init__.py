"""Rank six principal build directions on a validated print mesh."""

import csv
import json
import math
from dataclasses import fields
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import numpy as np

from ...parts.catalog import Profile, number, require, schema
from ...parts.inspection import triangles_3mf
from . import mesh
from .preview import draw

KINDS = ("custom", "part", "profile")
OPTIONS = {
    "overhang_deg": (1, 89),
    "infill_percent": (0, 100),
    "support_percent": (1, 100),
    "filament_diameter_mm": (1, 4),
    "density_g_cm3": (0.1, 10),
}


def evaluate(original, printer, config, direction, compensated, planar=True):
    triangles, _, _, yaw = mesh.place(original, mesh.AXES[direction], printer)
    volume, center, areas = mesh.moments(triangles)
    w, d, h = np.ptp(triangles, axis=(0, 1)).tolist()
    bed, underside = mesh.masks(triangles, areas, config["overhang_deg"])
    contact = abs(float(areas[bed, 2].sum()))
    margin = mesh.balance(triangles, bed, center)
    raw = mesh.supports(triangles, areas, underside)
    projected = abs(float(areas[underside, 2].sum()))
    layers = math.ceil((h - mesh.EPS) / printer.layer_mm)
    failures = []
    x, y, z = printer.build_mm
    if (
        w > x - 2 * printer.margin_mm + mesh.EPS
        or d > y - 2 * printer.margin_mm + mesh.EPS
    ):
        failures.append("bed")
    if layers * printer.layer_mm > z + mesh.EPS or layers < printer.min_layers:
        failures.append("layers")
    if not planar:
        failures.append("no CAD flat")
    elif contact < printer.line_width_mm**2:
        failures.append("contact")
    elif margin <= mesh.EPS:
        failures.append("balance")
    if compensated and not direction.startswith("z"):
        failures.append("correction")
    # First-order perimeter and solid-skin estimate, capped where shells overlap.
    lateral = np.linalg.norm(areas[:, :2], axis=1).sum()
    horizontal = np.abs(areas[:, 2]).sum()
    skin = min(
        volume,
        float(
            lateral * printer.wall + horizontal * printer.layer_mm * printer.min_layers
        ),
    )
    part = skin + (volume - skin) * config["infill_percent"] / 100
    support = raw * config["support_percent"] / 100
    mass_factor = config["density_g_cm3"] / 1000
    filament_area = math.pi * (config["filament_diameter_mm"] / 2) ** 2
    # Favor small support gaps, then contact, tipping resistance and short Z.
    stability = max(0, margin) / (max(0, margin) + float(center[2]))
    score = 100 * raw / (volume + raw) + 10 * (
        h / z + 1 - contact / (w * d) + 1 - stability
    )
    return {
        "orientation": direction,
        "yaw_deg": yaw,
        "width_mm": w,
        "depth_mm": d,
        "height_mm": h,
        "layers": layers,
        "contact_mm2": contact,
        "balance_margin_mm": margin,
        "overhang_projection_mm2": projected,
        "support_space_mm3": raw,
        "support_g": support * mass_factor,
        "part_g": part * mass_factor,
        "filament_g": (part + support) * mass_factor,
        "filament_m": (part + support) / filament_area / 1000,
        "score": round(score, 6) if not failures else None,
        "exclusions": " / ".join(failures),
    }


def schedule(path, rows, selected, best):
    def cell(value):
        if value is None:
            return ""
        return str(round(value, 6) if isinstance(value, float) else value)

    table = [[*rows[0], "selected", "recommended"]]
    for row in rows:
        table.append([cell(v) for v in [*row.values(), row is selected, row is best]])
    with path.open("w", encoding="utf8", newline="") as stream:
        csv.writer(stream).writerows(table)
    with path.open(encoding="utf8", newline="") as stream:
        require(
            len(rows) == 6 and list(csv.reader(stream)) == table,
            "Incorrect FDM schedule",
        )


def run(config, source, output):
    schema(config, [*OPTIONS, "orientation"], "FDM")
    forced = config["orientation"]
    require(forced in ("auto", *mesh.AXES), "Unknown FDM orientation")
    for key, bounds in OPTIONS.items():
        number(config[key], key, *bounds)
    record = json.loads((source / "checks.json").read_text(encoding="utf8"))
    require(
        isinstance(record, dict) and isinstance(record.get("profile"), str),
        "Missing printer profile",
    )
    schema(record.get("printer"), [f.name for f in fields(Profile)], "build printer")
    printer = Profile(**record["printer"])
    has_comp_bores = (
        record.get("part") is not None
        or bool(record.get("holes_mm"))
        or bool(record.get("through_bores"))
    )
    compensated = has_comp_bores and printer.hole_correction_mm != 0
    try:
        original = triangles_3mf(source / "print.3mf")
        volume = mesh.moments(original)[0]
        check = record["checks"]["3mf"]
        require(
            len(original) == check["triangles"]
            and math.isclose(check["volume_mm3"], volume, abs_tol=mesh.EPS),
            "3MF differs from build volume or facet count",
        )
    except (BadZipFile, ParseError, KeyError, TypeError) as exc:
        raise ValueError("Missing or invalid 3MF geometry or build evidence") from exc

    flat = mesh.flat_bases(source / "model.step")
    rows = [
        evaluate(original, printer, config, key, compensated, key in flat)
        for key in mesh.AXES
    ]
    eligible = [row for row in rows if not row["exclusions"]]
    rejected = [
        r["orientation"] + " (" + r["exclusions"] + ")" for r in rows if r["exclusions"]
    ]
    require(
        eligible,
        "No stable flat orientation in the usable volume. " + ", ".join(rejected),
    )
    best = min(eligible, key=lambda r: r["score"])
    selected = (
        best
        if forced == "auto"
        else next(r for r in rows if r["orientation"] == forced)
    )
    require(
        not selected["exclusions"],
        f"Cannot use {forced}. Excluded for {selected['exclusions']}",
    )
    direction = selected["orientation"]
    transformed, matrix, shift, _ = mesh.place(original, mesh.AXES[direction], printer)
    target = output / "oriented.3mf"
    mesh.write(target, transformed)
    checked = mesh.verify(target, original, matrix, shift, printer)

    schedule(output / "orientations.csv", rows, selected, best)
    draw(output / "preview.svg", checked, rows, selected, best, printer, config)
    warnings = []
    if rejected:
        warnings.append("Excluded orientations include " + ", ".join(rejected) + ".")
    if compensated:
        warnings.append(
            f"Preserved the build's {printer.hole_correction_mm:+g} mm bore diameter correction. Keep bores vertical and avoid applying the same correction twice."
        )
    if record["profile"] == "generic-pla":
        warnings.append(
            "The generic PLA profile is illustrative. Verify printer and filament settings."
        )
    estimate = record.get("estimate", {}).get("inputs", {})
    if (
        estimate.get("density_g_cm3", config["density_g_cm3"])
        != config["density_g_cm3"]
    ):
        warnings.append(
            "Density differs from the custom design estimate. FDM settings govern these results."
        )
    if selected is not best:
        warnings.append(
            f"Manual orientation {direction} overrides the lowest score at {best['orientation']}."
        )
    small_bores = 0
    if selected["support_space_mm3"] > 0:
        small_bores = mesh.small_horizontal_bores(source / "model.step", matrix)
        if small_bores > 0 and selected["support_g"] <= 1.0:
            warnings.append(
                f"Detected {small_bores} small horizontal bore(s) (<= 6 mm) that typically self-bridge cleanly in FDM without internal supports; review disabling internal hole supports in your slicer."
            )
        else:
            warnings.append(
                "Check bridges, support access, removal and enclosed gaps in the slicer."
            )
    if not direction.startswith("z"):
        warnings.append(
            "Horizontal bores may sag. Verify hole fit and strength for the new layer direction."
        )
    if (
        selected["balance_margin_mm"] < printer.wall
        or selected["contact_mm2"] < 0.05 * selected["width_mm"] * selected["depth_mm"]
    ):
        warnings.append(
            "Narrow first-layer contact or small balance margin. Check adhesion and tipping."
        )
    x, y, z = printer.build_mm
    metrics = {
        "Filament (g)": selected["filament_g"],
        "Filament (m)": selected["filament_m"],
        "Support (g)": selected["support_g"],
        "Support space (cm³)": selected["support_space_mm3"] / 1000,
        "Projected overhang (mm²)": selected["overhang_projection_mm2"],
        "Bed contact (mm²)": selected["contact_mm2"],
        "Balance margin (mm)": selected["balance_margin_mm"],
        "Layers": selected["layers"],
        "Eligible orientations": len(eligible),
        "Solid volume (mm³)": volume,
    }
    return {
        "metrics": {key: round(value, 6) for key, value in metrics.items()},
        "checks": {
            "Source mesh volume and triangle count match build": True,
            "Six principal orientations checked against CSV": True,
            "Planar STEP base, mesh contact and positive balance margin": True,
            "Centered 3MF within usable volume at Z zero": True,
            "Reopened manifold 3MF preserves all transformed facets and volume": True,
        },
        "assumptions": [
            f"Printer profile {record['profile']} reserves {printer.margin_mm:g} mm on each XY edge. Bed origin is the lower left corner.",
            f"Uniform solid density for balance. Shell estimate uses {printer.wall_lines} lines at {printer.line_width_mm:g} mm and {printer.min_layers} solid layers per horizontal face at {printer.layer_mm:g} mm.",
            f"Fill is {config['infill_percent']:g}% of the remaining core and {config['support_percent']:g}% of estimated support space above {config['overhang_deg']:g} degrees from vertical.",
            f"Filament diameter {config['filament_diameter_mm']:g} mm and density {config['density_g_cm3']:g} g/cm³. This estimate is independent of the custom design cost allowance.",
        ],
        "limitations": [
            "Six upright axes only. Score ignores surface finish, layer strength, warping and motion loads.",
            "Three vertical probes per overhang triangle can miss small obstructions. No bridging, support interface, purge, raft, brim or skin overlap correction.",
            "Geometry-only 3MF. Check scale, origin, material, actual supports, minimum walls, clearances and first layer in the slicer before printing.",
        ],
        "warnings": warnings,
        "profile": record["profile"],
        "usable_mm": [x - 2 * printer.margin_mm, y - 2 * printer.margin_mm, z],
        "recommendation": f"{best['orientation']} gives the lowest eligible score ({best['score']:.2f}), with {best['support_g']:.2f} g of estimated supports and {best['balance_margin_mm']:.2f} mm of static balance margin.",
        "selected": direction,
        "recommended": best["orientation"],
        "rotation": matrix.tolist(),
        "translation_mm": shift.tolist(),
        "small_horizontal_bores": small_bores,
        "orientations": rows,
    }
