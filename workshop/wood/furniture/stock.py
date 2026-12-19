"""Dimensional stock and simple face-local drilling for furniture assemblies."""

from ...parts.catalog import require
from ..types import Hardware, Job, Keepout, Op, Piece, Wing

# Billed per item, including mounting screws for each fitting.
PRICES = {
    "case-screw": 0.12,
    "top-screw": 0.15,
    "shelf-pin": 0.20,
    "hinge": 3.50,
    "slide": 9.0,
    "handle": 4.0,
}


class Builder:
    def __init__(self, data):
        self.job = Job([], [], [], [], [], data.get("casters"), [])
        self.imperial = bool(data.get("_imperial_clearances", False))
        self.material = data["material"]
        self.t = data["thickness_mm"]
        self.case = data["case"]
        self.fittings = data["hardware"]
        self.costs = data["prices"]

    def add(self, piece):
        require(min(piece.size) > 0, f"Check stock size for {piece.id}")
        self.job.pieces.append(piece)
        return piece

    def sheet(
        self, name, role, origin, size, normal=2, *, material=None, grain="width"
    ):
        axes = ((1, 2, 0), (0, 2, 1), (0, 1, 2))[normal]
        return self.add(
            Piece(
                name,
                origin,
                size,
                material or self.material,
                "sheet",
                axes,
                grain,
                role,
            )
        )

    def drill(self, p, name, face, uv, diameter, depth, kind="pilot"):
        normal = "xyz".index(face[0])
        spans = [v for i, v in enumerate(p.size) if i != normal]
        require(
            all(diameter / 2 < n < span - diameter / 2 for n, span in zip(uv, spans))
            and 0 < depth <= p.size[normal],
            f"Drilling {name} does not fit on {p.id}",
        )
        self.job.operations.append(
            Op(f"{p.id}-{name}", p.id, face, uv, (diameter,), depth, kind)
        )

    def fitting(self, p, name, kind, face, uv, *, length_mm=None):
        axis = "xyz".index(face[0])
        local = list(uv)
        local.insert(axis, p.size[axis] if face[1] == "+" else 0)
        at = tuple(a + b for a, b in zip(p.origin, local))
        self.job.hardware.append(
            Hardware(f"{p.id}-{name}", kind, p.id, at, self.costs[kind], length_mm)
        )

    def wing(self, wing):
        self.job.wings.append(wing)
        return wing

    def keepout(self, keepout: Keepout):
        self.job.keepouts.append(keepout)
        return keepout
