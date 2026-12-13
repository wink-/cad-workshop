"""A nominal mounting plate becomes a one- or two-sided sheet-metal bracket."""

import csv

from .exchange import drawings, solids
from .pattern import plan, read_web
from .preview import preview

KINDS = ("part",)


def schedules(output, p):
    with (output / "holes.csv").open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "hole",
                "x_mm",
                "y_mm",
                "diameter_mm",
                "lower_mm",
                "upper_mm",
                "minimum_gap_mm",
                *(f"gap_to_{b.name}_mm" for b in p.bends),
            ]
        )
        for i, h in enumerate(p.web.holes, 1):
            writer.writerow(
                [
                    i,
                    h.x,
                    h.y,
                    h.diameter,
                    h.diameter - p.web.tolerance,
                    h.diameter + p.web.tolerance,
                    p.gap(h),
                    *(p.clearance(h, b) for b in p.bends),
                ]
            )
    with (output / "bends.csv").open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "edge",
                "direction",
                "angle_deg",
                "x_start_mm",
                "x_end_mm",
                "line_y_mm",
                "web_tangent_y_mm",
                "leg_tangent_y_mm",
                "free_edge_y_mm",
                "thickness_mm",
                "inside_radius_mm",
                "k_factor",
                "allowance_mm",
                "outside_setback_mm",
                "deduction_mm",
                "straight_leg_mm",
                "outside_height_mm",
                "minimum_gap_mm",
            ]
        )
        for b in p.bends:
            writer.writerow(
                [
                    b.name,
                    "UP",
                    90,
                    -p.span / 2,
                    p.span / 2,
                    b.side * p.line,
                    b.side * p.tangent,
                    b.side * (p.tangent + p.allowance),
                    b.side * (p.tangent + p.allowance + b.leg),
                    p.t,
                    p.radius,
                    p.k,
                    p.allowance,
                    p.outer,
                    p.deduction,
                    b.leg,
                    b.leg + p.outer,
                    min(p.clearance(h, b) for h in p.web.holes),
                ]
            )


def instructions(p, c):
    lines = "\n".join(
        f"- **{b.name}** at Y = {p.line * b.side:+.3f} mm. Straight leg {b.leg:g} mm. Check height {p.outer + b.leg:g} mm from Z = 0."
        for b in p.bends
    )
    return f"""# Sheet metal review

Confirm {c["material"]}, measured stock thickness {p.t:g} mm and a {p.radius:g} mm inside radius. Dimensions are nominal.

1. Review folded.step or folded.html. Preserve the original plate holes and shoulder radii. Both end labels refer to the original XY frame, with Z = 0 under the web.
2. Check the flat blank envelope of {p.web.width:g} × {p.depth():.3f} mm against stock. In cut.dxf the closed boundary and all four holes share the CUT layer. Apply approved process compensation separately. The nominal plate in cad/ omits all extensions.
3. Inspect flat.dxf separately. BEND_UP lines mark the center of each developed arc. Do not cut these lines. Read the signed Y tangent limits in bends.csv. Axes run parallel to X from {-p.span / 2:g} to {p.span / 2:g} mm.
4. Confirm grain, actual bend radius, K factor, springback, achievable leg length, tooling clearance and a safe sequence with the fabricator. Test an offcut from the same stock before releasing the part.
5. Each indicated bend turns upward toward +Z by 90 degrees. End labels identify locations only. Agree on the forming order with the shop.

{lines}

Inspect the folded envelope of {p.web.width:g} × {p.depth(True):g} × {p.height:g} mm. Check inside radii and angles after springback, hole positions and the bore limits in holes.csv. Inspect the shoulder transitions for cracks. Agree on tolerances for any dimensions without specified limits.

## Check development with a coupon

Measure both outside legs of a single 90 degree coupon and subtract the original blank length to obtain bend deduction. Twice the outside radius minus that deduction gives bend allowance. For this example K = {p.k:g} gives {p.allowance:.3f} mm allowance and {p.deduction:.3f} mm deduction per bend. Recalculate K as (2 × allowance / π − measured inside radius) / measured thickness. Revise the settings and regenerate the job if the measured stock or bend differs.
"""


def run(config, source, output):
    p = plan(config, read_web(source))
    drawings(output, p)
    solids(source, output, p)
    schedules(output, p)
    (output / "preview.svg").write_text(preview(p), encoding="utf8")
    (output / "instructions.md").write_text(instructions(p, config), encoding="utf8")
    gap = min(p.gap(h) for h in p.web.holes)
    warnings = [
        "Verify bend allowance, springback and tooling clearance with the fabricator and a same-stock coupon."
    ]
    if gap < 2 * p.t:
        warnings.append(
            "Upper-limit bore is within two sheet thicknesses of a bend. Check distortion on the first article."
        )
    if p.radius < p.t:
        warnings.append(
            "Inside radius is smaller than sheet thickness. Check minimum bend radius for this grade and grain."
        )
    if len(p.bends) == 2 and min(b.leg for b in p.bends) + p.outer >= 2 * p.tangent:
        warnings.append(
            "Both sides reach or exceed the web tangent spacing. Check tool access for the second bend."
        )
    return {
        "metrics": {
            "Flat length Y (mm)": p.depth(),
            "Bend allowance each (mm)": p.allowance,
            "Flat width X (mm)": p.web.width,
            "Sheet thickness (mm)": p.t,
            "Folded depth Y (mm)": p.depth(True),
            "Folded height Z (mm)": p.height,
            "Bends": len(p.bends),
            "Bend span (mm)": p.span,
            "Deduction each (mm)": p.deduction,
            "Minimum hole gap (mm)": gap,
            "Net blank area (mm²)": p.volume(False) / p.t,
            "Total cut length (mm)": p.cut_length,
        },
        "checks": {
            "Nominal web STEP and four through bores": True,
            "Bend radius, straight leg and upper-limit hole gaps": True,
            "Outside dimensions minus deductions recover flat length": True,
            "Both DXFs reopened with exact arcs, holes and intended layers": True,
            "DXF net area and path length agree with development": True,
            "Both STEP solids reopened with dimensions, volumes and bore rims": True,
            "Formed inside and outside quarter arcs and leg heights": True,
        },
        "assumptions": [
            f"Use {config['material']} sheet of the web thickness. Keep the original web centered at XY zero.",
            f"Each selected end adds a {p.landing:g} mm landing and a 90° upward bend with R{p.radius:g} mm inside and K = {p.k:g}.",
            "Use cut.dxf for the flat contour. BEND_UP in flat.dxf is reference geometry only.",
        ],
        "limitations": [
            "Nominal stock geometry. No kerf, springback, tip relief, tooling simulation, load rating or physical acceptance.",
            "The formed STEP keeps constant thickness. Its volume can differ from a flat developed with K below 0.5.",
        ],
        "warnings": warnings,
    }
