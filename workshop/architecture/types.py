"""Shared world-space storeys and planar extrusions for all architectural outputs."""

import re
from dataclasses import dataclass, field
from functools import cached_property
from math import isfinite

import numpy as np
from shapely.geometry import MultiPoint, Polygon

from ..parts.catalog import require

XY = tuple[float, float]
Point = tuple[float, float, float]


def ident(value):
    require(
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,39}", value),
        f"Invalid design ID {value!r}",
    )
    return value


def number(v, label, minimum=None, maximum=None):
    require(
        type(v) in (int, float) and abs(v) <= 1e12 and isfinite(v),
        f"Expected a finite number for {label}",
    )
    require(minimum is None or v >= minimum, f"{label} must be at least {minimum}")
    require(maximum is None or v <= maximum, f"{label} must be at most {maximum}")
    return float(v)


def fields(mapping, required, optional=()):
    def keys(names):
        return set(names.split() if isinstance(names, str) else names)

    require(isinstance(mapping, dict), "Expected a table of parameters")
    missing = keys(required) - mapping.keys()
    unknown = mapping.keys() - keys(required) - keys(optional)
    require(not missing, f"Missing fields {sorted(missing)}")
    require(not unknown, f"Unexpected fields {sorted(unknown)}")


@dataclass(frozen=True)
class Element:
    id: str
    role: str
    level: str
    material: str
    bottom: tuple[Point, ...]
    vector: Point
    props: dict = field(default_factory=dict)

    @cached_property
    def top(self):
        return tuple(
            tuple(a + b for a, b in zip(p, self.vector, strict=True))
            for p in self.bottom
        )

    @cached_property
    def points(self):
        return tuple(self.bottom) + self.top

    @cached_property
    def bounds(self):
        cols = list(zip(*self.points, strict=True))
        return tuple(f(col) for f in (min, max) for col in cols)

    @cached_property
    def area_vector(self):
        verts = np.array(self.bottom, dtype=float)
        relative = verts - verts[0]
        return np.cross(relative, np.roll(relative, -1, axis=0)).sum(axis=0) / 2

    @cached_property
    def volume(self):
        return abs(float(self.area_vector @ self.vector))

    @cached_property
    def footprint(self):
        if self.vector[:2] == (0, 0):
            return Polygon([p[:2] for p in self.bottom])
        return MultiPoint([p[:2] for p in self.points]).convex_hull

    def check(self):
        require(
            re.fullmatch(r"[A-Za-z0-9][a-zA-Z0-9_.-]{0,89}", self.id),
            f"Invalid element ID {self.id}",
        )
        require(
            len(self.bottom) >= 3
            and all(len(p) == 3 and all(isfinite(t) for t in p) for p in self.points)
            and self.volume > 1e-6,
            f"Degenerate extrusion at {self.id}",
        )
        ring = np.array(self.bottom)
        normal = self.area_vector / np.linalg.norm(self.area_vector)
        require(
            np.max(np.abs((ring - ring[0]) @ normal)) < 1e-4,
            f"Nonplanar face at {self.id}",
        )
        require(
            Polygon(np.delete(ring, np.argmax(abs(normal)), axis=1)).is_valid,
            f"Invalid face at {self.id}",
        )


def prism(id, role, level, material, xy, z, height, props=None):
    require(height > 0, f"Invalid height on {id}")
    return Element(
        id,
        role,
        level,
        material,
        tuple((x, y, z) for x, y in xy),
        (0, 0, height),
        props or {},
    )


def box(id, role, level, material, x, y, z, dx, dy, dz, props=None):
    require(dx > 0 and dy > 0, f"Invalid dimensions on {id}")
    return prism(
        id,
        role,
        level,
        material,
        [(x, y), (x + dx, y), (x + dx, y + dy), (x, y + dy)],
        z,
        dz,
        props,
    )


@dataclass(frozen=True)
class Level:
    id: str
    z: float
    height: float
    slab: float
    wall: float
    outline: tuple[XY, ...]

    @cached_property
    def polygon(self):
        return Polygon(self.outline)

    @cached_property
    def interior(self):
        return self.polygon.buffer(-self.wall, join_style="mitre")


@dataclass
class Model:
    data: dict
    levels: dict[str, Level] = field(default_factory=dict)
    elements: list[Element] = field(default_factory=list)
    tables: dict[str, list[dict]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    source: bytes = b""

    @property
    def level_label(self):
        return "1 level" if len(self.levels) == 1 else f"{len(self.levels)} levels"

    def add(self, element):
        require(isinstance(element, Element), "Expected architectural element")
        require(element.level in self.levels, f"Unknown level on {element.id}")
        require(
            not any(e.id == element.id for e in self.elements),
            f"Duplicate element ID {element.id}",
        )
        require(len(self.elements) < 5000, "Project exceeds 5000 elements")
        element.check()
        self.elements.append(element)
        return element
