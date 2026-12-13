"""Develop a plate into one or two 90 degree upturned flanges, all in mm."""

import json
import math
import re
from dataclasses import dataclass

from ... import core
from ...parts import inspection
from ...parts.catalog import Profile, number, require, schema
from ...parts.design import Layout, layout


@dataclass(frozen=True)
class Bend:
    side: int
    leg: float

    @property
    def name(self):
        return "Y-" if self.side == -1 else "Y+"


@dataclass(frozen=True)
class Pattern:
    web: Layout
    bends: tuple[Bend, ...]
    radius: float
    k: float
    landing: float

    @property
    def t(self):
        return self.web.height

    @property
    def allowance(self):
        return math.pi / 2 * (self.radius + self.k * self.t)

    @property
    def outer(self):
        return self.radius + self.t

    @property
    def deduction(self):
        # Outside setback at 90 degrees is the outside radius.
        return 2 * self.outer - self.allowance

    @property
    def span(self):
        return self.web.width - 2 * self.web.dims["corner_mm"]

    @property
    def tangent(self):
        return self.web.depth / 2 + self.landing

    @property
    def line(self):
        return self.tangent + self.allowance / 2

    @property
    def height(self):
        return self.outer + max(b.leg for b in self.bends)

    def limits(self, folded=False):
        half = self.web.depth / 2
        ends = {-1: -half, 1: half}
        for b in self.bends:
            extra = self.outer if folded else self.allowance + b.leg
            ends[b.side] = b.side * (self.tangent + extra)
        return ends[-1], ends[1]

    def depth(self, folded=False):
        low, high = self.limits(folded)
        return high - low

    @property
    def cut_length(self):
        # Extending a straight end replaces its edge and adds two side cuts.
        r = self.web.dims["corner_mm"]
        straight = 2 * (self.web.width + self.depth() - 4 * r)
        return straight + math.pi * (2 * r + sum(h.diameter for h in self.web.holes))

    def volume(self, folded):
        # Constant modeled thickness puts geometric area at the mid-radius.
        # The flat uses the calibrated neutral axis, which may lie elsewhere.
        arc = math.pi / 2 * (self.radius + self.t / 2) if folded else self.allowance
        extra = sum(self.landing + arc + b.leg for b in self.bends)
        return self.web.volume + self.span * self.t * extra

    def clearance(self, h, bend):
        """Upper-limit bore edge to the nearest point of a finite tangent segment."""
        dx = max(0, abs(h.x) - self.span / 2)
        dy = self.tangent - bend.side * h.y
        return math.hypot(dx, dy) - (h.diameter + self.web.tolerance) / 2

    def gap(self, h):
        return min(self.clearance(h, b) for b in self.bends)

    def outline(self):
        """CCW DXF vertices with exact quarter-circle bulges at web corners."""
        r = self.web.dims["corner_mm"]
        x, y = self.web.width / 2, self.web.depth / 2
        a, b = x - r, y - r
        q = math.tan(math.pi / 8)
        low, high = self.limits()
        points = [(a, y, 0)]
        if high > y:
            points += [(a, high, 0), (-a, high, 0)]
        points += [(-a, y, q), (-x, b, 0), (-x, -b, q), (-a, -y, 0)]
        if low < -y:
            points += [(-a, low, 0), (a, low, 0)]
        return points + [(a, -y, q), (x, -b, 0), (x, b, q)]


def read_web(source):
    master = core.read_toml(source / "design.toml")
    require(master.get("part") == "plate", "Sheet metal requires a mounting plate")
    data = json.loads((source / "checks.json").read_text(encoding="utf8"))
    web = layout(master, Profile(**data["printer"]))
    inspection.step(source / "model.step", web)
    return web


def plan(c, web):
    ranges = {
        "inside_radius_mm": (0.1, 100),
        "k_factor": (0.1, 0.5),
        "negative_y_leg_mm": (0, 500),
        "positive_y_leg_mm": (0, 500),
        "landing_mm": (0.1, 100),
        "minimum_radius_mm": (0.1, 100),
        "minimum_straight_mm": (0.1, 500),
        "minimum_hole_gap_mm": (0.1, 100),
    }
    schema(c, ["material", *ranges], "sheetmetal")
    require(
        isinstance(c["material"], str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .+_-]{0,47}", c["material"]),
        "Use a short, plain material name",
    )
    for field, (lo, hi) in ranges.items():
        number(c[field], field, lo, hi)
    bends = tuple(
        Bend(side, leg)
        for side, leg in [(-1, c["negative_y_leg_mm"]), (1, c["positive_y_leg_mm"])]
        if leg
    )
    require(bends, "Select at least one nonzero leg")
    p = Pattern(web, bends, c["inside_radius_mm"], c["k_factor"], c["landing_mm"])
    number(p.t, "web thickness", 0.3, 12)
    require(p.span >= 2 * p.t, "Too little straight edge between corner rounds")
    require(p.landing >= p.t, "Keep at least one thickness of landing before each bend")
    require(
        p.radius >= c["minimum_radius_mm"], "Inside radius below the configured minimum"
    )
    for b in bends:
        require(
            b.leg >= c["minimum_straight_mm"], f"{b.name} straight leg below minimum"
        )
        for i, h in enumerate(web.holes, 1):
            gap = p.clearance(h, b)
            require(
                gap >= c["minimum_hole_gap_mm"] - 1e-9,
                f"Hole {i} to {b.name} bend tangent has only {gap:.3f} mm clearance",
            )
    chain = p.depth(True) + sum(b.leg + p.outer - p.deduction for b in bends)
    require(
        math.isclose(p.depth(), chain, abs_tol=1e-8),
        "Outside dimensions and bend deductions disagree with development",
    )
    return p
