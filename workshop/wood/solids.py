"""Machined stock in assembly coordinates, including joint cheeks and blind drilling."""

import json
from collections import defaultdict
from itertools import combinations
from math import dist, isclose, pi, prod

from ..parts.catalog import require
from ..review.delta import volume

AXES = "xyz"


def features(job):
    groups = defaultdict(list)
    for op in job.operations:
        groups[op.piece].append(op)
    return groups


def local(piece, op):
    """Map a face-local feature to its bottom centre and inward direction."""
    axis = AXES.index(op.face[0])
    sign = 1 if op.face[1] == "-" else -1
    require(0 < op.depth <= piece.size[axis] + 1e-6, f"Bad depth for {op.id}")
    require(
        len(op.size) in (1, 2) and min(op.size) > 0, f"Bad tool dimensions for {op.id}"
    )
    other = [i for i in range(3) if i != axis]
    lo = list(piece.origin)
    if sign < 0:
        lo[axis] += piece.size[axis]
    direction = [0] * 3
    direction[axis] = sign
    for i, j in enumerate(other):
        offset = op.uv[i] - (op.size[0] / 2 if len(op.size) == 1 else 0)
        dim = op.size[i % len(op.size)]
        require(
            -1e-6 <= offset and offset + dim <= piece.size[j] + 1e-6,
            f"Cut outside stock at {op.id}",
        )
        lo[j] += op.uv[i]
    return axis, other, sign, lo, direction


def cutter(piece, op):
    from build123d import Plane, Pos, Solid

    a, other, s, start, direction = local(piece, op)
    # Extend out through free space, but never beyond the floor of a blind cut.
    depth = op.depth + 1 + (1 if abs(piece.size[a] - op.depth) < 1e-6 else 0)
    start[a] -= s
    if len(op.size) == 1:
        return Solid.make_cylinder(
            op.size[0] / 2, depth, Plane(origin=start, z_dir=direction)
        )
    size = [0] * 3
    size[a] = depth
    if s < 0:
        start[a] -= depth
    for i, k in enumerate(other):
        size[k] = op.size[i]
    return Pos(*start) * Solid.make_box(*size)


def body(p, ops):
    from build123d import Color, Pos, Solid

    part = Pos(*p.origin) * Solid.make_box(*p.size)
    if ops:
        part = part.cut(*(cutter(p, op) for op in ops))
    require(
        part.is_valid and len(part.solids()) == 1,
        f"Machining split or invalidated {p.id}",
    )
    part.label = p.id
    part.color = Color(
        "burlywood"
        if p.stock == "board"
        else "wheat"
        if p.role != "back"
        else "cadetblue"
    )
    return part


def viewer_meshes(job, parts, bounds):
    """Share named pieces, outlines and exploded positions with cad inspect."""
    from build123d import GeomType
    from ..review.assembly import Item
    from ..review.model import mesh

    groups = features(job)
    meshes = []
    for p, s in zip(job.pieces, parts, strict=True):
        obj = mesh(Item(p.id, s, p.role))
        for edge in s.edges():
            if edge.geom_type != GeomType.LINE:
                continue
            k = len(obj["points"])
            obj["points"].extend([list(edge.start_point()), list(edge.end_point())])
            obj["edges"].append([k, k + 1])
        obj["detail"] += f" · {p.material} · {len(groups[p.id])} operations"
        front = any(token in p.id for token in ("drawer", "door", "front"))
        obj["role"] = (
            "joist"
            if p.stock == "board"
            else "model"
            if front
            else "bearing"
            if "back" in p.id
            else "gable"
        )
        delta = [(p.origin[k] + p.size[k] / 2 - bounds[k] / 2) * 0.42 for k in range(3)]
        if front:
            delta[1] -= bounds[1] * 0.36
        if p.id.startswith("top"):
            delta[2] += bounds[2] * 0.28
        obj["offset"] = delta
        meshes.append(obj)
    return meshes


def write(stage, job, data):
    from build123d import Compound, export_step
    from ..buildings.viewer import page

    groups = features(job)
    parts = [body(p, groups[p.id]) for p in job.pieces]
    require(
        export_step(Compound(label="Woodwork", children=parts), stage / "model.step"),
        "Could not export wood assembly",
    )
    bounds = [data[k + "_mm"] for k in ("width", "depth", "height")]
    meshes = viewer_meshes(job, parts, bounds)
    dims = " × ".join(f"{n:g}" for n in bounds)
    html = page(
        json.dumps([meshes], separators=(",", ":")),
        data["name"],
        f"{dims} mm   /   {len(parts)} wood parts   /   {len(job.operations)} operations",
    )
    (stage / "model.html").write_text(
        html.replace("Open building.step or framing.step", "Open model.step"),
        encoding="utf8",
    )


def verify(path, job, data):
    from build123d import import_step

    root = import_step(path)
    parts = {part.label: part for part in root.children}
    require(
        len(root.solids()) == len(job.pieces) == len(parts)
        and set(parts) == {p.id for p in job.pieces},
        "Incorrect STEP component names or counts",
    )
    box = root.bounding_box()
    require(
        dist(box.min, (0, 0, 0)) < 1e-3
        and dist(box.size, [data[k + "_mm"] for k in ("width", "depth", "height")])
        < 1e-3,
        "Unexpected assembled envelope",
    )
    groups = features(job)
    net = 0
    boxes = {}
    for p in job.pieces:
        part = parts[p.id]
        limits = part.bounding_box()
        boxes[p.id] = limits
        require(
            len(part.solids()) == 1
            and part.is_valid
            and dist(limits.min, p.origin) < 0.001
            and dist(limits.size, p.size) < 0.001,
            f"Incorrect STEP placement for {p.id}",
        )
        expected = prod(p.size)
        solid = part.solids()[0]
        for op in groups[p.id]:
            a, other, s, origin, _ = local(p, op)
            if len(op.size) == 1:
                area = pi * op.size[0] ** 2 / 4
            else:
                area = prod(op.size)
                for i, k in enumerate(other):
                    origin[k] += op.size[i] / 2
            expected -= area * op.depth
            origin[a] += s * op.depth / 2
            require(
                not solid.is_inside(tuple(origin)), f"Missing cut in STEP at {op.id}"
            )
        require(
            isclose(part.volume, expected, rel_tol=1e-8, abs_tol=0.001),
            f"Incorrect removed volume on {p.id}",
        )
        net += part.volume
    for a, b in combinations(parts, 2):
        left, right = boxes[a], boxes[b]
        if all(
            min(i, j) - max(u, v) > 1e-5
            for i, j, u, v in zip(left.max, right.max, left.min, right.min)
        ):
            require(
                volume(parts[a].intersect(parts[b])) < 1e-4,
                f"Wood solids interfere at {a} and {b}",
            )
    return dict(
        step_solids=len(parts),
        verified_operations=len(job.operations),
        net_wood_mm3=round(net, 3),
        clashes=0,
    )
