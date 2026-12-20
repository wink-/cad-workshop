"""Screen a cantilever using its STEP envelope or solve the machined solid in 3D."""

import json
import math
import re
import shutil
import tomllib
from pathlib import Path

from ...parts.catalog import number, require, schema
from . import calculix, results

KINDS = ("part", "custom", "profile")
ENGINE = "CalculiX"


def settings(config):
    fields = (
        "material",
        "young_mpa",
        "poisson_ratio",
        "yield_mpa",
        "load_n",
        "direction",
        "mesh_mm",
        "refinement",
        "displacement_limit_mm",
    )
    schema(config, fields, "structural")
    label = config["material"]
    require(
        isinstance(label, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 +._-]{0,63}", label),
        "Specify a short material name",
    )
    require(config["direction"] in ("-z", "+x"), "Choose direction -z or +x")
    for key, lo, hi in [
        ("young_mpa", 0.1, 2e6),
        ("poisson_ratio", -0.49, 0.49),
        ("yield_mpa", 0.001, 1e6),
        ("load_n", 0.001, 1e7),
        ("mesh_mm", 0.01, 1000),
        ("refinement", 0.4, 0.9),
        ("displacement_limit_mm", 1e-8, 1e6),
    ]:
        number(config[key], key, lo, hi)
    require(
        config["yield_mpa"] < config["young_mpa"],
        "Check Young's modulus and yield units in MPa",
    )


def geometry(path):
    from build123d import GeomType, import_step

    require(path.is_file() and not path.is_symlink(), "Expected a local model.step")
    shape = import_step(path)
    require(
        shape.is_valid and len(shape.solids()) == 1,
        "Use one valid, continuous STEP solid",
    )
    solid = shape.solids()[0]
    bb = solid.bounding_box()
    lo, hi = list(bb.min), list(bb.max)
    length, width, height = bb.size
    require(min(bb.size) >= 0.05 and max(bb.size) <= 10000, "Check STEP size and units")
    areas = [0.0, 0.0]
    for face in solid.faces():
        if face.geom_type != GeomType.PLANE:
            continue
        box = face.bounding_box()
        for i, x in enumerate((lo[0], hi[0])):
            if max(abs(box.min.X - x), abs(box.max.X - x)) < 1e-5:
                areas[i] += face.area
    require(
        min(areas) > 1e-6,
        "Provide flat faces at both X extremes. Reorient curved or pointed ends (or use a flat-ended plate/coupon for cylindrical flanges/spacers) before analysis.",
    )
    return {
        "bounds": [lo, hi],
        "size_mm": [length, width, height],
        "areas_mm2": areas,
        "volume_mm3": solid.volume,
        "surface_mm2": solid.area,
    }


def prepare(case, source, output):
    shutil.copyfile(source / "model.step", output / "shape.step")
    shutil.copyfile(
        Path(__file__).with_name("mesh_to_inp.py"), output / "mesh_to_inp.py"
    )
    (output / "mesh_case.json").write_text(
        json.dumps(case, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )
    for name, size in (("coarse", case["mesh_mm"]), ("fine", case["fine_mm"])):
        curvature = math.ceil(14 * case["mesh_mm"] / size)
        (output / f"{name}.geo").write_text(
            calculix.gmsh_text(size, curvature), encoding="ascii"
        )
    (output / "reproduce.md").write_text(
        """# Reproduce both native meshes

Run in a new local copy with Gmsh, Python with NumPy, and CalculiX on PATH.
Use the supplied nominal STEP and the fixed mesh settings. Run the two cases separately.
Review the project settings, source and bridge before running commands.

```sh
gmsh -3 coarse.geo -o coarse.msh -nt 1
python mesh_to_inp.py coarse
ccx coarse
gmsh -3 fine.geo -o fine.msh -nt 1
python mesh_to_inp.py fine
ccx fine
```

The bridge writes CalculiX .inp files. Check U in mm, RF in N and integration-point S in MPa
in each .dat file. The nominal STEP is clamped on the planar X-min end. The total force acts
on the planar X-max end. Read mesh_case.json for the numerical inputs.
Use cad simulate with --native for automated reaction and mesh comparison checks.
""",
        encoding="utf8",
    )


def run(config, source, output, *, native=False):
    settings(config)
    data = tomllib.loads((source / "design.toml").read_text(encoding="utf-8-sig"))
    require(
        data.get("kind") in KINDS and data.get("units") == "mm",
        "Expected a mechanical project in mm",
    )
    case = {
        **config,
        **geometry(source / "model.step"),
        "fine_mm": config["mesh_mm"] * config["refinement"],
    }
    prepare(case, source, output)
    engine, levels = (
        calculix.solve(output, case) if native else ("Gross rectangular cantilever", [])
    )
    return results.report(case, engine, levels, output, data["name"])
