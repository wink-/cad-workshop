"""Nominal dimensions and acceptance limits. Geometry always comes from the part."""

import csv
import re
from dataclasses import dataclass
from math import cos, radians, sin, sqrt

from ...parts.catalog import number, require, schema

PAPERS = {"a3": (420, 297), "a2": (594, 420)}
RATIOS = {
    "10:1": 10,
    "5:1": 5,
    "4:1": 4,
    "3:1": 3,
    "2:1": 2,
    "1:1": 1,
    "1:2": 0.5,
    "1:4": 0.25,
    "1:5": 0.2,
    "1:10": 0.1,
}


def fmt(v, places=4):
    if abs(v) < 0.5 * 10**-places:
        return "0"
    return f"{v:.{places}f}".rstrip("0").rstrip(".")


@dataclass
class Spec:
    paper: str
    scale: str
    revision: str
    material: str
    general_tolerance_mm: float
    coordinate_tolerance_mm: float
    other_bore_tolerance_mm: float

    def tolerance(self, part, hole):
        return (
            part.tolerance if hole.role == "fastener" else self.other_bore_tolerance_mm
        )

    @property
    def size(self):
        return PAPERS[self.paper]

    @property
    def factor(self):
        return RATIOS[self.scale]


def spec(config, p):
    schema(config, Spec.__annotations__, "drawing settings")
    s = Spec(**config)
    require(isinstance(s.paper, str) and s.paper in PAPERS, "Use a3 or a2 landscape")
    require(
        isinstance(s.scale, str) and (s.scale == "auto" or s.scale in RATIOS),
        "Select auto or one of " + ", ".join(RATIOS),
    )
    require(
        isinstance(s.revision, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,11}", s.revision),
        "Use a short alphanumeric drawing revision",
    )
    require(
        isinstance(s.material, str)
        and s.material.isascii()
        and s.material.isprintable()
        and s.material.strip()
        and len(s.material) <= 40,
        "Use a material description of 1 to 40 printable ASCII characters",
    )
    for key in (
        "general_tolerance_mm",
        "coordinate_tolerance_mm",
        "other_bore_tolerance_mm",
    ):
        number(config[key], key, 0.001, 5)
    w, h = s.size
    maximum = min((w - 240) / p.width, (h - 143) / (p.depth + p.height))
    fit = [ratio for ratio, value in RATIOS.items() if value <= maximum + 1e-10]
    require(fit, "Part too large for this sheet. Select larger paper.")
    if s.scale == "auto":
        s.scale = fit[0]
    require(
        s.scale in fit,
        f"Views will not fit at {s.scale}. Use {fit[0]} or a larger sheet.",
    )
    return s


def limits(v, t):
    return [round(x, 8) for x in (v, t, v - t, v + t)]


def schedules(p, s):
    holes = []
    for i, hole in enumerate(p.holes, 1):
        tol = s.tolerance(p, hole)
        require(hole.diameter > tol, "Bore tolerance closes a hole")
        holes.append(
            [
                f"H{i:02}",
                hole.role,
                *limits(hole.x, s.coordinate_tolerance_mm),
                *limits(hole.y, s.coordinate_tolerance_mm),
                *limits(hole.diameter, tol),
                p.height,
            ]
        )
    dims = []

    def add(key, value, ref=False):
        require(
            ref or value > s.general_tolerance_mm, f"General tolerance consumes {key}"
        )
        dims.append(
            [key, "reference", round(value, 8), "", "", ""]
            if ref
            else [key, "inspect", *limits(value, s.general_tolerance_mm)]
        )

    d = p.dims
    if p.part in ("spacer", "flange"):
        add("outside_diameter", p.width)
        if p.part == "flange":
            add("bolt_circle", d["bolt_circle_mm"], True)
    elif p.part == "standoff":
        add("across_flats", p.depth)
        add("across_corners", p.width, True)
    else:
        add("width", p.width)
        add("depth", p.depth)
        if p.part == "coupon":
            add("corner_clip", d["pitch_mm"] / 4)
            add("pitch", d["pitch_mm"], True)
        else:
            add("corner_radius", d["corner_mm"])
            add("pitch_x", d["pitch_x_mm"], True)
            add("pitch_y", d["pitch_y_mm"], True)
    add("height", p.height)
    return holes, dims


def write_tables(output, holes, dims):
    for filename, header, rows in [
        (
            "holes.csv",
            "id role x_mm x_tol_mm x_low_mm x_high_mm y_mm y_tol_mm y_low_mm y_high_mm diameter_mm diameter_tol_mm diameter_low_mm diameter_high_mm through_mm",
            holes,
        ),
        (
            "dimensions.csv",
            "feature status nominal_mm tolerance_mm low_mm high_mm",
            dims,
        ),
    ]:
        path = output / filename
        with path.open("w", encoding="utf8", newline="") as f:
            csv.writer(f).writerows([header.split(), *rows])
        with path.open(encoding="utf8", newline="") as f:
            actual = list(csv.reader(f))
        require(
            actual == [header.split(), *[[str(v) for v in row] for row in rows]],
            f"Incorrect schedule {filename}",
        )


def outline(p):
    """Analytic boundary segments, with circular arcs in CCW degrees."""
    if p.polygon:
        return list(zip(p.polygon, p.polygon[1:] + p.polygon[:1])), []
    a, b = p.width / 2, p.depth / 2
    if p.part != "plate":
        return [], [((0, 0), a, 0, 360)]
    r = p.dims["corner_mm"]
    lines = [((-a + r, y), (a - r, y)) for y in (-b, b)] + [
        ((x, -b + r), (x, b - r)) for x in (-a, a)
    ]
    arcs = [
        ((i * (a - r), j * (b - r)), r, start, start + 90)
        for i, j, start in [(1, 1, 0), (-1, 1, 90), (-1, -1, 180), (1, -1, 270)]
    ]
    return lines, arcs


def polar(center, radius, angle):
    return center[0] + radius * cos(radians(angle)), center[1] + radius * sin(
        radians(angle)
    )


def section(p):
    """Horizontal plane trace through H01, returning the material spans at that Y."""
    y = p.holes[0].y
    end = p.width / 2
    if p.part == "plate":
        r = p.dims["corner_mm"]
        offset = max(0, abs(y) - p.depth / 2 + r)
        end = end - r + sqrt(max(0, r * r - offset * offset))
    gaps = []
    for h in p.holes:
        v = (h.diameter / 2) ** 2 - (h.y - y) ** 2
        if v > 1e-10:
            gaps.append((h.x - sqrt(v), h.x + sqrt(v)))
    spans = []
    start = -end
    for left, right in sorted(gaps):
        require(left > start, "Bores intersect at section")
        spans.append((start, left))
        start = right
    require(end > start, "Bore breaks through outside face")
    spans.append((start, end))
    return y, spans
