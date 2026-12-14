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


_BOX_FACES = (
    (0, 3, 2),
    (0, 2, 1),
    (4, 5, 6),
    (4, 6, 7),
    (0, 1, 5),
    (0, 5, 4),
    (2, 3, 7),
    (2, 7, 6),
    (0, 4, 7),
    (0, 7, 3),
    (1, 2, 6),
    (1, 6, 5),
)
_BOX_EDGES = (
    (0, 1),
    (1, 2),
    (2, 3),
    (3, 0),
    (4, 5),
    (5, 6),
    (6, 7),
    (7, 4),
    (0, 4),
    (1, 5),
    (2, 6),
    (3, 7),
)


def _coords(values):
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > 1e-7:
            out.append(v)
    return out


def _rect_mesh(p, ops):
    from .instructions import _blocks

    blocks = _blocks(p, ops)
    xs = _coords(v for lo, hi in blocks for v in (lo[0], hi[0]))
    ys = _coords(v for lo, hi in blocks for v in (lo[1], hi[1]))
    zs = _coords(v for lo, hi in blocks for v in (lo[2], hi[2]))
    nx, ny, nz = len(xs) - 1, len(ys) - 1, len(zs) - 1
    occ = [[[False] * nz for _ in range(ny)] for _ in range(nx)]
    for ix in range(nx):
        mx = 0.5 * (xs[ix] + xs[ix + 1])
        for iy in range(ny):
            my = 0.5 * (ys[iy] + ys[iy + 1])
            for iz in range(nz):
                mz = 0.5 * (zs[iz] + zs[iz + 1])
                occ[ix][iy][iz] = any(
                    lo[0] - 1e-7 <= mx <= hi[0] + 1e-7
                    and lo[1] - 1e-7 <= my <= hi[1] + 1e-7
                    and lo[2] - 1e-7 <= mz <= hi[2] + 1e-7
                    for lo, hi in blocks
                )
    points = []
    lookup = {}

    def vid(x, y, z):
        key = (round(x, 6) + 0.0, round(y, 6) + 0.0, round(z, 6) + 0.0)
        idx = lookup.get(key)
        if idx is None:
            idx = len(points)
            lookup[key] = idx
            points.append([key[0], key[1], key[2]])
        return idx

    faces = []

    def emit_quads(grid, nu, nv, make_pt, flip):
        for u0 in range(nu):
            for v0 in range(nv):
                if not grid[u0][v0]:
                    continue
                u1 = u0 + 1
                while u1 < nu and grid[u1][v0]:
                    u1 += 1
                v1 = v0 + 1
                while v1 < nv and all(grid[u][v1] for u in range(u0, u1)):
                    v1 += 1
                for u in range(u0, u1):
                    for v in range(v0, v1):
                        grid[u][v] = False
                i0 = vid(*make_pt(u0, v0))
                i1 = vid(*make_pt(u1, v0))
                i2 = vid(*make_pt(u1, v1))
                i3 = vid(*make_pt(u0, v1))
                if flip:
                    faces.append([i0, i2, i1])
                    faces.append([i0, i3, i2])
                else:
                    faces.append([i0, i1, i2])
                    faces.append([i0, i2, i3])

    for ix in range(nx + 1):
        for sign, flip in ((-1, True), (1, False)):
            src = ix if sign == -1 else ix - 1
            if not (0 <= src < nx):
                continue
            nbr = src + sign
            grid = [
                [
                    occ[src][iy][iz]
                    and not (0 <= nbr < nx and occ[nbr][iy][iz])
                    for iz in range(nz)
                ]
                for iy in range(ny)
            ]
            x = xs[ix]
            emit_quads(grid, ny, nz, lambda u, v, x=x: (x, ys[u], zs[v]), flip)

    for iy in range(ny + 1):
        for sign, flip in ((-1, False), (1, True)):
            src = iy if sign == -1 else iy - 1
            if not (0 <= src < ny):
                continue
            nbr = src + sign
            grid = [
                [
                    occ[ix][src][iz]
                    and not (0 <= nbr < ny and occ[ix][nbr][iz])
                    for iz in range(nz)
                ]
                for ix in range(nx)
            ]
            y = ys[iy]
            emit_quads(grid, nx, nz, lambda u, v, y=y: (xs[u], y, zs[v]), flip)

    for iz in range(nz + 1):
        for sign, flip in ((-1, True), (1, False)):
            src = iz if sign == -1 else iz - 1
            if not (0 <= src < nz):
                continue
            nbr = src + sign
            grid = [
                [
                    occ[ix][iy][src]
                    and not (0 <= nbr < nz and occ[ix][iy][nbr])
                    for iy in range(ny)
                ]
                for ix in range(nx)
            ]
            z = zs[iz]
            emit_quads(grid, nx, ny, lambda u, v, z=z: (xs[u], ys[v], z), flip)

    def is_edge(c00, c10, c01, c11):
        tot = c00 + c10 + c01 + c11
        return tot in (1, 3) or (tot == 2 and c00 == c11 and c01 == c10)

    def cell(ix, iy, iz):
        return 0 <= ix < nx and 0 <= iy < ny and 0 <= iz < nz and occ[ix][iy][iz]

    edges = []
    for iy in range(ny + 1):
        for iz in range(nz + 1):
            start = None
            for ix in range(nx):
                if is_edge(
                    cell(ix, iy - 1, iz - 1),
                    cell(ix, iy, iz - 1),
                    cell(ix, iy - 1, iz),
                    cell(ix, iy, iz),
                ):
                    if start is None:
                        start = ix
                elif start is not None:
                    edges.append(
                        [
                            vid(xs[start], ys[iy], zs[iz]),
                            vid(xs[ix], ys[iy], zs[iz]),
                        ]
                    )
                    start = None
            if start is not None:
                edges.append(
                    [vid(xs[start], ys[iy], zs[iz]), vid(xs[nx], ys[iy], zs[iz])]
                )
    for ix in range(nx + 1):
        for iz in range(nz + 1):
            start = None
            for iy in range(ny):
                if is_edge(
                    cell(ix - 1, iy, iz - 1),
                    cell(ix, iy, iz - 1),
                    cell(ix - 1, iy, iz),
                    cell(ix, iy, iz),
                ):
                    if start is None:
                        start = iy
                elif start is not None:
                    edges.append(
                        [
                            vid(xs[ix], ys[start], zs[iz]),
                            vid(xs[ix], ys[iy], zs[iz]),
                        ]
                    )
                    start = None
            if start is not None:
                edges.append(
                    [vid(xs[ix], ys[start], zs[iz]), vid(xs[ix], ys[ny], zs[iz])]
                )
    for ix in range(nx + 1):
        for iy in range(ny + 1):
            start = None
            for iz in range(nz):
                if is_edge(
                    cell(ix - 1, iy - 1, iz),
                    cell(ix, iy - 1, iz),
                    cell(ix - 1, iy, iz),
                    cell(ix, iy, iz),
                ):
                    if start is None:
                        start = iz
                elif start is not None:
                    edges.append(
                        [
                            vid(xs[ix], ys[iy], zs[start]),
                            vid(xs[ix], ys[iy], zs[iz]),
                        ]
                    )
                    start = None
            if start is not None:
                edges.append(
                    [vid(xs[ix], ys[iy], zs[start]), vid(xs[ix], ys[iy], zs[nz])]
                )

    return points, faces, edges


def viewer_meshes(job, parts, bounds):
    """Share named pieces, outlines and exploded positions with cad inspect."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    from ..exchange import tessellate_shape

    groups = features(job)
    meshes = []
    for p, s in zip(job.pieces, parts, strict=True):
        ops = groups[p.id]
        size = " × ".join(f"{v:.2f}" for v in p.size)
        if not ops:
            x0, y0, z0 = p.origin
            sx, sy, sz = p.size
            rx0, ry0, rz0 = round(x0, 6), round(y0, 6), round(z0, 6)
            rx1, ry1, rz1 = round(x0 + sx, 6), round(y0 + sy, 6), round(z0 + sz, 6)
            points = [
                [rx0, ry0, rz0],
                [rx1, ry0, rz0],
                [rx1, ry1, rz0],
                [rx0, ry1, rz0],
                [rx0, ry0, rz1],
                [rx1, ry0, rz1],
                [rx1, ry1, rz1],
                [rx0, ry1, rz1],
            ]
            faces = [list(tri) for tri in _BOX_FACES]
            edges = [list(edge) for edge in _BOX_EDGES]
        elif all(len(op.size) == 2 for op in ops):
            points, faces, edges = _rect_mesh(p, ops)
        else:
            pts, raw_faces = tessellate_shape(s, 1.0, 0.8, relative=False)
            points = [[round(x, 6), round(y, 6), round(z, 6)] for x, y, z in pts]
            faces = [list(tri) for tri in raw_faces]
            edges = []
            emap = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(s.wrapped, TopAbs_EDGE, emap)
            for idx in range(1, emap.Extent() + 1):
                edge = TopoDS.Edge_s(emap.FindKey(idx))
                curve = BRepAdaptor_Curve(edge)
                if curve.GetType() == GeomAbs_Line:
                    p1 = curve.Value(curve.FirstParameter())
                    p2 = curve.Value(curve.LastParameter())
                    k = len(points)
                    points.append(
                        [round(p1.X(), 6), round(p1.Y(), 6), round(p1.Z(), 6)]
                    )
                    points.append(
                        [round(p2.X(), 6), round(p2.Y(), 6), round(p2.Z(), 6)]
                    )
                    edges.append([k, k + 1])
        front = any(token in p.id for token in ("drawer", "door", "front"))
        role = (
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
        meshes.append(
            {
                "id": p.id,
                "detail": f"{p.id}  /  {p.role}  ·  {size} mm · {p.material} · {len(ops)} operations",
                "points": points,
                "faces": faces,
                "edges": edges,
                "role": role,
                "offset": delta,
            }
        )
    return meshes


def write(stage, job, data):
    from build123d import Compound, export_step
    from ..buildings.viewer import page

    groups = features(job)
    parts = [body(p, groups[p.id]) for p in job.pieces]
    require(
        export_step(
            Compound(label="Woodwork", children=parts),
            stage / "model.step",
            write_pcurves=False,
        ),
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
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_IN
    from build123d import import_step

    root = import_step(path)
    parts = {part.label: part for part in root.children}
    require(
        len(root.solids()) == len(job.pieces) == len(parts)
        and set(parts) == {p.id for p in job.pieces}
        and BRepCheck_Analyzer(root.wrapped, True, False).IsValid(),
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
        part_solids = part.solids()
        require(
            len(part_solids) == 1
            and dist(limits.min, p.origin) < 0.001
            and dist(limits.size, p.size) < 0.001,
            f"Incorrect STEP placement for {p.id}",
        )
        expected = prod(p.size)
        solid = part_solids[0]
        ops = groups[p.id]
        if ops:
            clf = BRepClass3d_SolidClassifier(solid.wrapped)
            for op in ops:
                a, other, s, origin, _ = local(p, op)
                if len(op.size) == 1:
                    area = pi * op.size[0] ** 2 / 4
                else:
                    area = prod(op.size)
                    for i, k in enumerate(other):
                        origin[k] += op.size[i] / 2
                expected -= area * op.depth
                origin[a] += s * op.depth / 2
                clf.Perform(gp_Pnt(*origin), 1e-6)
                require(
                    not (clf.State() == TopAbs_IN or clf.IsOnAFace()),
                    f"Missing cut in STEP at {op.id}",
                )
        vol = part.volume
        require(
            isclose(vol, expected, rel_tol=1e-8, abs_tol=0.001),
            f"Incorrect removed volume on {p.id}",
        )
        net += vol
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
