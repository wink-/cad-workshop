"""Flat stock, side drilling, and assembly placements in millimeters."""

from dataclasses import dataclass
from itertools import combinations
from math import pi
from pathlib import Path

from .. import core
from ..buildings.schedules import csv_bytes
from ..parts.catalog import number, require, schema


def starter(name):
    core.valid_name(name)
    template = Path(__file__).parents[2] / "examples/cabinet/bookcase.toml"
    return template.read_text(encoding="utf8").replace(
        'name = "bookcase"', f'name = "{name}"'
    )


@dataclass(frozen=True)
class Hole:
    target: str
    y: float
    z: float
    diameter: float
    depth: float
    through: bool

    @property
    def layer(self):
        return "THROUGH" if self.through else "PINS"


@dataclass(frozen=True)
class Panel:
    id: str
    material: str
    origin: tuple
    size: tuple
    grain: str
    holes: tuple = ()

    @property
    def stock(self):
        # u, v, thickness for the flat cutting list.
        x, y, z = self.size
        if self.id in ("left", "right"):
            return y, z, x
        if self.id == "back":
            return x, z, y
        return x, y, z

    @property
    def volume(self):
        w, h, t = self.stock
        return w * h * t - sum(
            pi * hole.diameter**2 / 4 * hole.depth for hole in self.holes
        )

    def face_u(self, hole):
        # Inside faces up. The right side is flipped about Z.
        return hole.y if self.id == "left" else self.size[1] - hole.y

    def axis(self, hole):
        x = self.origin[0] + (self.size[0] if self.id == "left" else 0)
        return (x, hole.y, hole.z), (-1 if self.id == "left" else 1, 0, 0)


@dataclass(frozen=True)
class Layout:
    data: dict
    panels: tuple[Panel, ...]
    openings: tuple

    @property
    def size(self):
        return [self.data[key + "_mm"] for key in ("width", "depth", "height")]

    @property
    def mass(self):
        return (
            sum(
                p.volume
                * self.data["back_density_kg_m3" if p.id == "back" else "density_kg_m3"]
                for p in self.panels
            )
            / 1e9
        )

    def tables(self):
        schedule = []
        drilling = []
        for p in self.panels:
            w, h, t = p.stock
            schedule.append((p.id, p.material, t, w, h, p.grain, *p.origin, *p.size))
            for hole in p.holes:
                drilling.append(
                    (
                        p.id,
                        hole.target,
                        hole.layer,
                        "inside",
                        p.face_u(hole),
                        hole.z,
                        hole.y,
                        hole.diameter,
                        hole.depth,
                    )
                )
        spec = self.data["drilling"]
        hardware = [
            (
                "case-screw",
                8,
                "each",
                f"Check {spec['screw_clearance_mm']} mm clearance and mating pilots",
            ),
            ("tip-restraint", 1, "set", "Specify for wall and cabinet load before use"),
        ]
        if self.data["shelves"]:
            hardware.append(
                (
                    "shelf-pin",
                    4 * self.data["shelves"],
                    "each",
                    f"Check {spec['pin_diameter_mm']} mm bore and {spec['pin_drop_mm']} mm seat offset",
                )
            )
        if self.data["back_mm"]:
            # Line length around the center of the four rear edges.
            w, _, h = self.size
            run = 2 * (w + h - 2 * self.data["thickness_mm"])
            hardware.append(
                (
                    "back-bond",
                    run,
                    "mm",
                    "Continuous adhesive line around rear case edges",
                )
            )
        return {
            "panels.csv": csv_bytes(
                "id material thickness_mm width_mm height_mm grain x_mm y_mm z_mm span_x_mm span_y_mm span_z_mm",
                schedule,
            ),
            "drilling.csv": csv_bytes(
                "panel target operation face u_mm v_mm from_front_mm diameter_mm depth_mm",
                drilling,
            ),
            "hardware.csv": csv_bytes("item quantity unit note", hardware),
        }


def parse(data):
    require(isinstance(data, dict), "Expected cabinet settings")
    data = {"directional_grain": True, "back_grain": "none", **data}
    schema(
        data,
        [
            "name",
            "kind",
            "units",
            "width_mm",
            "depth_mm",
            "height_mm",
            "thickness_mm",
            "material",
            "directional_grain",
            "density_kg_m3",
            "back_mm",
            "back_material",
            "back_grain",
            "back_density_kg_m3",
            "shelves",
            "shelf_bottoms_mm",
            "side_gap_mm",
            "shelf_setback_mm",
            "drilling",
        ],
        "cabinet",
    )
    require(
        data["kind"] == "cabinet" and data["units"] == "mm",
        "Expected a cabinet project in mm",
    )
    require(isinstance(data["name"], str), "Use a portable project name")
    core.valid_name(data["name"])
    require(
        type(data["directional_grain"]) is bool,
        "Use true or false for directional_grain",
    )
    require(
        data["back_grain"] in ("width", "height", "none"),
        "Expected back grain width, height, or none",
    )
    for key in ("material", "back_material"):
        require(isinstance(data[key], str), "Use a portable material ID")
        core.valid_name(data[key])
    for key in ("density_kg_m3", "back_density_kg_m3"):
        number(data[key], key, 1, 3000)
    width = number(data["width_mm"], "width_mm", 100)
    height = number(data["height_mm"], "height_mm", 100)
    depth = number(data["depth_mm"], "depth_mm", 100)
    t = number(data["thickness_mm"], "thickness_mm", 6, 80)
    back = number(data["back_mm"], "back_mm", 0, 80)
    require(back == 0 or back >= 1, "Set back_mm to zero or at least 1 mm")
    span = depth - back
    inside = width - 2 * t
    gap = number(data["side_gap_mm"], "side_gap_mm", 0, 5)
    setback = number(data["shelf_setback_mm"], "shelf_setback_mm", 0)
    require(
        inside - 2 * gap >= 1 and span - 2 * setback >= 1,
        "Case has no room for shelf stock",
    )
    count = data["shelves"]
    require(type(count) is int and 0 <= count <= 32, "Use 0 to 32 shelves")
    bottoms = data["shelf_bottoms_mm"]
    require(
        isinstance(bottoms, list) and (not bottoms or len(bottoms) == count),
        "Supply one shelf underside height per shelf or an empty list",
    )
    if not bottoms:
        opening = (height - (count + 2) * t) / (count + 1)
        bottoms = [round((t + opening) * i, 5) for i in range(1, count + 1)]
    for z in bottoms:
        number(z, "shelf underside height")
    openings = tuple(
        round(hi - lo - t, 5) for lo, hi in zip([0, *bottoms], [*bottoms, height - t])
    )
    require(
        min(openings) >= 20, "Keep shelves in ascending order with at least 20 mm clear"
    )

    spec = data["drilling"]
    schema(
        spec,
        [
            "edge_offset_mm",
            "pin_diameter_mm",
            "pin_depth_mm",
            "pin_drop_mm",
            "screw_clearance_mm",
        ],
        "drilling",
    )
    side = number(spec["edge_offset_mm"], "edge_offset_mm")
    pin = number(spec["pin_diameter_mm"], "pin_diameter_mm", 1, 20)
    pin_depth = number(spec["pin_depth_mm"], "pin_depth_mm", 1, 80)
    drop = number(spec["pin_drop_mm"], "pin_drop_mm", 0, 50)
    screw = number(spec["screw_clearance_mm"], "screw_clearance_mm", 1, 16)
    require(screw + 2 <= t, "Case screw clearance must fit within the panel edge")
    diameter = max(pin, screw) if count else screw
    require(
        span - 2 * side >= diameter + 2 and side >= diameter / 2 + 1,
        "Keep front and rear drill rows separate and inside the side",
    )
    if count:
        require(pin_depth <= t - 1, "Keep at least 1 mm behind blind holes")
        require(side - setback >= pin / 2, "Shelf must cover both support rows")
        require(
            drop >= pin / 2 and drop + pin / 2 < min(openings[:-1]),
            "Check shelf pin seat and clear space",
        )

    holes = []
    stock = data["material"]
    for y in (side, span - side):
        for target, z in (("bottom", t / 2), ("top", height - t / 2)):
            holes.append(Hole(target, y, z, screw, t, True))
        for i, z in enumerate(bottoms, 1):
            holes.append(Hole(f"shelf-{i:02}", y, z - drop, pin, pin_depth, False))
    sides, horizontal = (
        ("height", "width") if data["directional_grain"] else ("none", "none")
    )
    panels = [
        Panel("left", stock, (0, 0, 0), (t, span, height), sides, tuple(holes)),
        Panel(
            "right", stock, (width - t, 0, 0), (t, span, height), sides, tuple(holes)
        ),
        Panel("bottom", stock, (t, 0, 0), (inside, span, t), horizontal),
        Panel("top", stock, (t, 0, height - t), (inside, span, t), horizontal),
    ]
    for i, z in enumerate(bottoms, 1):
        panels.append(
            Panel(
                f"shelf-{i:02}",
                stock,
                (t + gap, setback, z),
                (inside - 2 * gap, span - 2 * setback, t),
                horizontal,
            )
        )
    if back:
        panels.append(
            Panel(
                "back",
                data["back_material"],
                (0, span, 0),
                (width, back, height),
                data["back_grain"],
            )
        )
    for a, b in combinations(panels, 2):
        require(
            any(
                x + dx <= y + 1e-7 or y + dy <= x + 1e-7
                for x, dx, y, dy in zip(a.origin, a.size, b.origin, b.size)
            ),
            f"Overlapping panels {a.id} and {b.id}",
        )
    return Layout(data, tuple(panels), openings)
