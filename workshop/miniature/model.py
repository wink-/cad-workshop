"""Build model geometry from the same wall faces, gables and opening IDs as the drawings."""

from dataclasses import dataclass
from itertools import product

from build123d import Face, Pos, Solid, Wire

from ..buildings.model import Building, parse_building
from ..buildings.solids import solid
from ..parts.catalog import number, require
from ..plans.model import ASSUMED_WALL_HEIGHT_MM, Plan, parse


@dataclass
class Piece:
    name: str
    size: tuple
    volume: float
    orientation: str
    printed: Solid
    assembled: Solid


@dataclass
class Model:
    plan: Plan
    scale: int
    height: float
    floor: float
    building: Building | None
    roof: bool

    @classmethod
    def from_record(cls, record, scale, no_roof, height_mm, floor_mm):
        require(
            type(scale) is int and 1 <= scale <= 1000,
            "Use a positive integer denominator up to 1000, e.g. 1:50",
        )
        require(
            record.kind in ("building", "plan"), "Miniatures require a plan or building"
        )
        settings = {"scale": record.report["scale"], "paper": record.report["paper"]}
        if record.kind == "building":
            require(
                height_mm is None and floor_mm is None,
                "Change building dimensions in design.toml and rebuild. Height and floor overrides are for plans only.",
            )
            b = parse_building(record.data, **settings)
            return cls(b.plan, scale, b.spec.wall_height, -b.floor_z, b, not no_roof)
        return cls(
            parse(record.data, **settings),
            scale,
            ASSUMED_WALL_HEIGHT_MM
            if height_mm is None
            else number(height_mm, "height_mm"),
            100 if floor_mm is None else number(floor_mm, "floor_mm"),
            None,
            False,
        )

    @property
    def center(self):
        x, y, u, v = self.plan.bounds
        return (x + u) / 2, (y + v) / 2

    def xyz(self, x, y, z):
        cx, cy = self.center
        return (
            (x - cx) / self.scale,
            (y - cy) / self.scale,
            (self.floor + z) / self.scale,
        )

    @property
    def body_size(self):
        x, y, u, v = self.plan.bounds
        rise = self.building.span / 2 * self.building.slope if self.building else 0
        return tuple(
            n / self.scale for n in (u - x, v - y, self.floor + self.height + rise)
        )

    @property
    def roof_size(self):
        b = self.building
        e = b.spec.overhang
        # Stand the continuous roof profile on its west gable end for slicing.
        return tuple(
            n / self.scale
            for n in (
                b.peak - self.height + e * b.slope,
                b.span + 2 * e,
                b.width + 2 * e,
            )
        )

    def preflight(self, profile):
        usable = [n - 2 * profile.margin_mm for n in profile.build_mm[:2]] + [
            profile.build_mm[2]
        ]

        def bed(label, size):
            for axis, span, limit in zip("XYZ", size, usable):
                require(
                    span <= limit + 1e-7,
                    f"{label} exceeds build volume on {axis} ({span:.2f} mm > {limit:.2f} mm). Increase the scale denominator or use a larger printer.",
                )

        bed("Body", self.body_size)
        layer_min = profile.min_layers * profile.layer_mm

        def thickness(label, actual, minimum):
            require(
                actual / self.scale >= minimum - 1e-7,
                f"{label} too thin at 1:{self.scale} ({actual / self.scale:.3f} mm < {minimum:.3f} mm). Reduce the denominator or review the profile.",
            )

        thickness("Floor", self.floor, layer_min)
        for wall in self.plan.walls.values():
            thickness(f"Wall {wall.id}", wall.thickness, profile.wall)
        previous = {}
        for op in sorted(self.plan.openings, key=lambda o: o.offset):
            before = previous.get(op.wall.id)
            if before is not None:
                thickness(
                    f"Pier between {before.id} and {op.id}",
                    op.offset - before.offset - before.width,
                    profile.wall,
                )
            previous[op.wall.id] = op
            require(
                self.height > op.sill + op.height,
                f"Lintel above {op.id} requires a taller wall.",
            )
            thickness(
                f"Lintel above {op.id}", self.height - op.sill - op.height, layer_min
            )
            if op.sill:
                thickness(f"Sill below {op.id}", op.sill, layer_min)
            thickness(f"Opening {op.id} width", op.width, profile.line_width_mm)
            thickness(f"Opening {op.id} height", op.height, profile.layer_mm)
        if self.roof:
            bed("Roof", self.roof_size)
            s = self.building.spec
            thickness("Roof", s.rafter_depth + s.roof_deck, profile.wall)
        return {
            "usable_xyz_mm": usable,
            "minimum_wall_mm": profile.wall,
            "minimum_vertical_mm": layer_min,
            "thinnest_wall_mm": min(w.thickness for w in self.plan.walls.values())
            / self.scale,
            "floor_mm": self.floor / self.scale,
            "longest_bridge_mm": max(
                (o.width / self.scale for o in self.plan.openings), default=0
            ),
        }

    def openings(self):
        for o in self.plan.openings:
            x, y, u, v = o.cut.bounds
            yield {
                "id": o.id,
                "kind": o.kind,
                "wall": o.wall.id,
                "width_mm": o.width / self.scale,
                "height_mm": o.height / self.scale,
                "sill_mm": o.sill / self.scale,
                "corners_mm": [
                    list(self.xyz(*p))
                    for p in product((x, u), (y, v), (o.sill, o.sill + o.height))
                ],
            }

    def pieces(self):
        s = self.scale
        p = self.plan

        def prism(polygon, z, dz):
            wire = Wire.make_polygon(
                [self.xyz(x, y, z) for x, y in list(polygon.exterior.coords)[:-1]]
            )
            return Solid.extrude(Face(wire), (0, 0, dz / s))

        # Cutting the clear room polygons preserves partitions and concave exterior corners.
        blank = prism(p.envelope, -self.floor, self.floor + self.height)
        tools = [prism(room.polygon, 0, self.height) for room in p.rooms]
        tools.extend(prism(o.cut, o.sill, o.height) for o in p.openings)
        body = blank.cut(*tools).clean()
        volume = p.envelope.area * self.floor + (p.envelope.area - p.net) * self.height
        volume -= sum(o.cut.area * o.height for o in p.openings)

        def pieces_for(role):
            return [part for part in self.building.shell if part.role == role]

        def placed(part):
            return Pos(*self.xyz(0, 0, 0)) * solid(part).scale(1 / s)

        if self.building:
            gables = pieces_for("gable")
            body = body.fuse(*(placed(g) for g in gables)).clean()
            volume += sum(g.volume for g in gables)
        yield Piece("body", self.body_size, volume / s**3, "Floor down", body, body)
        if self.roof:
            slopes = pieces_for("roof-zone")
            a, b = map(placed, slopes)
            roof = a.fuse(b).clean()
            width, _, height = self.roof_size
            # Re-extrude the same section on z=0. Rotating an existing B-rep
            # can leave tiny Z discrepancies between adjacent STL facets.
            section = slopes[0].profile.union(slopes[1].profile)
            ridge = (self.building.peak + self.floor) / s

            def point(y, z):
                _, dy, dz = self.xyz(0, y, z)
                return ridge - width / 2 - dz, dy, 0

            outline = Wire.make_polygon(
                [point(y, z) for y, z in list(section.exterior.coords)[:-1]]
            )
            placed_roof = Solid.extrude(Face(outline), (0, 0, height))
            yield Piece(
                "roof",
                self.roof_size,
                sum(piece.volume for piece in slopes) / s**3,
                "West gable end down",
                placed_roof,
                roof,
            )
