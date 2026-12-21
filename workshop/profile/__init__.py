"""One editable flat pattern shared by tracing, measurement and fabrication."""

import json
import math
import os
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .. import apps, core, revisions
from ..parts.catalog import number, profile, require, schema
from ..parts.design import Hole

FILES = (
    "design.toml",
    "review.svg",
    "model.html",
    "model.step",
    "print.3mf",
    "print.stl",
    "print.md",
    "profile.dxf",
)


def source(name, outline_mm, holes_mm, thickness_mm, profile_name="generic-pla"):
    """Store actual coordinates, with uniform XY scaling independent of thickness."""
    core.valid_name(name)
    core.valid_name(profile_name)

    def table(rows, count):
        entries = []
        for row in rows:
            require(len(row) == count, "Expected XY vertices and XYD bores")
            entries.append(
                json.dumps([number(n, "dimension", -10000, 10000) for n in row])
            )
        return "[\n  " + ",\n  ".join(entries) + ",\n]" if entries else "[]"

    return (
        "# Nominal mm. Confirm optical or mesh estimates against physical measurements.\n"
        f'name = "{name}"\nkind = "profile"\nunits = "mm"\nprofile = "{profile_name}"\n'
        "# XY scale includes hole centers and diameters. Thickness is independent.\n"
        f"scale = 1.0\nthickness_mm = {number(thickness_mm, 'thickness_mm')}\n\n"
        "# Outer XY vertices in order. The final edge closes automatically.\n"
        f"outline_mm = {table(outline_mm, 2)}\n\n"
        "# One [center X, center Y, diameter] per through hole.\n"
        f"holes_mm = {table(holes_mm, 3)}\n"
    )


def starter(name):
    return source(
        name,
        [[0, 0], [80, 0], [80, 28], [68, 40], [12, 40], [0, 28]],
        [[12, 15, 5], [68, 15, 5], [40, 22, 12]],
        4,
    )


@dataclass
class Plate:
    """Layout shared by the mechanical extrusion and mesh inspection functions."""

    polygon: list
    holes: tuple
    height: float
    width: float
    depth: float
    volume: float
    info: dict
    mesh_holes: tuple | None = None

    def for_mesh(self):
        if self.mesh_holes is None or self.mesh_holes == self.holes:
            return self
        from dataclasses import replace

        old_holes = sum(math.pi * (h.diameter / 2) ** 2 for h in self.holes)
        new_holes = sum(math.pi * (h.diameter / 2) ** 2 for h in self.mesh_holes)
        mesh_vol = self.volume + (old_holes - new_holes) * self.height
        return replace(self, holes=self.mesh_holes, volume=mesh_vol)


def resolve(data):
    from shapely import Point, Polygon
    from shapely.geometry.polygon import orient

    require(
        isinstance(data, dict)
        and data.get("kind") == "profile"
        and data.get("units") in ("mm", "in"),
        "Use kind=profile and units=mm or units=in",
    )
    source_units = data["units"]
    unit_scale = 25.4 if source_units == "in" else 1.0
    if source_units == "in":
        for stem in ("thickness", "outline", "holes"):
            require(
                not (f"{stem}_in" in data and f"{stem}_mm" in data),
                f"Specify either {stem}_in or {stem}_mm, not both",
            )
        t_key = "thickness_in" if "thickness_in" in data else "thickness_mm"
        o_key = "outline_in" if "outline_in" in data else "outline_mm"
        h_key = "holes_in" if "holes_in" in data else "holes_mm"
        t_scale = 25.4 if t_key.endswith("_in") else 1.0
        o_scale = 25.4 if o_key.endswith("_in") else 1.0
        h_scale = 25.4 if h_key.endswith("_in") else 1.0
    else:
        t_key, o_key, h_key = "thickness_mm", "outline_mm", "holes_mm"
        t_scale = o_scale = h_scale = 1.0
    schema(
        data,
        ["kind", "name", "units", "profile", "scale", t_key, o_key, h_key],
        "profile",
    )
    require(
        isinstance(data["name"], str) and isinstance(data["profile"], str),
        "Expected project and printer names",
    )
    core.valid_name(data["name"])
    printer = profile(data["profile"])
    factor = number(data["scale"], "scale", 0.000001, 10000)
    thickness = number(number(data[t_key], t_key, 0.01) * t_scale, "thickness_mm", 0.01)
    require(
        thickness + 1e-8 >= printer.min_layers * printer.layer_mm,
        "Thickness below the minimum layer count",
    )

    def rows(key, cols, limit, mult):
        rows = data[key]
        require(
            isinstance(rows, list) and len(rows) <= limit,
            f"Supply up to {limit} entries in {key}",
        )
        for row in rows:
            require(
                isinstance(row, list) and len(row) == cols,
                f"Expected {cols} numbers per {key} entry",
            )
            yield [
                number(number(n, key, -10000, 10000) * factor * mult, key, -10000, 10000)
                for n in row
            ]

    outline = list(rows(o_key, 2, 513, o_scale))
    if outline and outline[0] == outline[-1]:
        outline.pop()
    require(3 <= len(outline) <= 512, "Supply 3 to 512 outline vertices")
    require(
        all(
            math.dist(a, b) >= 0.01 - 1e-8
            for a, b in zip(outline, outline[1:] + outline[:1])
        ),
        "Each outline edge must be at least 0.01 mm long",
    )
    shape = Polygon(outline)
    require(
        shape.is_valid and shape.area > 0,
        "The outline must be a simple polygon without crossings",
    )
    ox, oy, xmax, ymax = shape.bounds
    w, d = xmax - ox, ymax - oy
    usable = [
        span - (2 * printer.margin_mm if i < 2 else 0)
        for i, span in enumerate(printer.build_mm)
    ]
    for axis, size, limit in zip("XYZ", [w, d, thickness], usable, strict=True):
        require(
            size <= limit + 1e-8,
            f"Exceeds usable printer {axis} dimension of {limit:g} mm",
        )
    core_area = shape.buffer(-printer.wall / 2 + 1e-5)
    require(
        not core_area.is_empty and core_area.geom_type == "Polygon",
        "Profile too thin or pinched for the required wall",
    )
    holes = []
    gaps = []
    for i, (x, y, diameter) in enumerate(rows(h_key, 3, 96, h_scale), 1):
        number(diameter, "diameter", 0.01)
        center = Point(x, y)
        require(shape.contains(center), f"Hole {i} lies outside the profile")
        gap = shape.exterior.distance(center) - diameter / 2
        require(
            gap + 1e-7 >= printer.wall,
            f"Hole {i} needs {printer.wall:g} mm to the edge",
        )
        gaps.append(gap)
        for j, prior in enumerate(holes, 1):
            gap = math.hypot(x - prior.x, y - prior.y) - (diameter + prior.diameter) / 2
            require(
                gap + 1e-7 >= printer.wall,
                f"Holes {i} and {j} need {printer.wall:g} mm of material between them",
            )
            gaps.append(gap)
        holes.append(Hole(x, y, diameter))
    area = shape.area - sum(math.pi * (h.diameter / 2) ** 2 for h in holes)
    require(area > 0, "No remaining profile material")
    mesh_holes = None
    bore_comp = 0.0
    if holes and printer.hole_correction_mm != 0:
        bore_comp = printer.hole_correction_mm
        comp = []
        for i, h in enumerate(holes, 1):
            d_mesh = number(h.diameter + bore_comp, "mesh bore diameter", 0.01)
            require(
                shape.exterior.distance(Point(h.x, h.y)) - d_mesh / 2 + 1e-7 >= 0.0,
                f"Compensated hole {i} extends outside the profile",
            )
            comp.append(Hole(h.x, h.y, d_mesh))
        mesh_holes = tuple(comp)
    limits_msg = (
        f"Nominal STEP/DXF outline; print.3mf/print.stl include {bore_comp:+g} mm bore diameter compensation. Confirm outline, bore fit, thin tips, thickness, scale and material against the original."
        if bore_comp != 0
        else "Nominal flat extrusion. Confirm the outline, bore fit, thin tips, thickness, scale and material against the original."
    )
    info = {
        "name": data["name"],
        "kind": "profile",
        "units": "mm",
        "scale": factor,
        "profile": data["profile"],
        "printer": asdict(printer),
        "envelope_mm": [round(n, 8) for n in [w, d, thickness]],
        "outline_mm": outline,
        "holes_mm": [[h.x, h.y, h.diameter] for h in holes],
        "thickness_mm": thickness,
        "usable_bed_mm": usable,
        "required_wall_mm": printer.wall,
        "min_hole_web_mm": round(min(gaps), 6) if gaps else None,
        "area_mm2": round(area, 6),
        "volume_mm3": round(area * thickness, 6),
        "limits": limits_msg,
    }
    if source_units == "in":
        info["source_units"] = "in"
    if bore_comp != 0:
        info["bore_compensation_mm"] = bore_comp
        info["mesh_holes_mm"] = [[h.x, h.y, h.diameter] for h in mesh_holes]
    # Ensure the extrusion grows along +Z regardless of input winding.
    vertices = list(orient(shape, sign=1.0).exterior.coords)[:-1]
    return Plate(vertices, tuple(holes), thickness, w, d, area * thickness, info, mesh_holes=mesh_holes)


def inputs(folder, paper=None, scale=None):
    raw, data = revisions.source(folder)
    return raw, resolve(data)


def draw(stage, plate):
    from ..parts.geometry import export
    from .exchange import drawing

    export(stage, plate, plate.for_mesh())
    drawing(stage, plate)


def report(stage, plate):
    from .exchange import inspect

    return plate.info | {"checks": inspect(stage, plate)}


def build(folder):
    return revisions.publish(
        folder, "profile", inputs, draw, report, FILES, None, None, None
    )


def validate(folder):
    return revisions.validate(folder, "profile", inputs, report, FILES)


def handoff(folder, launch, as_json=False):
    dest, report = validate(folder)
    path = dest / "print.3mf"
    if as_json:
        print(
            json.dumps(
                core.public_cli(
                    {
                        "project": folder.name,
                        "directory": dest,
                        "file": path,
                        "profile": report.get("profile"),
                        "opened": bool(launch),
                    }
                ),
                indent=2,
            )
        )
    else:
        print((dest / "print.md").read_text(encoding="utf8"))
        print(core.public_path(path))
    if launch:
        tool = os.environ.get("CAD_SLICER") or apps.locate("prusaslicer")
        require(
            tool and Path(tool).is_file(),
            "Install PrusaSlicer or set CAD_SLICER to the slicer executable.",
        )
        subprocess.Popen([tool, str(path)])
