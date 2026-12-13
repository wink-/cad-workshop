"""Issue dimensioned nominal drawings from a verified catalog part."""

import hashlib
import json
from math import sqrt

from ...core import read_toml, valid_name
from ...parts import catalog, design, inspection
from ...parts.catalog import require
from . import book, exchange, model, plot

KINDS = ("part",)


def run(config, source, output):
    data = read_toml(source / "design.toml")
    record = json.loads((source / "checks.json").read_text(encoding="utf8"))
    require(isinstance(data.get("name"), str), "Expected a part name")
    name = data["name"]
    valid_name(name)
    require(
        record["sha256"]["design.toml"]
        == hashlib.sha256((source / "design.toml").read_bytes()).hexdigest(),
        "Drawing source and CAD revision differ. Rebuild the part.",
    )
    p = design.layout(data, catalog.Profile(**record["printer"]))
    s = model.spec(config, p)
    step = source / "model.step"
    inspection.step(step, p)
    digest = hashlib.sha256(step.read_bytes()).hexdigest()
    require(
        record["sha256"]["model.step"] == digest,
        "Nominal STEP does not match the build",
    )
    holes, dims = model.schedules(p, s)
    model.write_tables(output, holes, dims)
    pages = book.write(output, p, s, holes, name, digest[:12])
    plot.verify(output / "drawing.pdf", pages)
    z = exchange.write(output / "drawing.dxf", p, s, pages[0])
    exchange.verify(output / "drawing.dxf", p, pages[0], z)
    warnings = []
    worst = (
        max(s.tolerance(p, h) for h in p.holes)
        + 2 * sqrt(2) * s.coordinate_tolerance_mm
        + 2 * s.general_tolerance_mm
    )
    margin = p.min_web() - worst
    if margin < record["required_wall_mm"]:
        warnings.append(
            "The conservative tolerance allowance can consume the required web. Check minimum material and placement."
        )
    if p.part == "coupon" and p.dims["step_mm"] <= 2 * s.other_bore_tolerance_mm:
        warnings.append(
            "Adjacent gauge acceptance ranges touch or overlap. Record individual gauge diameters."
        )
    if len(pages[0].hole_labels) < len(holes):
        warnings.append(
            "Dense pattern. Use scheduled XY coordinates to locate untagged holes."
        )
    return {
        "metrics": {
            "Through bores": len(holes),
            "Thickness (mm)": p.height,
            "Drawing sheets": len(pages),
            "Linear dimensions": len(pages[0].dimensions),
            "Nominal minimum web (mm)": round(p.min_web(), 6),
            "Conservative web screen (mm)": round(margin, 6),
        },
        "checks": {
            "Nominal STEP size, volume and circular rims": True,
            "PDF media, vectors, dimensions, text and scale bar": True,
            "Drawing labels separated": True,
            "True-size DXF holes, profile, section and dimensions": True,
            "Acceptance schedules and SVG bore geometry": True,
        },
        "assumptions": [
            "Nominal finished dimensions in mm. Base Z = 0. X and Y originate at the blank center.",
            f"Review material is {s.material}. Confirm the specification.",
            "The coordinate tolerance applies independently to each axis. Reference dimensions follow the coordinate schedule.",
        ],
        "limitations": [
            "No thermal, tool or printer compensation. Confirm process capability, hole fit, stock and material.",
            "The web screen uses a conservative allowance. It does not certify form, head seating or assembly fit.",
            "Review the PDF and printed scale bar before use. CAD dimensions alone cannot certify a manufactured part.",
        ],
        "warnings": warnings,
        "scale": s.scale,
        "paper": s.paper,
        "section_y_mm": p.holes[0].y,
        "step_sha256": digest,
    }
