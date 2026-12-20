"""Flat stock and accessible feature planning in a common work coordinate system."""

import csv
import json
import tomllib
from dataclasses import dataclass, replace

from shapely import Polygon

from ... import profile
from ...parts import catalog, design
from ...parts.catalog import number, require, schema

KINDS = ("profile", "part")
LIMITS = {
    "margin_x_mm": (0.1, 500),
    "margin_y_mm": (0.1, 500),
    "backing_mm": (1, 200),
    "skin_mm": (0.05, 10),
    "breakthrough_mm": (0.01, 5),
    "minimum_web_mm": (0.1, 100),
    "tool_diameter_mm": (0.1, 50),
    "flute_mm": (0.1, 250),
    "stickout_mm": (0.1, 300),
    "holder_diameter_mm": (1, 250),
    "minimum_bore_gap_mm": (0.01, 10),
    "clamp_overlap_mm": (1, 100),
    "clamp_overhang_mm": (1, 200),
    "clamp_length_mm": (1, 500),
    "clamp_height_mm": (1, 200),
    "clearance_mm": (0.1, 100),
    "clearance_plane_mm": (0.1, 500),
}


@dataclass
class Setup:
    part: profile.Plate | design.Layout
    translation: tuple
    holes: tuple
    stock: tuple
    clamps: tuple
    perimeter_depth: float
    bore_depth: float
    clearance: dict


def layout(source):
    data = tomllib.loads((source / "design.toml").read_text(encoding="utf-8-sig"))
    require(data.get("kind") in KINDS, "CNC requires a flat profile or catalog part")
    if data["kind"] == "profile":
        return profile.resolve(data)
    checked = json.loads((source / "checks.json").read_text(encoding="utf8"))
    return design.layout(data, catalog.profile(checked["profile"]))


def plan(c, part):
    schema(c, LIMITS, "CNC")
    for key, limits in LIMITS.items():
        number(c[key], key, *limits)
    mx, my = c["margin_x_mm"], c["margin_y_mm"]
    w, d, h = part.width + 2 * mx, part.depth + 2 * my, part.height
    tool, clear = c["tool_diameter_mm"], c["clearance_mm"]
    overlap, over = c["clamp_overlap_mm"], c["clamp_overhang_mm"]
    length = c["clamp_length_mm"]
    if part.polygon:
        polygon = Polygon(part.polygon)
        require(
            polygon.equals(polygon.convex_hull),
            f"Re-entrant profile corner has zero internal radius. A round tool requires at least {tool / 2:g} mm. Review a revised design.",
        )
        x0, y0, *_ = polygon.bounds
    else:
        x0, y0 = -part.width / 2, -part.depth / 2
    dx, dy = mx - x0, my - y0
    holes = tuple(replace(hole, x=hole.x + dx, y=hole.y + dy) for hole in part.holes)
    require(length <= d, "Clamp contact length exceeds stock depth")
    clamps = tuple(
        (x, (d - length) / 2, over + overlap, length) for x in (-over, w - overlap)
    )
    require(c["flute_mm"] <= c["stickout_mm"], "Flute cannot exceed stickout")
    require(c["holder_diameter_mm"] >= tool, "Holder diameter must cover the tool")
    side = mx - overlap - tool
    require(side >= clear, "Outside groove too close to a clamp. Increase X margin.")
    require(my - tool >= clear, "Insufficient stock along Y outside the groove")
    plane = c["clearance_plane_mm"] - c["clamp_height_mm"]
    require(plane >= clear, "Clearance plane too low above clamps")
    outer = h - c["skin_mm"]
    require(outer > 0.01, "Retaining skin consumes part thickness")
    bore = h + c["breakthrough_mm"]
    deep = bore if holes else outer
    reach = c["flute_mm"] - deep
    require(
        reach >= 0,
        f"Insufficient flute length for {deep:g} mm depth (raise flute_mm and stickout_mm in src/manufacturing/cnc.toml)",
    )
    residual = c["backing_mm"] - (c["breakthrough_mm"] if holes else 0.0)
    require(residual >= clear, "Through bores leave too little backing")
    holder_z = c["stickout_mm"] - deep
    require(
        holder_z >= clear,
        "Insufficient tool projection below holder for stock clearance",
    )
    # Conservative outer bounds of any cutter center and the deepest operation.
    gap_xy = mx - overlap - (tool + c["holder_diameter_mm"]) / 2
    gap_z = holder_z - c["clamp_height_mm"]
    require(
        max(gap_xy, gap_z) >= clear,
        "Holder envelope too close to clamp envelopes in both X and Z",
    )
    data = {
        "Spare flute length (mm)": reach,
        "Backing below deepest cut (mm)": residual,
        "Tool to clamp X gap (mm)": side,
        "Stock outside groove along Y (mm)": my - tool,
        "Holder to stock Z gap (mm)": holder_z,
        "Holder to clamps X gap (mm)": gap_xy,
        "Holder to clamps Z gap (mm)": gap_z,
        "Clearance plane above clamps (mm)": plane,
    }
    if holes:
        web = (
            part.min_web(upper=True)
            if isinstance(part, design.Layout)
            else part.info["min_hole_web_mm"]
        )
        require(web >= c["minimum_web_mm"], "Insufficient web beside or between bores")
        data["Minimum bore web (mm)"] = web
        for index, hole in enumerate(holes, 1):
            require(
                (hole.diameter - tool) / 2 >= c["minimum_bore_gap_mm"],
                f"Bore H{index:02d} is too small for this cutter and radial gap",
            )
        data["Minimum radial bore gap (mm)"] = min(
            (v.diameter - tool) / 2 for v in holes
        )
    return Setup(part, (dx, dy, -h), holes, (w, d, h), clamps, outer, bore, data)


def schedule(path, c, s):
    """Feature dimensions. Depth and elevation refer to different signed axes."""
    rows = []
    for i, hole in enumerate(s.holes, 1):
        band = (
            s.part.tolerance
            if isinstance(s.part, design.Layout) and hole.role == "fastener"
            else ""
        )
        rows.append(
            [
                f"H{i:02d}",
                "bore-through",
                hole.x,
                hole.y,
                hole.diameter,
                band,
                c["tool_diameter_mm"],
                s.bore_depth,
                -s.bore_depth,
                c["breakthrough_mm"],
                0,
            ]
        )
    rows.append(
        [
            "P01",
            "perimeter-groove",
            "",
            "",
            "",
            "",
            c["tool_diameter_mm"],
            s.perimeter_depth,
            -s.perimeter_depth,
            0,
            c["skin_mm"],
        ]
    )
    with path.open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "id",
                "feature",
                "x_mm",
                "y_mm",
                "diameter_mm",
                "tolerance_plus_minus_mm",
                "tool_diameter_mm",
                "depth_mm",
                "bottom_z_mm",
                "backing_cut_mm",
                "retained_mm",
            ]
        )
        writer.writerows(
            [[round(v, 8) if isinstance(v, float) else v for v in r] for r in rows]
        )


def run(config, source, output):
    from .exchange import export
    from .preview import draw

    c = config
    s = plan(c, layout(source))
    try:
        removed = export(output, source, s, c)
    except RuntimeError as exc:
        raise ValueError(
            "The CAD kernel could not construct the proposed groove or fixture. Check profile detail and tool dimensions."
        ) from exc
    schedule(output / "operations.csv", c, s)
    draw(output / "preview.svg", s, c)
    w, d, h = s.stock
    dx, dy, dz = s.translation
    metrics = {
        "Milling features": len(s.holes) + 1,
        "Retaining skin (mm)": c["skin_mm"],
        "Tool radius (mm)": c["tool_diameter_mm"] / 2,
        "Perimeter depth (mm)": s.perimeter_depth,
        "Stock width (mm)": w,
        "Stock depth (mm)": d,
        "Stock thickness (mm)": h,
        "Stock removal (cm³)": removed / 1000,
        "Clamping footprint per side (mm²)": c["clamp_overlap_mm"]
        * c["clamp_length_mm"],
        **s.clearance,
    }
    if s.holes:
        metrics["Through bore depth (mm)"] = s.bore_depth
    warnings = [
        "The perimeter retains a continuous bottom skin. Plan independent support, separation and finishing before releasing the part."
    ]
    if not s.holes:
        warnings.append("No bores in the design. Only the outside groove is modeled.")
    return {
        "metrics": {k: round(v, 6) for k, v in metrics.items()},
        "checks": {
            "Cutter reach, bore access and profile radii checked": True,
            "Clamp contact, holder envelope and backing checked": True,
            "STEP solids, nominal geometry, dimensions and volumes reconciled": True,
            "DXF units, layers and feature geometry verified": True,
        },
        "assumptions": [
            f"Flat, finished-thickness stock {w:g} × {d:g} × {h:g} mm. Top front-left corner is XYZ zero. Add ({dx:g}, {dy:g}, {dz:g}) mm to nominal CAD coordinates.",
            f"Vertical flat end mill Ø{c['tool_diameter_mm']:g} mm and two opposing clamp envelopes. Clearance target {c['clearance_mm']:g} mm.",
            "The checked nominal STEP defines the target. Printer compensation is excluded. Negative holder gaps indicate overlap on one axis while another axis separates the envelopes.",
        ],
        "limitations": [
            "Geometric screening only. Verify measured stock, material, clamp loads, skin strength, cutter deflection, runout, machine travel and collision-free motion separately.",
            "Ideal feature volumes omit entry, exit, individual passes and finishing. No toolpath, speeds, feeds or machine instructions.",
        ],
        "warnings": warnings,
        "cad_to_setup_translation_mm": [dx, dy, dz],
    }
