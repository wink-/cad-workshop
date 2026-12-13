"""Trace a physical mesh or scan into a measured, editable extruded profile."""

import math
from pathlib import Path

import numpy as np
import shapely

from ...parts.catalog import require

UNITS = {"mm": 1, "in": 25.4, "m": 1000}
AXES = {"z": "xyz", "x": "yzx", "y": "zxy"}


def trace(path, *, mode, units, axis="z", slice_mm=None, tolerance_mm=0.25):
    """Return source-space mm coordinates. Axis selection is right handed."""
    from . import cloud, stl

    path = Path(path)
    require(
        path.is_file() and 0 < path.stat().st_size <= 128 * 1024**2,
        "Use a nonempty scan up to 128 MiB",
    )
    require(mode in ("stl", "cloud"), "Choose stl or cloud")
    require(units in UNITS, "Provide source units mm, in or m")
    require(axis in AXES, "Choose axis x, y or z")

    def finite(v):
        return type(v) in (int, float) and math.isfinite(v)

    require(
        finite(tolerance_mm) and tolerance_mm > 0,
        "Use a positive finite tolerance in mm",
    )
    require(
        slice_mm is None or finite(slice_mm), "Choose a finite slice coordinate in mm"
    )
    reader = stl if mode == "stl" else cloud
    samples, fmt = reader.load(path)
    samples = samples[..., ["xyz".index(c) for c in AXES[axis]]] * UNITS[units]
    require(
        np.isfinite(samples).all() and np.abs(samples).max() <= 1e9,
        "Check scan units and finite XYZ coordinates",
    )
    result = reader.reconstruct(samples, slice_mm, tolerance_mm)
    polygon = shapely.Polygon(result["outline_mm"])
    require(polygon.is_valid and polygon.area > 0, "Invalid traced profile")
    require(
        len(result["outline_mm"]) <= 512,
        "Over 512 outline vertices. Increase --tolerance-mm or isolate a simpler region.",
    )
    result.update(
        format=fmt,
        axis=axis,
        plane=AXES[axis][:2],
        source_units=units,
        tolerance_mm=tolerance_mm,
        profile_bounds_mm=list(polygon.bounds),
        width_mm=polygon.bounds[2] - polygon.bounds[0],
        depth_mm=polygon.bounds[3] - polygon.bounds[1],
    )
    return result


def example(path, mode="stl"):
    """Write a synthetic small part or a phone-scale scan for a local demonstration."""
    path = Path(path)
    require(mode in ("stl", "cloud"), "Choose stl or cloud")
    require(not path.exists(), "Choose an unused example path")
    if mode == "stl":
        from build123d import Box, Cylinder, Pos, export_stl

        plate = Box(80, 48, 6)
        for x in (-25, 25):
            plate = plate - (Pos(x, 0, 0) * Cylinder(4, 8))
        require(
            export_stl(plate, path, tolerance=0.01, angular_tolerance=0.1),
            "Example STL export failed",
        )
    else:
        outline = shapely.Polygon(
            [(0, 0), (80, 0), (80, 25), (48, 25), (48, 48), (0, 48)]
        )
        with path.open("x", encoding="utf8") as f:
            for x, y in outline.segmentize(2).exterior.coords:
                for z in (0, 2, 4, 6):
                    f.write(f"{x / 1000:.7f} {y / 1000:.7f} {z / 1000:.7f}\n")
    return path
