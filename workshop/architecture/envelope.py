"""Outer-face wall paths, storey coordination and exact, non-overlapping wall bays."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise
from math import dist

from shapely import Polygon, union_all
from shapely.geometry import LineString
from shapely.ops import split

from ..parts.catalog import require
from ..plans.model import PAPERS, Wall, label
from .types import Level, Model, fields, ident, number, prism

HEADERS = {
    "levels.csv": "id z_mm height_mm slab_mm gross_m2 net_m2 stair_void_m2",
    "walls.csv": "id level kind x1_mm y1_mm x2_mm y2_mm length_mm thickness_mm height_mm net_m2",
    "openings.csv": "id level wall kind offset_mm width_mm sill_mm height_mm x1_mm y1_mm x2_mm y2_mm swing hinge",
    "spaces.csv": "id level net_m2 x_mm y_mm",
}
EPS = 1e-5


def point(pt):
    require(isinstance(pt, (tuple, list)) and len(pt) == 2, "Use an XY pair in mm")
    return tuple(number(v, "coordinate", -1e7, 1e7) for v in pt)


def path(points):
    require(
        isinstance(points, list) and 4 <= len(points) <= 128,
        "Use 4 to 128 unclosed outline vertices",
    )
    xy = tuple(point(p) for p in points)
    poly = Polygon(xy)
    require(
        poly.is_valid and poly.exterior.is_ccw, "Use a simple counterclockwise outline"
    )
    sides = []
    for a, b in pairwise(xy + xy[:1]):
        require(
            (a[0] == b[0]) != (a[1] == b[1]),
            "Outline edges must be nonzero and orthogonal",
        )
        sides.append(a[0] == b[0])
    require(
        all(a != b for a, b in pairwise(sides + sides[:1])),
        "Combine adjacent collinear edges",
    )
    return xy


def levels(data):
    fields(
        data,
        "kind name units levels",
        "title revision paper scale foundation openings partitions roofs stairs decks porches railings fixtures routes finishes site",
    )
    require(
        data["kind"] == "architecture" and data["units"] == "mm",
        "Architecture requires millimetres",
    )
    label(data.get("title", data["name"]), 70)
    label(data.get("revision", "A"), 16)
    require(
        data.get("paper", "a3") in PAPERS
        and type(data.get("scale", 64)) == int
        and 1 <= data.get("scale", 64) <= 500,
        "Choose a supported paper and integer scale denominator",
    )
    for k in [
        "levels",
        "openings",
        "partitions",
        "roofs",
        "stairs",
        "decks",
        "porches",
        "railings",
        "fixtures",
        "routes",
    ]:
        require(
            isinstance(data.get(k, []), list)
            and len(data.get(k, [])) <= 500
            and all(isinstance(r, dict) for r in data.get(k, [])),
            f"Expected array of tables for {k}",
        )
    require(1 <= len(data["levels"]) <= 20, "Specify 1 to 20 levels from bottom to top")
    result = {}
    prev = None
    for row in data["levels"]:
        fields(row, "id z_mm height_mm wall_mm slab_mm outline")
        lev = Level(
            ident(row["id"]),
            number(row["z_mm"], "floor datum", -1e6, 1e6),
            number(row["height_mm"], "clear height", 300, 25000),
            number(row["slab_mm"], "floor zone", 10, 2000),
            number(row["wall_mm"], "wall", 10, 1500),
            path(row["outline"]),
        )
        require(lev.id not in result, "Duplicate level ID")
        require(
            lev.interior.geom_type == "Polygon"
            and not lev.interior.is_empty
            and len(lev.interior.exterior.coords) == len(lev.outline) + 1,
            f"Wall thickness collapses the footprint on {lev.id}",
        )
        if prev:
            require(
                abs(lev.z - lev.slab - prev.z - prev.height) < EPS,
                "Coordinate the floor datum, slab and clear height of consecutive levels",
            )
            require(
                prev.polygon.covers(lev.polygon),
                "Upper storey extends beyond supporting footprint",
            )
        result[lev.id] = lev
        prev = lev
    return result


@dataclass
class Run:
    wall: Wall
    level: Level
    # endpoints along the inside face for mitered corners
    start: float
    end: float
    partition: bool = False

    def shape(self, a, b):
        w = self.wall
        inner_a = self.start if a == 0 else a
        inner_b = self.end if b == w.axis.length else b
        depth = w.thickness
        front = -depth / 2 if self.partition else 0
        return [
            w.at(a, front),
            w.at(b, front),
            w.at(inner_b, front + depth),
            w.at(inner_a, front + depth),
        ]


def perimeter(level):
    coords = level.outline
    walls = [
        Wall(f"{level.id}-w{i}", a, b, level.wall)
        for i, (a, b) in enumerate(pairwise(coords + coords[:1]), 1)
    ]
    runs = []
    polys = []

    def shift(wall, neighbor):
        return wall.thickness * sum(a * b for a, b in zip(wall.along, neighbor.left))

    for i, w in enumerate(walls):
        r = Run(
            w,
            level,
            shift(w, walls[i - 1]),
            w.axis.length + shift(w, walls[(i + 1) % len(walls)]),
        )
        require(r.end > r.start + EPS, f"Inside wall vanishes on {w.id}")
        polys.append(Polygon(r.shape(0, w.axis.length)))
        runs.append(r)
    region = union_all(polys)
    require(
        abs(sum(p.area for p in polys) - region.area) < EPS
        and region.symmetric_difference(level.polygon - level.interior).area < EPS,
        "Corner returns or thickness split the wall shell",
    )
    return runs


def sections(poly):
    """Split polygonal slabs across openings without double counting stock."""
    for p in getattr(poly, "geoms", [poly]):
        if p.is_empty or p.area < EPS:
            continue
        if not p.interiors:
            yield tuple(p.exterior.coords)[:-1]
            continue
        x0, _, x1, _ = p.bounds
        y = Polygon(p.interiors[0]).representative_point().y
        pieces = split(p, LineString([(x0 - 1, y), (x1 + 1, y)]))
        require(len(pieces.geoms) > 1, "Cannot split floor opening")
        yield from sections(pieces)


def slab(model, lev, holes, partitions):
    void = union_all(holes)
    if holes:
        require(
            lev.interior.contains_properly(void)
            and abs(void.area - sum(h.area for h in holes)) < EPS,
            "Stair openings must be separate and inside the floor",
        )
        require(
            all(p.intersection(void).area < EPS for p in partitions),
            "A partition crosses a stairwell",
        )
    for i, ring in enumerate(sections(lev.polygon - void), 1):
        model.add(
            prism(
                f"{lev.id}-floor-{i}",
                "slab",
                lev.id,
                "concrete"
                if lev == next(iter(model.levels.values()))
                else "floor-assembly",
                ring,
                lev.z - lev.slab,
                lev.slab,
            )
        )
    clear = lev.interior - union_all(partitions) - void
    for i, space in enumerate(
        sorted(getattr(clear, "geoms", [clear]), key=lambda p: p.bounds), 1
    ):
        mark = space.representative_point()
        model.tables["spaces.csv"].append(
            {
                "id": f"{lev.id}-space-{i}",
                "level": lev.id,
                "net_m2": space.area / 1e6,
                "x_mm": mark.x,
                "y_mm": mark.y,
            }
        )
    model.tables["levels.csv"].append(
        {
            "id": lev.id,
            "z_mm": lev.z,
            "height_mm": lev.height,
            "slab_mm": lev.slab,
            "gross_m2": lev.polygon.area / 1e6,
            "net_m2": clear.area / 1e6,
            "stair_void_m2": void.area / 1e6,
        }
    )


def foundation(model):
    lev = next(iter(model.levels.values()))
    cfg = model.data.get("foundation", {"type": "slab"})
    fields(cfg, "type", "width_mm depth_mm")
    kind = cfg["type"]
    if kind == "slab":
        fields(cfg, "type")
        return
    require(kind in ("strip", "raft"), "Foundation types are slab, strip or raft")
    depth = number(cfg.get("depth_mm", 450), "foundation depth", 50, 4000)
    region = lev.polygon
    if kind == "strip":
        w = number(cfg.get("width_mm", 450), "footing width", lev.wall, 3000)
        low = lev.polygon.buffer(-(w + lev.wall) / 2, join_style="mitre")
        require(not low.is_empty, "Footing covers entire plan, use raft")
        region = lev.polygon.buffer((w - lev.wall) / 2, join_style="mitre") - low
    else:
        require("width_mm" not in cfg, "Rafts use the floor outline")
    for i, ring in enumerate(sections(region), 1):
        model.add(
            prism(
                f"base-{kind}-{i}",
                "foundation",
                lev.id,
                "concrete",
                ring,
                lev.z - lev.slab - depth,
                depth,
                {"type": kind},
            )
        )


def build_wall(model, r, openings):
    lev, w = r.level, r.wall
    role = "partition" if r.partition else "wall"
    length = w.axis.length
    cursor = 0
    net = length * lev.height

    def segment(tag, a, b, h, z=0):
        if h > EPS:
            model.add(
                prism(
                    f"{w.id}-{tag}",
                    role,
                    lev.id,
                    "interior-wall" if r.partition else "exterior-wall",
                    r.shape(a, b),
                    lev.z + z,
                    h,
                    {"wall": w.id},
                )
            )

    for row in sorted(openings, key=lambda v: number(v["offset_mm"], "opening offset")):
        key, kind = ident(row["id"]), row["kind"]
        require(
            kind in ("door", "overhead-door", "window"),
            f"Invalid opening type at {key}",
        )
        width = number(row["width_mm"], "width", 50, length)
        height = number(row["height_mm"], "height", 50, lev.height)
        sill = number(row.get("sill_mm", 0), "sill", 0, lev.height - height)
        a = number(row["offset_mm"], "opening offset", 0, length)
        b = a + width
        require(
            a > max(cursor, r.start) + EPS and b < min(length, r.end) - EPS,
            f"Opening overlap or insufficient corner return at {key}",
        )
        hinge = row.get("hinge", "start" if kind == "door" else "none")
        require(
            hinge in (("start", "end") if kind == "door" else ("none",)),
            f"Check hinge on {key}",
        )
        swing = row.get("swing", "left" if kind == "door" else "none")
        require(
            (swing in ("left", "right") if kind == "door" else swing == "none")
            and (kind == "window" or sill == 0),
            f"Check opening swing or sill at {key}",
        )
        segment(key + "-before", cursor, a, lev.height)
        segment(key + "-under", a, b, sill)
        segment(key + "-over", a, b, lev.height - sill - height, sill + height)
        mid = 0 if r.partition else w.thickness / 2
        d = min(w.thickness * 0.4, 20 if kind == "window" else 44) / 2
        model.add(
            prism(
                key,
                kind,
                lev.id,
                "glazing" if kind == "window" else "door-set",
                [
                    w.at(a, mid - d),
                    w.at(b, mid - d),
                    w.at(b, mid + d),
                    w.at(a, mid + d),
                ],
                lev.z + sill,
                height,
                {"opening": key, "host": w.id, "swing": swing, "hinge": hinge},
            )
        )
        x1, y1 = w.at(a)
        x2, y2 = w.at(b)
        model.tables["openings.csv"].append(
            {
                "id": key,
                "level": lev.id,
                "wall": w.id,
                "kind": kind,
                "offset_mm": a,
                "width_mm": width,
                "sill_mm": sill,
                "height_mm": height,
                "x1_mm": x1,
                "y1_mm": y1,
                "x2_mm": x2,
                "y2_mm": y2,
                "swing": swing,
                "hinge": hinge,
            }
        )
        net -= height * width
        cursor = b
    segment("end", cursor, length, lev.height)
    model.tables["walls.csv"].append(
        {
            "id": w.id,
            "level": lev.id,
            "kind": "partition" if r.partition else "exterior",
            "x1_mm": w.start[0],
            "y1_mm": w.start[1],
            "x2_mm": w.end[0],
            "y2_mm": w.end[1],
            "length_mm": length,
            "thickness_mm": w.thickness,
            "height_mm": lev.height,
            "net_m2": net / 1e6,
        }
    )


def assemble(data, holes=None):
    model = Model(data, levels(data), tables={k: [] for k in HEADERS})
    if callable(holes):
        holes = {lev.id: holes(model, lev) for lev in model.levels.values()}
    runs = {r.wall.id: r for level in model.levels.values() for r in perimeter(level)}
    parts = defaultdict(list)
    for row in data.get("partitions", []):
        fields(row, "id level start end thickness_mm")
        key = ident(row["id"])
        require(
            key not in runs and ident(row["level"]) in model.levels,
            "Duplicate wall or unknown partition level",
        )
        lev = model.levels[row["level"]]
        a, b = point(row["start"]), point(row["end"])
        require((a[0] == b[0]) != (a[1] == b[1]), "Partitions must be orthogonal")
        w = Wall(
            key, a, b, number(row["thickness_mm"], "partition thickness", 10, 1000)
        )
        run = Run(w, lev, 0, dist(a, b), True)
        poly = Polygon(run.shape(0, dist(a, b)))
        require(
            lev.interior.buffer(EPS).covers(poly)
            and all(p.intersection(poly).area < EPS for p in parts[lev.id]),
            f"Partition {key} must stop at wall faces",
        )
        parts[lev.id].append(poly)
        runs[key] = run
    openings = defaultdict(list)
    for row in data.get("openings", []):
        fields(row, "id wall kind offset_mm width_mm height_mm", "sill_mm swing hinge")
        require(
            isinstance(row["wall"], str) and row["wall"] in runs,
            f"Missing opening host for {row['id']}",
        )
        openings[row["wall"]].append(row)
    for key, run in runs.items():
        build_wall(model, run, openings[key])
    for level in model.levels.values():
        slab(model, level, (holes or {}).get(level.id, []), parts[level.id])
    foundation(model)
    return model
