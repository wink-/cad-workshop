"""Shared millimetre workpiece and machining specifications. XYZ is right, back, up."""

from dataclasses import dataclass, field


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
    length_mm: float | None = None
    mate: str | None = None
    face: str | None = None
    diameter_mm: float | None = None
    basis: str | None = None

    @property
    def is_mounting_fastener(self) -> bool:
        """Distinguish a fitting's mounting hardware from the fitting itself."""
        words = self.kind.lower().replace("_", "-").split("-")
        fittings = {"slide", "handle", "pull", "knob", "clip", "hinge", "bracket"}
        return any(
            word in {"screw", "bolt"} and fittings.intersection(words[:i])
            for i, word in enumerate(words)
        )


@dataclass(frozen=True)
class Wing:
    id: str
    piece: str
    cleat: str | None
    hinge_edge: str
    hinge_origin: tuple
    fold_deg: float = -90.0
    bracket_clearance_mm: float = 0.0
    bracket_positions: tuple[float, ...] = ()
    bracket_arm_height_mm: float | None = None


@dataclass(frozen=True)
class Keepout:
    id: str
    origin: tuple
    size: tuple
    label: str = ""
    arsenal_ref: str | None = None
    mode: str = "both"


@dataclass(frozen=True)
class FlipTop:
    id: str
    pieces: tuple[str, ...]
    keepouts: tuple[str, ...] = ()
    axis: str = "x"
    pivot: tuple[float, float, float] = (0.0, 0.0, 0.0)
    sweep_deg: float = 180.0


@dataclass(frozen=True)
class EdgeProfile:
    id: str
    piece: str
    face: str
    edges: tuple[str, ...]
    kind: str
    size_mm: float
    depth_mm: float | None = None


@dataclass
class Job:
    pieces: list[Piece]
    operations: list[Op]
    hardware: list[Hardware]
    steps: list[str]
    wings: list[Wing] = field(default_factory=list)
    casters: dict | None = None
    keepouts: list[Keepout] = field(default_factory=list)
    appearance: dict | None = None
    cart_motion: dict | None = None
    flip_tops: list[FlipTop] = field(default_factory=list)
    edge_profiles: list[EdgeProfile] = field(default_factory=list)
    pull_mounts: dict[str, tuple[str, float]] = field(default_factory=dict)
    connections: list[dict] = field(default_factory=list)
