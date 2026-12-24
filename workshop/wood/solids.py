"""Machined stock in assembly coordinates, including joint cheeks and blind drilling."""

import json
from collections import defaultdict
from itertools import combinations
from math import cos, dist, isclose, pi, prod, radians, sin

from ..parts.catalog import require
from ..review.delta import volume

AXES = "xyz"
MIN_WEB_MM = 3.0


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


def counterbore_core(op, ops):
    """Find the exact concentric through cut paired with this recessed seat."""
    cores = [cut for cut in ops if cut.piece == op.piece and cut.kind == "screw-clearance" and
             cut.id + "-recess" == op.id and cut.face == op.face and cut.uv == op.uv
             and cut.depth > op.depth and cut.size[0] < op.size[0]]
    require(len(cores) == 1, f"Missing matching clearance bore for {op.id}")
    return cores[0].size[0]


def bore_volume(op, ops):
    # Count the through cylinder once, then only the annulus down to the seat.
    core = counterbore_core(op, ops) if op.kind == "counterbore" else 0
    return pi * (op.size[0] ** 2 - core ** 2) * op.depth / 4


def _op_box(piece, op):
    """Piece-local [0, size] bounding box for a machining operation."""
    axis = AXES.index(op.face[0])
    other = [i for i in range(3) if i != axis]
    lo = [0.0, 0.0, 0.0]
    hi = [0.0, 0.0, 0.0]
    if op.face[1] == "-":
        lo[axis] = 0.0
        hi[axis] = op.depth
    else:
        lo[axis] = piece.size[axis] - op.depth
        hi[axis] = piece.size[axis]
    for i, j in enumerate(other):
        if len(op.size) == 1:
            r = op.size[0] / 2
            lo[j] = op.uv[i] - r
            hi[j] = op.uv[i] + r
        else:
            lo[j] = op.uv[i]
            hi[j] = op.uv[i] + op.size[i]
    return tuple(lo), tuple(hi)


def expected_bounds(piece, ops):
    """Expected assembly (origin, size) after rectangular notches/grooves."""
    rect_ops = [op for op in ops if len(op.size) == 2]
    if not rect_ops:
        return piece.origin, piece.size
    from .instructions import _blocks

    blocks = _blocks(piece, rect_ops)
    require(blocks, f"Machining removed all material on {piece.id}")
    lo = tuple(min(b[0][k] for b in blocks) for k in range(3))
    hi = tuple(max(b[1][k] for b in blocks) for k in range(3))
    return lo, tuple(hi[k] - lo[k] for k in range(3))


def check_fastener_web(job, min_web_mm=MIN_WEB_MM):
    """Flag bores or hardware entering notched/grooved regions with insufficient remaining web."""
    groups = features(job)
    by_id = {p.id: p for p in job.pieces}
    violations = []
    for p in job.pieces:
        ops = groups[p.id]
        rect_ops = [op for op in ops if len(op.size) == 2]
        if not rect_ops:
            continue
        bore_ops = [op for op in ops if len(op.size) == 1]
        for bore in bore_ops:
            b_axis = AXES.index(bore.face[0])
            b_lo, b_hi = _op_box(p, bore)
            for rect in rect_ops:
                r_axis = AXES.index(rect.face[0])
                r_lo, r_hi = _op_box(p, rect)
                perp = [k for k in range(3) if k != b_axis]
                if not all(
                    min(b_hi[k], r_hi[k]) - max(b_lo[k], r_lo[k]) > 1e-6
                    for k in perp
                ):
                    continue
                if b_axis == r_axis:
                    if bore.face[1] != rect.face[1]:
                        rem = p.size[b_axis] - (bore.depth + rect.depth)
                    else:
                        rem = (
                            0.0
                            if rect.depth >= p.size[b_axis] - 1e-6
                            else p.size[b_axis] - max(bore.depth, rect.depth)
                        )
                else:
                    if b_hi[b_axis] <= r_lo[b_axis] + 1e-6:
                        rem = r_lo[b_axis] - b_hi[b_axis]
                    elif r_hi[b_axis] <= b_lo[b_axis] + 1e-6:
                        rem = b_lo[b_axis] - r_hi[b_axis]
                    else:
                        rem = 0.0
                if rem < min_web_mm - 1e-6:
                    violations.append(
                        f"{p.id}: bore {bore.id} ({bore.face}, depth {bore.depth:g} mm) "
                        f"leaves {rem:.2f} mm web to {rect.kind} {rect.id} "
                        f"(minimum {min_web_mm:g} mm)"
                    )
        # Flag hardware anchors placed directly inside a full-depth notch.
        full_notches = [
            (rect, _op_box(p, rect))
            for rect in rect_ops
            if rect.depth >= p.size[AXES.index(rect.face[0])] - 1e-6
        ]
        for hw in job.hardware:
            if hw.piece != p.id:
                continue
            rel = tuple(hw.at[k] - p.origin[k] for k in range(3))
            for rect, (r_lo, r_hi) in full_notches:
                if all(r_lo[k] - 1e-6 <= rel[k] <= r_hi[k] + 1e-6 for k in range(3)):
                    violations.append(
                        f"{p.id}: hardware {hw.id} lies inside full-depth {rect.kind} {rect.id}"
                    )
    return violations


def _wing_transform(wing, piece):
    """Return (pivot, axis_dir, angle_deg) mapping deployed wing/cleat to folded state."""
    hx, hy, hz = wing.hinge_origin
    dz = piece.size[2]
    axis_map = {
        "x-": (0.0, 1.0, 0.0),
        "x+": (0.0, -1.0, 0.0),
        "y-": (-1.0, 0.0, 0.0),
        "y+": (1.0, 0.0, 0.0),
    }
    axis_dir = axis_map[wing.hinge_edge]
    if wing.fold_deg < 0:
        return (hx, hy, hz), axis_dir, abs(wing.fold_deg)
    return (hx, hy, hz + dz), axis_dir, -abs(wing.fold_deg)


def _rotate_point(pt, pivot, axis_dir, angle_deg):
    theta = radians(angle_deg)
    c, s = cos(theta), sin(theta)
    kx, ky, kz = axis_dir
    vx, vy, vz = pt[0] - pivot[0], pt[1] - pivot[1], pt[2] - pivot[2]
    cx, cy, cz = ky * vz - kz * vy, kz * vx - kx * vz, kx * vy - ky * vx
    dot = kx * vx + ky * vy + kz * vz
    return [
        round(pivot[0] + vx * c + cx * s + kx * dot * (1 - c), 6),
        round(pivot[1] + vy * c + cy * s + ky * dot * (1 - c), 6),
        round(pivot[2] + vz * c + cz * s + kz * dot * (1 - c), 6),
    ]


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


def _profile_groups(job):
    groups = defaultdict(list)
    for prof in getattr(job, "edge_profiles", ()):
        groups[prof.piece].append(prof)
    return groups


def _face_plane_val(piece, face_spec):
    axis = AXES.index(face_spec[0])
    return axis, piece.origin[axis] + (piece.size[axis] if face_spec[1] == "+" else 0.0)


def _select_profile_edges(part, piece, prof):
    f_axis, f_val = _face_plane_val(piece, prof.face)
    side_checks = [_face_plane_val(piece, e) for e in prof.edges]
    selected = []
    for edge in part.edges():
        mid = edge.center()
        coords = (mid.X, mid.Y, mid.Z)
        if abs(coords[f_axis] - f_val) > 1e-2:
            continue
        if any(abs(coords[s_axis] - s_val) <= 1e-2 for s_axis, s_val in side_checks):
            selected.append(edge)
    return selected


def body(p, ops, edge_profiles=()):
    from build123d import Color, Pos, Solid

    part = Pos(*p.origin) * Solid.make_box(*p.size)
    if ops:
        part = part.cut(*(cutter(p, op) for op in ops))
        require(
            part.is_valid and len(part.solids()) == 1,
            f"Machining split or invalidated {p.id}",
        )
    for prof in edge_profiles:
        if prof.kind not in ("roundover", "chamfer"):
            continue
        sel = _select_profile_edges(part, p, prof)
        require(
            sel,
            f"Edge profile {prof.id} matched no B-Rep edges on {p.id}",
        )
        if prof.kind == "roundover":
            part = part.fillet(prof.size_mm, sel)
        else:
            part = part.chamfer(prof.size_mm, None, sel)
        require(
            part.is_valid and len(part.solids()) == 1,
            f"Edge profile {prof.id} invalidated {p.id}",
        )
    # OCC can return a single-solid compound after routing. STEP attaches
    # the style to the actual solid, so discard only that redundant wrapper.
    if part.shape_type == "Compound":
        (part,) = part.solids()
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


def attach_cart_motion(job, meshes):
    """Annotate stock before appending props. Leave ordinary models unchanged."""
    if job.cart_motion:
        meshes[0]["cartLayouts"] = job.cart_motion["labels"]
        meshes[0]["cartStations"] = [h.id for h in job.hardware]
        for piece, mesh in zip(job.pieces, meshes, strict=True):
            if piece.stock == "sheet":
                mesh["cartPanel"] = True
            if piece.id in job.cart_motion["moving"]:
                mesh["swing"] = job.cart_motion["moving"][piece.id]


def viewer_meshes(job, parts, bounds):
    """Share named pieces, outlines and exploded positions with cad inspect."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    from ..exchange import tessellate_shape
    from .appearance import resolve_piece_finish
    from .hardware_meshes import (
        build_hardware_meshes,
        build_keepout_silhouette_meshes,
        is_tote_keepout,
    )

    groups = features(job)
    if job.pieces:
        lo_all = [min(p.origin[k] for p in job.pieces) for k in range(3)]
        hi_all = [max(p.origin[k] + p.size[k] for p in job.pieces) for k in range(3)]
        center = [(lo_all[k] + hi_all[k]) / 2 for k in range(3)]
        span = [max(hi_all[k] - lo_all[k], bounds[k]) for k in range(3)]
    else:
        center = [bounds[k] / 2 for k in range(3)]
        span = list(bounds)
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
            if (front or p.role in ("wing", "wing-cleat"))
            else "bearing"
            if ("back" in p.id or p.role == "caster-block")
            else "gable"
        )
        delta = [(p.origin[k] + p.size[k] / 2 - center[k]) * 0.42 for k in range(3)]
        if front:
            delta[1] -= span[1] * 0.36
        if p.id.startswith("top"):
            delta[2] += span[2] * 0.28
        finish = resolve_piece_finish(p, getattr(job, "appearance", None))
        entry = {
            "id": p.id,
            "detail": f"{p.id}  /  {p.role}  ·  {size} mm · {p.material} · {len(ops)} operations",
            "points": points,
            "faces": faces,
            "edges": edges,
            "role": role,
            "offset": delta,
        }
        entry.update(finish)
        meshes.append(entry)
    attach_cart_motion(job, meshes)
    for k in job.keepouts:
        if is_tote_keepout(k):
            continue
        x0, y0, z0 = k.origin
        sx, sy, sz = k.size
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
        size = " × ".join(f"{v:.2f}" for v in k.size)
        detail = f"{k.id}  /  keep-out ({k.label or k.id})  ·  {size} mm"
        if k.arsenal_ref:
            detail += f" · arsenal:{k.arsenal_ref}"
        meshes.append(
            {
                "id": k.id,
                "detail": detail,
                "points": points,
                "faces": [list(tri) for tri in _BOX_FACES],
                "edges": [list(edge) for edge in _BOX_EDGES],
                "role": "keepout",
                "color": [0.88, 0.34, 0.16],
                "offset": [0.0, 0.0, 0.0],
            }
        )
    meshes.extend(build_hardware_meshes(job))
    meshes.extend(build_keepout_silhouette_meshes(job))
    return meshes


def _folded_viewer_meshes(job, meshes):
    from .hardware_meshes import build_folded_bracket_meshes

    by_id = {p.id: p for p in job.pieces}
    transforms = {}
    for w in job.wings:
        wp = by_id[w.piece]
        xf = _wing_transform(w, wp)
        transforms[w.piece] = xf
        if w.cleat:
            transforms[w.cleat] = xf
    folded_brackets = build_folded_bracket_meshes(job)
    out = []
    for entry in meshes:
        if entry.get("role") == "hardware":
            out.append(folded_brackets.get(entry["id"], entry))
            continue
        xf = transforms.get(entry["id"])
        if xf is None:
            out.append(entry)
            continue
        pivot, axis_dir, angle = xf
        pts = [_rotate_point(pt, pivot, axis_dir, angle) for pt in entry["points"]]
        out.append(
            {
                **entry,
                "points": pts,
                "detail": entry["detail"] + " [folded]",
            }
        )
    return out


def _flipped_viewer_meshes(job, meshes):
    transforms = []
    for ft in getattr(job, "flip_tops", ()):
        axis_dir = (1.0, 0.0, 0.0) if ft.axis == "x" else (0.0, 1.0, 0.0)
        transforms.append((set(ft.pieces), set(ft.keepouts), ft.pivot, axis_dir, ft.sweep_deg))
    piece_hw_ids = {}
    for h in job.hardware:
        piece_hw_ids[h.id] = h.piece
    out = []
    for entry in meshes:
        eid = entry["id"]
        matched = None
        for moving_p, moving_k, pivot, axis_dir, angle in transforms:
            if eid in moving_p or eid in moving_k:
                matched = (pivot, axis_dir, angle)
                break
            if any(eid.startswith(f"{kid}-") for kid in moving_k):
                matched = (pivot, axis_dir, angle)
                break
            if entry.get("role") == "hardware" and piece_hw_ids.get(eid) in moving_p:
                matched = (pivot, axis_dir, angle)
                break
        if matched is None:
            out.append(entry)
            continue
        pivot, axis_dir, angle = matched
        pts = [_rotate_point(pt, pivot, axis_dir, angle) for pt in entry["points"]]
        out.append(
            {
                **entry,
                "points": pts,
                "detail": entry["detail"] + " [flipped]",
            }
        )
    return out


def write(stage, job, data):
    from build123d import Color, Compound, export_step
    from .appearance import linear_rgb, resolve_piece_color
    from ..buildings.viewer import page
    from .instructions import _is_imperial

    groups = features(job)
    prof_groups = _profile_groups(job)
    parts = [body(p, groups[p.id], prof_groups[p.id]) for p in job.pieces]
    for p, part in zip(job.pieces, parts):
        if color := resolve_piece_color(p, job.appearance):
            part.color = Color(*linear_rgb(color))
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
    desc = f"{dims} mm   /   {len(parts)} wood parts   /   {len(job.operations)} operations"
    if job.keepouts:
        desc += f"   /   {len(job.keepouts)} keep-outs"
    default_units = "in" if _is_imperial(data) else "mm"
    flip_tops = getattr(job, "flip_tops", ())
    if job.wings and flip_tops:
        folded = _folded_viewer_meshes(job, meshes)
        flipped = _flipped_viewer_meshes(job, meshes)
        html = page(
            json.dumps([meshes, folded, flipped], separators=(",", ":")),
            data["name"],
            desc + f"   /   {len(job.wings)} folding wings   /   {len(flip_tops)} flip-tops",
            tabs=("Deployed", "Folded", "Flipped"),
            hide_roof=True,
            default_units=default_units,
        )
    elif job.wings:
        folded = _folded_viewer_meshes(job, meshes)
        html = page(
            json.dumps([meshes, folded], separators=(",", ":")),
            data["name"],
            desc + f"   /   {len(job.wings)} folding wings",
            tabs=("Deployed", "Folded"),
            hide_roof=True,
            default_units=default_units,
        )
    elif flip_tops:
        flipped = _flipped_viewer_meshes(job, meshes)
        html = page(
            json.dumps([meshes, flipped], separators=(",", ":")),
            data["name"],
            desc + f"   /   {len(flip_tops)} flip-tops",
            tabs=("Operating", "Flipped"),
            hide_roof=True,
            default_units=default_units,
        )
    else:
        html = page(
            json.dumps([meshes], separators=(",", ":")),
            data["name"],
            "Rest pose · " + desc if job.cart_motion else desc,
            cart_motion=bool(job.cart_motion),
            default_units=default_units,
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
    from build123d import Axis, Pos, Solid, import_step

    from .instructions import _blocks

    root = import_step(path)
    parts = {part.label: part for part in root.children}
    from .appearance import linear_rgb, resolve_piece_color

    check_colors = job.appearance and (data.get("requirements") or
                                       {"materials", "parts"}.intersection(job.appearance))
    verified_colors = 0
    require(
        len(root.solids()) == len(job.pieces) == len(parts)
        and set(parts) == {p.id for p in job.pieces}
        and BRepCheck_Analyzer(root.wrapped, True, False).IsValid(),
        "Incorrect STEP component names or counts",
    )
    groups = features(job)
    prof_groups = _profile_groups(job)
    has_ext = bool(
        data.get("extra_boards") or data.get("extra_panels") or job.wings
    )
    box = root.bounding_box()
    if not has_ext:
        require(
            dist(box.min, (0, 0, 0)) < 1e-3
            and dist(box.size, [data[k + "_mm"] for k in ("width", "depth", "height")])
            < 1e-3,
            "Unexpected assembled envelope",
        )
    else:
        bnds = [expected_bounds(p, groups[p.id]) for p in job.pieces]
        exp_min = tuple(min(o[k] for o, _ in bnds) for k in range(3))
        exp_max = tuple(max(o[k] + s[k] for o, s in bnds) for k in range(3))
        exp_size = tuple(exp_max[k] - exp_min[k] for k in range(3))
        require(
            dist(box.min, exp_min) < 1e-3 and dist(box.size, exp_size) < 1e-3,
            "Unexpected assembled envelope",
        )
    net = 0
    boxes = {}
    for p in job.pieces:
        part = parts[p.id]
        if check_colors and (rgb := resolve_piece_color(p, job.appearance)):
            require(part.color is not None and dist(tuple(part.color)[:3], linear_rgb(rgb)) < .0001,
                    f"Incorrect STEP finish for {p.id}")
            verified_colors += 1
        limits = part.bounding_box()
        boxes[p.id] = limits
        ops = groups[p.id]
        exp_origin, exp_p_size = expected_bounds(p, ops)
        part_solids = part.solids()
        require(
            len(part_solids) == 1
            and dist(limits.min, exp_origin) < 0.001
            and dist(limits.size, exp_p_size) < 0.001,
            f"Incorrect STEP placement for {p.id}",
        )
        rect_ops = [op for op in ops if len(op.size) == 2]
        bore_ops = [op for op in ops if len(op.size) == 1]
        profs = prof_groups[p.id]
        has_routed = any(pr.kind in ("roundover", "chamfer") for pr in profs)
        if has_routed:
            expected = body(p, ops, profs).volume
        else:
            if rect_ops:
                expected = sum(
                    prod(hi[k] - lo[k] for k in range(3))
                    for lo, hi in _blocks(p, rect_ops)
                )
            else:
                expected = prod(p.size)
        solid = part_solids[0]
        if ops:
            clf = BRepClass3d_SolidClassifier(solid.wrapped)
            for op in ops:
                a, other, s, origin, _ = local(p, op)
                if not has_routed and len(op.size) == 1:
                    expected -= bore_volume(op, bore_ops)
                elif len(op.size) == 2:
                    for i, k in enumerate(other):
                        origin[k] += op.size[i] / 2
                if op.kind == "counterbore":
                    # Probing the centre would also pass with just the through hole.
                    origin[other[0]] += (op.size[0] + counterbore_core(op, bore_ops)) / 4
                    below = list(origin)
                    below[a] += s * (op.depth + min(0.1, (p.size[a] - op.depth) / 2))
                    clf.Perform(gp_Pnt(*below), 1e-6)
                    require(clf.State() == TopAbs_IN, f"Missing counterbore seat in STEP at {op.id}")
                origin[a] += s * op.depth / 2
                clf.Perform(gp_Pnt(*origin), 1e-6)
                require(
                    not (clf.State() == TopAbs_IN or clf.IsOnAFace()),
                    f"Missing cut in STEP at {op.id}",
                )
        vol = part.volume
        require(
            isclose(
                vol,
                expected,
                rel_tol=1e-4 if has_routed else 1e-8,
                abs_tol=0.05 if has_routed else 0.001,
            ),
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
    result = dict(
        step_solids=len(parts),
        verified_operations=len(job.operations),
        net_wood_mm3=round(net, 3),
        clashes=0,
    )
    keepout_solids = [
        (k, Pos(*k.origin) * Solid.make_box(*k.size)) for k in job.keepouts
    ]
    for k, k_solid in keepout_solids:
        if k.mode not in ("both", "deployed"):
            continue
        kb = k_solid.bounding_box()
        for pid, part in parts.items():
            pb = boxes[pid]
            if all(
                min(i, j) - max(u, v) > 1e-5
                for i, j, u, v in zip(pb.max, kb.max, pb.min, kb.min)
            ):
                require(
                    volume(part.intersect(k_solid)) < 1e-4,
                    f"Wood solid {pid} interferes with keep-out {k.id}",
                )
    verified_wing_brackets = 0
    if job.wings:
        by_id = {p.id: p for p in job.pieces}
        folded_parts = dict(parts)
        folded_boxes = dict(boxes)
        wing_piece_ids = set()
        for w in job.wings:
            wp = by_id[w.piece]
            pivot, axis_dir, angle = _wing_transform(w, wp)
            rot_axis = Axis(pivot, axis_dir)
            for pid in (w.piece, *((w.cleat,) if w.cleat else ())):
                wing_piece_ids.add(pid)
                rotated = parts[pid].rotate(rot_axis, angle)
                folded_parts[pid] = rotated
                folded_boxes[pid] = rotated.bounding_box()
        for a, b in combinations(folded_parts, 2):
            if a not in wing_piece_ids and b not in wing_piece_ids:
                continue
            left, right = folded_boxes[a], folded_boxes[b]
            if all(
                min(i, j) - max(u, v) > 1e-5
                for i, j, u, v in zip(left.max, right.max, left.min, right.min)
            ):
                require(
                    volume(folded_parts[a].intersect(folded_parts[b])) < 1e-4,
                    f"Folded wood solids interfere at {a} and {b}",
                )
        casters = job.casters
        floor_z = -casters["mounted_height_mm"] if casters else 0.0
        keepouts = []
        if casters:
            margin = max(casters["plate_mm"]) * 0.5
            h_c = casters["mounted_height_mm"]
            caster_blocks = [p for p in job.pieces if p.role == "caster-block"]
            if caster_blocks:
                for p in caster_blocks:
                    kx0 = p.origin[0] - margin
                    ky0 = p.origin[1] - margin
                    ksx = p.size[0] + 2 * margin
                    ksy = p.size[1] + 2 * margin
                    keepouts.append(
                        Pos(kx0, ky0, -h_c) * Solid.make_box(ksx, ksy, h_c)
                    )
            else:
                px, py = casters["plate_mm"]
                for h in job.hardware:
                    if h.kind == "caster":
                        hx, hy, hz = h.at
                        keepouts.append(
                            Pos(hx - px / 2 - margin, hy - py / 2 - margin, hz - h_c)
                            * Solid.make_box(px + 2 * margin, py + 2 * margin, h_c)
                        )
        fronts = [
            p for p in job.pieces if p.role in ("drawer-front", "door")
        ]
        for w in job.wings:
            for pid in (w.piece, *((w.cleat,) if w.cleat else ())):
                fb = folded_boxes[pid]
                require(
                    fb.min.Z >= floor_z - 1e-3,
                    f"Folded wing {w.id} ({pid}) hits the floor",
                )
                for keepout in keepouts:
                    kb = keepout.bounding_box()
                    if all(
                        min(i, j) - max(u, v) > 1e-5
                        for i, j, u, v in zip(fb.max, kb.max, fb.min, kb.min)
                    ):
                        require(
                            volume(folded_parts[pid].intersect(keepout)) < 1e-4,
                            f"Folded wing {w.id} ({pid}) interferes with caster clearance",
                        )
                for front in fronts:
                    fx0, fy0, fz0 = front.origin
                    fx1 = fx0 + front.size[0]
                    fz1 = fz0 + front.size[2]
                    if (
                        min(fb.max.X, fx1) - max(fb.min.X, fx0) > 1e-3
                        and min(fb.max.Z, fz1) - max(fb.min.Z, fz0) > 1e-3
                        and fb.min.Y < fy0 - 1e-3
                        and fb.max.Y <= fy0 + max(w.bracket_clearance_mm, 0.0) + 50.0
                    ):
                        raise ValueError(
                            f"Folded wing {w.id} ({pid}) blocks {front.id}"
                        )
        for k, k_solid in keepout_solids:
            if k.mode not in ("both", "folded"):
                continue
            kb = k_solid.bounding_box()
            for w in job.wings:
                for pid in (w.piece, *((w.cleat,) if w.cleat else ())):
                    fb = folded_boxes[pid]
                    if all(
                        min(i, j) - max(u, v) > 1e-5
                        for i, j, u, v in zip(fb.max, kb.max, fb.min, kb.min)
                    ):
                        require(
                            volume(folded_parts[pid].intersect(k_solid)) < 1e-4,
                            f"Folded wing {w.id} ({pid}) interferes with keep-out {k.id}",
                        )
        inward_map = {
            "x-": (-1.0, 0.0, 0.0),
            "x+": (1.0, 0.0, 0.0),
            "y-": (0.0, -1.0, 0.0),
            "y+": (0.0, 1.0, 0.0),
        }
        classifiers = {}
        for w in job.wings:
            if w.bracket_arm_height_mm is None:
                continue
            brackets = [
                h
                for h in job.hardware
                if h.piece == w.piece and h.id.startswith(f"{w.id}-bracket-")
            ]
            nx, ny, _ = inward_map[w.hinge_edge]
            exclude = {w.piece, w.cleat} - {None}
            candidates = [
                (pid, parts[pid], boxes[pid]) for pid in parts if pid not in exclude
            ]
            margin = min(1.0, w.bracket_arm_height_mm * 0.1)
            for idx, h in enumerate(brackets, 1):
                bx, by, bz = h.at
                px = bx + nx * 1.0
                py = by + ny * 1.0
                z_lo = bz - w.bracket_arm_height_mm + margin
                z_hi = bz - margin
                z_samples = [z_lo + (z_hi - z_lo) * i / 8 for i in range(9)]
                for z in z_samples:
                    backed = False
                    for pid, cpart, cb in candidates:
                        if (
                            cb.min.X - 1e-3 <= px <= cb.max.X + 1e-3
                            and cb.min.Y - 1e-3 <= py <= cb.max.Y + 1e-3
                            and cb.min.Z - 1e-3 <= z <= cb.max.Z + 1e-3
                        ):
                            clf = classifiers.get(pid)
                            if clf is None:
                                clf = BRepClass3d_SolidClassifier(cpart.solids()[0].wrapped)
                                classifiers[pid] = clf
                            clf.Perform(gp_Pnt(px, py, z), 1e-6)
                            if clf.State() == TopAbs_IN or clf.IsOnAFace():
                                backed = True
                                break
                    if not backed:
                        raise ValueError(
                            f"Wing {w.id} bracket {idx} lacks solid wood backing across its "
                            f"{w.bracket_arm_height_mm:g} mm vertical arm (unsupported at Z={z:.1f} mm)"
                        )
                verified_wing_brackets += 1
        result.update(deployed_clashes=0, folded_clashes=0, wings=len(job.wings))
    flip_tops = getattr(job, "flip_tops", ())
    if flip_tops:
        floor_z = -job.casters["mounted_height_mm"] if job.casters else 0.0
        for ft in flip_tops:
            axis_dir = (1.0, 0.0, 0.0) if ft.axis == "x" else (0.0, 1.0, 0.0)
            rot_axis = Axis(ft.pivot, axis_dir)
            moving_ids = set(ft.pieces)
            static_items = [
                (pid, part, boxes[pid])
                for pid, part in parts.items()
                if pid not in moving_ids
            ]
            moving_solids = [(pid, parts[pid]) for pid in ft.pieces]
            for k, k_solid in keepout_solids:
                if k.id in ft.keepouts:
                    moving_solids.append((f"keepout:{k.id}", k_solid))
            sign = 1.0 if ft.sweep_deg >= 0 else -1.0
            abs_sweep = abs(ft.sweep_deg)
            angles = []
            step = 15.0
            while step < abs_sweep - 1e-6:
                angles.append(sign * step)
                step += 15.0
            angles.append(ft.sweep_deg)
            for ang in angles:
                for mid, msolid in moving_solids:
                    rot = msolid.rotate(rot_axis, ang)
                    rb = rot.bounding_box()
                    require(
                        rb.min.Z >= floor_z - 1e-3,
                        f"Flip-top {ft.id} ({mid}) hits floor at {ang:g}°",
                    )
                    for spid, spart, sb in static_items:
                        if all(
                            min(i, j) - max(u, v) > 1e-5
                            for i, j, u, v in zip(rb.max, sb.max, rb.min, sb.min)
                        ):
                            require(
                                volume(rot.intersect(spart)) < 1e-4,
                                f"Flip-top {ft.id} ({mid}) interferes with {spid} at {ang:g}°",
                            )
        result.update(flip_tops=len(flip_tops), flip_top_clashes=0)
    if getattr(job, "edge_profiles", ()):
        result["verified_edge_profiles"] = len(job.edge_profiles)
    if job.keepouts:
        result.update(keepouts=len(job.keepouts), keepout_clashes=0)
    if verified_wing_brackets:
        result["verified_wing_brackets"] = verified_wing_brackets
    if data.get("requirements"):
        from . import requirements

        result["requirements"] = requirements.verify(job, data, boxes=boxes)
    if verified_colors:
        result["verified_colors"] = verified_colors
    return result
