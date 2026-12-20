"""Female guide for a bearing-free bit inside a concentric guide bushing."""

import csv
import math
from dataclasses import dataclass

from shapely import Point, Polygon, box

from ...parts.catalog import number, require, schema
from ..laser.geometry import read
from . import drawing

KINDS = ("profile", "part")
LIMITS = {
    "bit_mm": (1, 32),
    "bushing_od_mm": (3, 50),
    "bushing_id_mm": (2, 48),
    "projection_mm": (0.5, 40),
    "clearance_mm": (0, 4),
    "thickness_mm": (2, 50),
    "border_mm": (10, 100),
    "registration_mm": (1, 15),
}
EPS = 0.025


@dataclass(frozen=True)
class Guide:
    config: dict
    outline: Polygon
    opening: Polygon
    pocket: Polygon
    blank: Polygon
    pins: tuple
    offset: float
    missed: float
    deviation: float
    holes: int


def one(poly):
    require(
        not poly.is_empty
        and poly.geom_type == "Polygon"
        and not poly.interiors
        and poly.is_valid,
        "Opening collapses, splits or contains an island. Choose compatible cutter and guide dimensions.",
    )
    return poly


def shape(loop):
    if loop.circle:
        return Point(loop.points[0]).buffer(loop.radius, quad_segs=96)
    if loop.radius:
        x, y, u, v = loop.bounds
        r = loop.radius
        return box(x + r, y + r, u - r, v - r).buffer(r, quad_segs=64)
    return Polygon(loop.points)


def design(c, pattern):
    schema(c, [*LIMITS, "paper"], "router guide")
    for k, limits in LIMITS.items():
        number(c[k], k, *limits)
    require(
        isinstance(c["paper"], str) and c["paper"] in drawing.PAPERS,
        "Unsupported template paper",
    )
    require(
        c["bit_mm"] + 1 <= c["bushing_id_mm"] <= c["bushing_od_mm"] - 1,
        "Leave at least 0.5 mm radial bit clearance and bushing wall",
    )
    require(
        c["projection_mm"] + 1 <= c["thickness_mm"],
        "Bushing projection needs at least 1 mm recess in the guide",
    )
    r = c["bit_mm"] / 2
    guide = c["bushing_od_mm"] / 2
    gap = c["clearance_mm"]
    offset = guide - r
    outline = one(shape(pattern.outside))
    require(
        outline.equals(outline.convex_hull),
        "Choose a convex pocket silhouette (for concave/non-convex outer profiles, use --process laser)",
    )
    # For an inside guide the wall is outside the cutter by the radial difference.
    # Use the erosion first so any uncut internal corners are explicit.
    centers = one(outline.buffer(gap - r, quad_segs=48))
    pocket = one(centers.buffer(r, quad_segs=48))
    aperture = one(centers.buffer(guide, quad_segs=48).simplify(0.003))
    require(len(aperture.exterior.coords) < 1200, "Opening too detailed for this guide")
    recovered = one(aperture.buffer(-guide, quad_segs=48).buffer(r, quad_segs=48))
    deviation = pocket.hausdorff_distance(recovered)
    require(
        deviation <= EPS,
        "Bushing cannot reproduce the pocket envelope within the geometric tolerance",
    )
    desired = outline.buffer(gap, quad_segs=48)
    missed = desired.hausdorff_distance(pocket)
    x, y, u, v = aperture.bounds
    margin = c["border_mm"]
    blank = box(x - margin, y - margin, u + margin, v + margin)
    pins = tuple(
        (px, py)
        for px in (x - margin / 2, u + margin / 2)
        for py in (y - margin / 2, v + margin / 2)
    )
    require(
        margin / 2 - c["registration_mm"] / 2 >= 4,
        "Allow at least 4 mm of web around registration holes",
    )
    return Guide(
        c,
        outline,
        aperture,
        pocket,
        blank,
        pins,
        offset,
        missed,
        deviation,
        len(pattern.holes),
    )


def solid(path, g):
    from build123d import (
        Circle,
        GeomType,
        Pos,
        export_step,
        extrude,
        import_step,
    )
    from build123d import Polygon as Sketch
    from shapely.geometry.polygon import orient

    def profile(p):
        return Sketch(*list(orient(p, sign=1).exterior.coords)[:-1], align=None)

    h = g.config["thickness_mm"]
    r = g.config["registration_mm"] / 2
    face = profile(g.blank) - profile(g.opening)
    for xy in g.pins:
        face -= Pos(*xy) * Circle(r)
    require(
        export_step(extrude(face, amount=h), path, write_pcurves=False),
        "Guide STEP export failed",
    )
    model = import_step(path)
    volume = (g.blank.area - g.opening.area - 4 * math.pi * r * r) * h
    x, y, u, v = g.blank.bounds
    bounds = model.bounding_box()
    require(
        model.is_valid
        and len(model.solids()) == 1
        and math.isclose(model.volume, volume, rel_tol=1e-7)
        and math.dist(bounds.min, (x, y, 0)) < 1e-5
        and math.dist(bounds.max, (u, v, h)) < 1e-5,
        "Guide STEP volume or datum mismatch",
    )
    pins = [e for e in model.edges() if e.geom_type == GeomType.CIRCLE and e.is_closed]
    require(
        len(pins) == 8
        and all(
            any(
                abs(e.radius - r) < 1e-5 and math.dist(e.arc_center, (*xy, z)) < 1e-5
                for e in pins
            )
            for xy in g.pins
            for z in (0, h)
        ),
        "Registration holes changed in STEP",
    )
    return model.volume


def schedule(path, g):
    with path.open("x", encoding="utf8", newline="") as f:
        out = csv.writer(f)
        out.writerow(["feature", "id", "x_mm", "y_mm", "diameter_mm"])
        for label, poly in (("BLANK", g.blank), ("OPENING", g.opening)):
            for i, (x, y) in enumerate(list(poly.exterior.coords)[:-1], 1):
                out.writerow([label, i, f"{x:.6f}", f"{y:.6f}", ""])
        for i, (x, y) in enumerate(g.pins, 1):
            out.writerow(
                ["REGISTRATION", i, f"{x:.6f}", f"{y:.6f}", g.config["registration_mm"]]
            )


def run(config, source, output):
    g = design(config, read(source))
    drawing.pdf(output / "router-guide.pdf", g)
    drawing.dxf(output / "router-guide.dxf", g)
    volume = solid(output / "router-guide.step", g)
    schedule(output / "guide.csv", g)
    drawing.svg(output / "preview.svg", g)
    x, y, u, v = g.opening.bounds
    warnings = []
    if g.missed > EPS:
        warnings.append(
            f"Rounded corners leave up to {g.missed:.3f} mm of the desired recess uncut. Resolve the insert fit before use."
        )
    if g.holes:
        warnings.append(
            f"The pocket follows the outer silhouette. The {g.holes} internal bore(s) are excluded. Four border holes register the template only."
        )
    if config["clearance_mm"] <= EPS:
        warnings.append(
            "Specified clearance is no larger than the contour check tolerance. Verify fit in scrap."
        )
    return {
        "metrics": {
            "Bushing offset (mm)": g.offset,
            "Opening width (mm)": u - x,
            "Opening height (mm)": v - y,
            "Pocket area (mm²)": g.pocket.area,
            "Guide volume (cm³)": volume / 1000,
            "Contour error (mm)": g.deviation,
            "Corner shortfall (mm)": g.missed,
        },
        "checks": {
            "Single connected guide and reachable cutter envelope": True,
            "Registration web, projection and bit clearance": True,
            "STEP volume, bounds and eight registration rims": True,
            "Closed DXF contours and registration coordinates": True,
            "Full-size PDF outline and both 100 mm bars": True,
        },
        "assumptions": [
            f"Internal pocket for the nominal STEP outline with {config['clearance_mm']:g} mm allowance per side.",
            f"Concentric {config['bit_mm']:g} mm cutter and {config['bushing_od_mm']:g} mm outer guide diameter. The guide template is {config['thickness_mm']:g} mm thick.",
        ],
        "limitations": [
            "Only convex outlines. Tool and guide radii are modeled with polygonal offsets. The 0.025 mm check is numerical.",
            "Check both printed scale bars at actual size. Confirm stock, registration, workholding, bushing, usable reach and fit with the actual equipment. Pocket depth is unspecified.",
        ],
        "warnings": warnings,
    }
