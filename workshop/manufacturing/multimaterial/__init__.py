"""Horizontal two-material partition of the checked, printer-specific mesh."""

import csv
import json
import math
import re

import numpy as np

from ... import core
from ...parts.catalog import number, require, schema
from ...parts.inspection import triangles_3mf
from . import package, partition

KINDS = ("part", "profile", "custom")


def settings(config):
    schema(config, ["cap_mm", "currency", "base", "cap"], "multimaterial")
    number(config["cap_mm"], "cap_mm", 0.01, 10000)
    require(
        isinstance(config["currency"], str)
        and re.fullmatch("[A-Z]{3}", config["currency"]),
        "Use a three-letter uppercase currency",
    )
    materials = []
    for role in ("base", "cap"):
        m = config[role]
        schema(
            m,
            [
                "name",
                "color",
                "polymer",
                "density_g_cm3",
                "filament_mm",
                "price_per_kg",
            ],
            role,
        )
        require(
            isinstance(m["name"], str)
            and re.fullmatch("[A-Za-z][A-Za-z0-9 ._-]{0,19}", m["name"])
            and m["name"].strip() == m["name"],
            f"Use a short name beginning with a letter for {role}",
        )
        require(
            isinstance(m["polymer"], str)
            and re.fullmatch("[A-Z][A-Z0-9+-]{0,11}", m["polymer"]),
            f"Use an uppercase polymer code for {role}",
        )
        require(
            isinstance(m["color"], str) and re.fullmatch("#[0-9a-fA-F]{6}", m["color"]),
            f"Set {role} color to #RRGGBB",
        )
        number(m["density_g_cm3"], "density_g_cm3", 0.1, 20)
        number(m["filament_mm"], "filament_mm", 0.5, 5)
        number(m["price_per_kg"], "price_per_kg", 0, 100000)
        materials.append(m | {"color": m["color"].upper()})
    require(
        materials[0]["name"].casefold() != materials[1]["name"].casefold()
        and materials[0]["color"] != materials[1]["color"],
        "Use distinct material names and display colors",
    )
    return materials


def source_mesh(source):
    design = core.read_toml(source / "design.toml")
    require(
        design.get("kind") in KINDS and design.get("units") == "mm",
        "Use a part, profile or custom print in millimeters",
    )
    report = json.loads((source / "checks.json").read_bytes())
    tri = triangles_3mf(source / "print.3mf")
    require(0 < len(tri) <= 65536, "Expected a print mesh with at most 65536 faces")
    volume = partition.check_shell(tri)
    low, high = tri.min(axis=(0, 1)), tri.max(axis=(0, 1))
    try:
        check = report["checks"]["3mf"]
        require(
            len(tri) == check["triangles"]
            and math.isclose(volume, check["volume_mm3"], abs_tol=1e-5, rel_tol=1e-9)
            and np.allclose(high - low, report["envelope_mm"], atol=0.01, rtol=0)
            and abs(low[2]) < 1e-6,
            "Source print volume, envelope or bed datum differs from the checked revision",
        )
        printer = report["printer"]
        number(printer["layer_mm"], "profile layer_mm")
        require(isinstance(printer["material"], str), "Missing printer material")
    except (KeyError, TypeError) as exc:
        raise ValueError(
            "Rebuild the source print to get its mesh and profile checks"
        ) from exc
    return tri, volume, printer


def schedule(path, materials, meshes, volumes, currency):
    rows = []
    for role, m, mesh, vol in zip(
        package.ROLES, materials, meshes, volumes, strict=True
    ):
        grams = vol * m["density_g_cm3"] / 1000
        length = vol / (math.pi * (m["filament_mm"] / 2) ** 2) / 1000
        rows.append(
            {
                "body": role,
                **m,
                "z_min_mm": float(mesh[:, :, 2].min()),
                "z_max_mm": float(mesh[:, :, 2].max()),
                "triangles": len(mesh),
                "volume_mm3": vol,
                "solid_g": grams,
                "solid_filament_m": length,
                "solid_cost": grams * m["price_per_kg"] / 1000,
                "currency": currency,
            }
        )
    with path.open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with path.open(encoding="utf8", newline="") as f:
        require(
            list(csv.DictReader(f))
            == [{k: str(v) for k, v in row.items()} for row in rows],
            "Material schedule readback failed",
        )
    return rows


def warnings_for(materials, printer, split, height):
    warnings = []
    layer = printer["layer_mm"]
    if any(m["polymer"] != printer["material"].upper() for m in materials):
        warnings.append(
            "A polymer differs from the source profile. Check adhesion, thermal compatibility and dimensional correction for both stocks."
        )
    if materials[0]["filament_mm"] != materials[1]["filament_mm"]:
        warnings.append("Different filament diameters require compatible feed paths.")
    if min(split, height - split) < layer - 1e-6:
        warnings.append(
            "One body is thinner than one nominal profile layer. Review the layer preview or change cap_mm."
        )
    if any(abs(z - round(z / layer) * layer) > 1e-5 for z in (split, height)):
        warnings.append(
            "The interface or print height falls between nominal profile layers. Check actual first-layer height and slicing."
        )
    return warnings


def run(config, source, output):
    from .preview import preview

    materials = settings(config)
    tri, volume, printer = source_mesh(source)
    height = float(tri[:, :, 2].max())
    z = height - config["cap_mm"]
    require(z + 1e-10 >= 0.01, "cap_mm must leave at least 0.01 mm of base above Z = 0")
    cut = partition.split(tri, z)
    path = output / "multimaterial.3mf"
    package.write(path, materials, cut.meshes)
    meshes = package.read(path, materials)
    volumes = partition.verify(tri, z, cut, meshes)
    rows = schedule(
        output / "materials.csv", materials, meshes, volumes, config["currency"]
    )
    span = np.ptp(tri, axis=(0, 1)).tolist()
    (output / "preview.svg").write_text(
        preview(rows, meshes, span, cut.interface), encoding="utf8"
    )
    return {
        "metrics": {
            "Solid equivalent (g)": sum(row["solid_g"] for row in rows),
            "Material interface Z (mm)": z,
            "Contact area (mm²)": cut.interface.area,
            "Base volume (mm³)": volumes[0],
            "Cap volume (mm³)": volumes[1],
            "Source print volume (mm³)": volume,
            "Solid filament equivalent (m)": sum(
                row["solid_filament_m"] for row in rows
            ),
            f"Solid stock cost ({config['currency']})": sum(
                row["solid_cost"] for row in rows
            ),
        },
        "bodies": rows,
        "source_envelope_mm": span,
        "checks": {
            "Source print mesh matches checked volume, envelope and bed datum": True,
            "3MF Core materials, colors and two components in a single build item": True,
            "lib3mf strict import and manifold orientation": True,
            "Two connected, closed bodies in opposite half-spaces": True,
            "Interface triangles match exactly with opposing normals and no gaps": True,
            "Every original exterior face, bounds and total print volume preserved": True,
            "Material schedule readback": True,
        },
        "assumptions": [
            "Source print.3mf is authoritative, including any printer-specific compensation. XYZ and millimeters are retained.",
            f"The cap extends {config['cap_mm']:g} mm down from the top. The split is measured from Z = 0 in the original orientation.",
            f"Layer alignment uses the source profile's nominal {printer['layer_mm']:g} mm spacing as a reference only.",
            "Mass, round filament length and cost assume fully solid material at the entered densities and prices.",
        ],
        "limitations": [
            "Import multimaterial.3mf at 100% as one multipart model. Confirm both bodies remain in place and assign their materials manually if needed.",
            "No slicer settings, tool changes, temperatures or machine instructions are encoded. Verify actual layer boundaries, purge, supports and usage in the slicer.",
            "Infill, waste, labor, machine time and taxes are excluded. Check material compatibility, bond strength, shrinkage, clearances and cooled dimensions on a physical sample.",
        ],
        "warnings": warnings_for(materials, printer, z, height),
    }
