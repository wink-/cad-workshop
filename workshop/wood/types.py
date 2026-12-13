"""Shared millimetre workpiece and machining specifications. XYZ is right, back, up."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Piece:
    id: str
    origin: tuple
    size: tuple
    material: str
    stock: str = "sheet"
    axes: tuple = (0, 1, 2)
    grain: str = "width"
    role: str = "panel"


@dataclass(frozen=True)
class Op:
    """UV is local to stock minimum, on the two remaining axes in ascending order."""

    id: str
    piece: str
    face: str
    uv: tuple
    size: tuple
    depth: float
    kind: str


@dataclass(frozen=True)
class Hardware:
    id: str
    kind: str
    piece: str
    at: tuple
    unit_cost: float


@dataclass
class Job:
    pieces: list[Piece]
    operations: list[Op]
    hardware: list[Hardware]
    steps: list[str]
