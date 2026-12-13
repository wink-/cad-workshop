"""Resolve one editable brief into two dimensioned layouts before calling Open CASCADE."""

import json
from dataclasses import dataclass, replace
from itertools import combinations
from math import ceil, cos, hypot, pi, sin, sqrt

from .catalog import Fastener, Profile, lookup, number, require, schema

PARTS = {
    "spacer": "Round sleeve with a through bore",
    "standoff": "Hexagonal standoff with a through bore",
    "plate": "Rounded mounting plate with four mounting holes",
    "flange": "Circular flange with central bore and bolt circle",
    "coupon": "Five-hole calibration strip, clipped corner at the left",
}


def defaults(hw):
    # Room for larger catalog sizes without changing the common M4 examples.
    span = max(12, ceil(hw.head_od_mm + 3))
    inset = max(10, span // 2 + 2)
    return {
        "spacer": dict(outside_mm=span, height_mm=10),
        "standoff": dict(across_flats_mm=span, height_mm=18),
        "plate": dict(
            width_mm=60 + 2 * inset,
            depth_mm=30 + 2 * inset,
            height_mm=5,
            pitch_x_mm=60,
            pitch_y_mm=30,
            corner_mm=5,
        ),
        "flange": dict(
            outside_mm=50 + 2 * inset,
            height_mm=6,
            center_bore_mm=20,
            bolt_circle_mm=50,
            bolt_count=6,
        ),
        "coupon": dict(
            pitch_mm=max(12, ceil(hw.loose_mm + 5)), height_mm=4, step_mm=0.1
        ),
    }


def starter(name, part, fastener):
    require(part in PARTS, f"Unknown part {part}")
    dims = defaults(lookup(fastener))[part]
    text = dict(
        name=name,
        kind="part",
        units="mm",
        part=part,
        hardware=fastener,
        fit="normal",
        bore_tolerance_mm=0.1,
    )
    return (
        "# Dimensions in mm. Bore tolerance is a +/- acceptance band on diameter.\n"
        + "".join(f"{key} = {json.dumps(value)}\n" for key, value in text.items())
        + "\n[dimensions]\n"
        + "".join(f"{key} = {value}\n" for key, value in dims.items())
    )


@dataclass(frozen=True)
class Hole:
    x: float
    y: float
    diameter: float
    role: str = "fastener"


@dataclass(frozen=True)
class Layout:
    part: str
    dims: dict
    width: float
    depth: float
    holes: tuple[Hole, ...]
    hardware: Fastener
    tolerance: float
    fit: str

    @property
    def height(self):
        return self.dims["height_mm"]

    @property
    def size(self):
        return (self.width, self.depth, self.height)

    @property
    def polygon(self):
        a, b = self.width / 2, self.depth / 2
        if self.part == "standoff":
            return [(a, 0), (a / 2, b), (-a / 2, b), (-a, 0), (-a / 2, -b), (a / 2, -b)]
        if self.part == "coupon":
            cut = self.dims["pitch_mm"] / 4
            return [(-a, -b), (a, -b), (a, b), (-a + cut, b), (-a, b - cut)]
        return None

    @property
    def volume(self):
        if self.polygon:
            vertices = self.polygon
            area = (
                sum(
                    x * v - u * y
                    for (x, y), (u, v) in zip(vertices, vertices[1:] + vertices[:1])
                )
                / 2
            )
        elif self.part == "plate":
            area = self.width * self.depth - (4 - pi) * self.dims["corner_mm"] ** 2
        else:
            area = pi * (self.width / 2) ** 2
        return (
            area - sum(pi * (h.diameter / 2) ** 2 for h in self.holes)
        ) * self.height

    def edge_distance(self, h):
        """Signed distance from a hole center to the blank boundary."""
        if self.part in ("spacer", "flange"):
            return self.width / 2 - hypot(h.x, h.y)
        if self.polygon:
            v = self.polygon
            return min(
                ((b - x) * (h.y - y) - (c - y) * (h.x - x)) / hypot(b - x, c - y)
                for (x, y), (b, c) in zip(v, v[1:] + v[:1])
            )
        r = self.dims["corner_mm"]
        x = abs(h.x) - self.width / 2 + r
        y = abs(h.y) - self.depth / 2 + r
        return r - hypot(max(0, x), max(0, y)) - min(max(x, y), 0)

    def min_web(self, *, upper=False):
        def radius(h):
            extra = self.tolerance if upper and h.role == "fastener" else 0
            return (h.diameter + extra) / 2

        gaps = [self.edge_distance(h) - radius(h) for h in self.holes]
        gaps += [
            hypot(a.x - b.x, a.y - b.y) - radius(a) - radius(b)
            for a, b in combinations(self.holes, 2)
        ]
        return min(gaps)

    def printable(self, profile: Profile):
        def corrected(h):
            if h.role == "center":
                return h
            d = round(h.diameter + profile.hole_correction_mm, 6)
            require(d > 0, "Hole correction closes a bore")
            return replace(h, diameter=d)

        return replace(self, holes=tuple(map(corrected, self.holes)))

    def check(self, profile):
        for label, actual, limit in zip("XYZ", self.size, profile.build_mm):
            usable = limit - (2 * profile.margin_mm if label != "Z" else 0)
            require(
                actual <= usable + 1e-8,
                f"{label} span {actual:g} exceeds usable bed or height {usable:g} mm",
            )
        require(
            self.height + 1e-8 >= profile.min_layers * profile.layer_mm,
            "Height below minimum printable layers",
        )
        web = min(self.min_web(upper=True), self.printable(profile).min_web())
        require(
            web + 1e-8 >= profile.wall,
            f"Minimum wall {web:.3f} mm below {profile.wall:g} mm. Check spacing and edge margins.",
        )
        for h in self.holes:
            if h.role == "fastener":
                require(
                    h.diameter - self.tolerance > self.hardware.shank_mm,
                    "Lower bore limit must clear the nominal shank",
                )
                require(
                    self.edge_distance(h) >= self.hardware.head_od_mm / 2,
                    "Socket head extends beyond the part edge",
                )
        if self.part != "coupon":

            def seat(h):
                return (
                    h.diameter if h.role == "center" else self.hardware.head_od_mm
                ) / 2

            for a, b in combinations(self.holes, 2):
                require(
                    hypot(a.x - b.x, a.y - b.y) >= seat(a) + seat(b),
                    "Socket heads overlap each other or the center bore",
                )


def layout(data, profile):
    schema(
        data,
        "name kind units part hardware fit bore_tolerance_mm dimensions".split(),
        "design",
    )
    require(
        data["kind"] == "part" and data["units"] == "mm",
        "Expected a part project in mm",
    )
    kind = data["part"]
    require(
        isinstance(kind, str) and kind in PARTS, "Unknown part type. Run cad parts."
    )
    hw = lookup(data["hardware"])
    dia = hw.clearance(data["fit"])
    tol = number(data["bore_tolerance_mm"], "bore_tolerance_mm", 0.001, 1)
    d = data["dimensions"]
    schema(d, defaults(hw)[kind], "dimensions")
    for key, value in d.items():
        number(value, key)
    if kind == "plate":
        width, depth = d["width_mm"], d["depth_mm"]
        require(2 * d["corner_mm"] < min(width, depth), "Corner radius too large")
        holes = [
            Hole(i * d["pitch_x_mm"] / 2, j * d["pitch_y_mm"] / 2, dia)
            for j in (-1, 1)
            for i in (-1, 1)
        ]
    elif kind == "flange":
        width = depth = d["outside_mm"]
        n = d["bolt_count"]
        require(
            type(n) is int and 2 <= n <= 48,
            "bolt_count must be an integer from 2 to 48",
        )
        r = d["bolt_circle_mm"] / 2
        holes = [Hole(0, 0, d["center_bore_mm"], "center")]
        holes += [
            Hole(r * cos(2 * pi * i / n), r * sin(2 * pi * i / n), dia)
            for i in range(n)
        ]
    elif kind == "coupon":
        pitch = d["pitch_mm"]
        width, depth = 5 * pitch, 1.5 * pitch
        number(d["step_mm"], "step_mm", 0.05, 0.5)
        holes = [
            Hole(i * pitch, 0, round(dia + i * d["step_mm"], 6), "gauge")
            for i in range(-2, 3)
        ]
    else:
        if kind == "spacer":
            width = depth = d["outside_mm"]
        else:
            depth = d["across_flats_mm"]
            width = depth * 2 / sqrt(3)
        holes = [Hole(0, 0, dia)]
    result = Layout(kind, d, width, depth, tuple(holes), hw, tol, data["fit"])
    result.check(profile)
    return result
