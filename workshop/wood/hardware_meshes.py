"""Pure-Python 3D hardware primitives and tool silhouette meshes for model.html."""

from math import cos, hypot, isfinite, pi, sin
import re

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

_STEEL_COLOR = [0.42, 0.48, 0.54]
_PAD_ORANGE = [0.90, 0.44, 0.14]
_STAINLESS_COLOR = [0.72, 0.76, 0.80]
_HANDLE_COLOR = [0.35, 0.40, 0.45]
_SLIDE_COLOR = [0.55, 0.60, 0.65]
_SWITCH_BODY_COLOR = [0.16, 0.18, 0.21]
_SWITCH_PADDLE_COLOR = [0.85, 0.16, 0.14]
_BOLT_COLOR = [0.50, 0.54, 0.58]

_SILHOUETTE_TABLE_COLOR = [0.72, 0.76, 0.79]
_SILHOUETTE_THROAT_COLOR = [0.82, 0.25, 0.15]
_SILHOUETTE_BLADE_COLOR = [0.65, 0.68, 0.72]
_SILHOUETTE_FENCE_COLOR = [0.20, 0.24, 0.28]
_SILHOUETTE_CAGE_COLOR = [0.18, 0.42, 0.62]

_TOTE_BODY_COLOR = [0.11, 0.12, 0.14]
_TOTE_GRIP_COLOR = [0.18, 0.19, 0.22]
_TOTE_LID_COLOR = [0.95, 0.78, 0.10]
_TOTE_RIB_COLOR = [0.88, 0.70, 0.06]

_INWARD_NORMALS = {
    "x-": (-1.0, 0.0),
    "x+": (1.0, 0.0),
    "y-": (0.0, -1.0),
    "y+": (0.0, 1.0),
}


def _r(value: float) -> float:
    out = round(float(value), 4)
    if not isfinite(out):
        raise ValueError(f"Non-finite coordinate: {value!r}")
    return 0.0 if out == 0.0 else out


def _pt(x: float, y: float, z: float) -> list[float]:
    return [_r(x), _r(y), _r(z)]


def _fmt_detail(item_id: str, category: str, sx: float, sy: float, sz: float) -> str:
    return f"{item_id}  /  {category}  ·  {sx:.1f} × {sy:.1f} × {sz:.1f} mm"


def _bounds_size(points: list[list[float]]) -> tuple[float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    return (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))


def box_mesh(
    mesh_id: str,
    detail: str,
    origin: tuple[float, float, float] | list[float],
    size: tuple[float, float, float] | list[float],
    *,
    role: str = "hardware",
    color: list[float] | tuple[float, float, float] = _STEEL_COLOR,
    offset: list[float] | tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict:
    """Build an axis-aligned box mesh dict compatible with viewer.html."""
    x0, y0, z0 = origin
    sx, sy, sz = size
    x1, y1, z1 = x0 + sx, y0 + sy, z0 + sz
    points = [
        _pt(x0, y0, z0),
        _pt(x1, y0, z0),
        _pt(x1, y1, z0),
        _pt(x0, y1, z0),
        _pt(x0, y0, z1),
        _pt(x1, y0, z1),
        _pt(x1, y1, z1),
        _pt(x0, y1, z1),
    ]
    return {
        "id": mesh_id,
        "detail": detail,
        "points": points,
        "faces": [list(tri) for tri in _BOX_FACES],
        "edges": [list(edge) for edge in _BOX_EDGES],
        "role": role,
        "color": [float(c) for c in color],
        "offset": [float(v) for v in offset],
    }


def cylinder_mesh(
    mesh_id: str,
    detail: str,
    center: tuple[float, float, float] | list[float],
    radius: float,
    height: float,
    *,
    axis: int = 2,
    sides: int = 8,
    role: str = "hardware",
    color: list[float] | tuple[float, float, float] = _STEEL_COLOR,
    offset: list[float] | tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict:
    """Build an extruded polygonal cylinder mesh dict compatible with viewer.html."""
    n = max(3, int(sides))
    u_ax, v_ax = (i for i in range(3) if i != axis)
    half_h = float(height) / 2.0
    points: list[list[float]] = []
    for sign in (-1.0, 1.0):
        for i in range(n):
            theta = 2.0 * pi * i / n
            coord = [0.0, 0.0, 0.0]
            coord[axis] = center[axis] + sign * half_h
            coord[u_ax] = center[u_ax] + radius * cos(theta)
            coord[v_ax] = center[v_ax] + radius * sin(theta)
            points.append(_pt(coord[0], coord[1], coord[2]))

    faces: list[list[int]] = []
    edges: list[list[int]] = []
    for i in range(n):
        j = (i + 1) % n
        faces.append([i, j, n + j])
        faces.append([i, n + j, n + i])
        edges.append([i, j])
        edges.append([n + i, n + j])
        edges.append([i, n + i])
    for i in range(1, n - 1):
        faces.append([0, i + 1, i])
        faces.append([n, n + i, n + i + 1])

    return {
        "id": mesh_id,
        "detail": detail,
        "points": points,
        "faces": faces,
        "edges": edges,
        "role": role,
        "color": [float(c) for c in color],
        "offset": [float(v) for v in offset],
    }


def combine_meshes(
    mesh_id: str,
    detail: str,
    parts: list[dict],
    *,
    role: str = "hardware",
    color: list[float] | tuple[float, float, float] = _STEEL_COLOR,
    offset: list[float] | tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict:
    """Merge multiple mesh dicts into a single mesh entry with shifted indices."""
    points: list[list[float]] = []
    faces: list[list[int]] = []
    edges: list[list[int]] = []
    for part in parts:
        base = len(points)
        points.extend(part["points"])
        faces.extend([base + i for i in tri] for tri in part["faces"])
        edges.extend([base + i for i in edge] for edge in part["edges"])
    return {
        "id": mesh_id,
        "detail": detail,
        "points": points,
        "faces": faces,
        "edges": edges,
        "role": role,
        "color": [float(c) for c in color],
        "offset": [float(v) for v in offset],
    }


def _hexahedron_mesh(
    mesh_id: str,
    detail: str,
    corners: list[list[float]],
    *,
    role: str = "hardware",
    color: list[float] | tuple[float, float, float] = _STEEL_COLOR,
) -> dict:
    return {
        "id": mesh_id,
        "detail": detail,
        "points": corners,
        "faces": [list(tri) for tri in _BOX_FACES],
        "edges": [list(edge) for edge in _BOX_EDGES],
        "role": role,
        "color": [float(c) for c in color],
        "offset": [0.0, 0.0, 0.0],
    }


def caster_collar_width(plate_mm):
    """Width in mm of the illustrative square swivel housing."""
    return min(plate_mm) * 0.56


def _caster_meshes(h, casters: dict) -> list[dict]:
    cx, cy, cz = h.at
    h_c = float(casters["mounted_height_mm"])
    px, py = (float(v) for v in casters["plate_mm"])
    plate_t = min(5.0, max(2.0, h_c * 0.15))
    rolling = "wheel_diameter_mm" in casters
    r = casters["wheel_diameter_mm"] / 2 if rolling else min(28.0, h_c * 0.34)
    wheel_w = min(24.0, max(10.0, min(px, py) * 0.36))
    wheel_cz = cz - h_c + r

    # Steel mounting plate + swivel housing + octagonal caster wheel.
    plate = box_mesh(
        "plate",
        "",
        (cx - px / 2.0, cy - py / 2.0, cz - plate_t),
        (px, py, plate_t),
    )
    dx, dy = casters.get("swivel_offsets", {}).get(h.id, (0, 0))
    cx += dx
    cy += dy
    collar_w = caster_collar_width((px, py))
    collar_z0 = max(wheel_cz + r * 0.35, cz - plate_t - max(8.0, (h_c - plate_t - r) * 0.45))
    collar_h = max(4.0, (cz - plate_t) - collar_z0)
    collar = box_mesh(
        "collar",
        "",
        (cx - collar_w / 2.0, cy - collar_w / 2.0, collar_z0),
        (collar_w, collar_w, collar_h),
    )
    fork_t = max(3.5, min(6.0, px * 0.07))
    fork_d = max(14.0, r * 0.9)
    fork_z0 = max(cz - h_c + 4.0, wheel_cz - fork_t)
    fork_h = max(6.0, collar_z0 - fork_z0)
    fork_l = box_mesh(
        "fork-l",
        "",
        (cx - wheel_w / 2.0 - fork_t, cy - fork_d / 2.0, fork_z0),
        (fork_t, fork_d, fork_h),
    )
    fork_r = box_mesh(
        "fork-r",
        "",
        (cx + wheel_w / 2.0, cy - fork_d / 2.0, fork_z0),
        (fork_t, fork_d, fork_h),
    )
    wheel = cylinder_mesh(
        "wheel",
        "",
        (cx, cy, wheel_cz),
        r,
        wheel_w,
        axis=0,
        sides=16 if rolling else 8,
    )
    steel_parts = [plate, collar, fork_l, fork_r, wheel]
    if rolling:
        mount = combine_meshes(
            h.id, f"{h.id} / Swivel caster mount (illustrative)", steel_parts[:-1],
        )
        wheel.update(
            id=h.id + "-wheel", color=[0.14, 0.16, 0.18],
            detail=f"{h.id} / Swivel wheel · {2 * r:g} mm (illustrative)",
            cartWheel=True,
        )
        if casters.get("swivel_radius_mm") is not None:
            wheel["cartSwivelRadius"] = casters["swivel_radius_mm"]
        wheel["cartSwivelTop"] = _r(cz - plate_t)
        if dx or dy:
            wheel["cartSwivelOffset"] = [dx, dy]
            mount["detail"] += f" · Axis from plate center X {dx:+g}, Y {dy:+g} mm"
        return [mount, wheel]
    steel_detail = _fmt_detail(h.id, f"hardware ({h.kind})", px, py, h_c)
    steel_entry = combine_meshes(
        h.id,
        steel_detail,
        steel_parts,
        role="hardware",
        color=_STEEL_COLOR,
        offset=(0.0, 0.0, 0.0),
    )

    # Orange leveling foot pad clearly visible beside the wheel.
    pad_r = min(13.0, max(6.0, min(px, py) * 0.2))
    pad_h = min(10.0, max(4.0, h_c * 0.12))
    pad_x = cx + min(px * 0.30, wheel_w / 2.0 + fork_t + pad_r + 2.0)
    pad_cz = cz - h_c + pad_h / 2.0 + 2.0
    pad_detail = _fmt_detail(
        f"{h.id}-pad",
        f"hardware ({h.kind} leveling pad)",
        2.0 * pad_r,
        2.0 * pad_r,
        pad_h,
    )
    pad_entry = cylinder_mesh(
        f"{h.id}-pad",
        pad_detail,
        (pad_x, cy, pad_cz),
        pad_r,
        pad_h,
        axis=2,
        sides=8,
        role="hardware",
        color=_PAD_ORANGE,
        offset=(0.0, 0.0, 0.0),
    )
    return [steel_entry, pad_entry]


def _bracket_mesh(h, job, by_id: dict, *, folded: bool = False) -> dict:
    wing = next(
        (
            w
            for w in job.wings
            if w.piece == h.piece or h.id.startswith(f"{w.id}-") or h.id == w.id
        ),
        None,
    )
    hx, hy, hz = h.at
    if wing is None:
        nx, ny = 1.0, 0.0
        arm_h = 150.0
        h_arm = 150.0
        tx, ty = 0.0, 1.0
    else:
        nx, ny = _INWARD_NORMALS[wing.hinge_edge]
        wp = by_id.get(wing.piece)
        if wp is not None:
            wing_span = wp.size[0] if wing.hinge_edge.startswith("x") else wp.size[1]
        else:
            wing_span = 300.0
        arm_h = float(wing.bracket_arm_height_mm or 150.0)
        h_arm = min(float(wing_span) * 0.85, 360.0)
        tx, ty = abs(ny), abs(nx)

    ox, oy = -nx, -ny
    bt = 14.0
    bw = 24.0

    def _span_box(o0: float, o1: float, t0: float, t1: float, z0: float, z1: float) -> dict:
        if tx == 0.0:
            bx0, bx1 = min(hx + ox * o0, hx + ox * o1), max(hx + ox * o0, hx + ox * o1)
            by0, by1 = hy + t0, hy + t1
        else:
            bx0, bx1 = hx + t0, hx + t1
            by0, by1 = min(hy + oy * o0, hy + oy * o1), max(hy + oy * o0, hy + oy * o1)
        return box_mesh(
            "part",
            "",
            (bx0, by0, z0),
            (bx1 - bx0, by1 - by0, z1 - z0),
        )

    if folded:
        # When folded, the bracket arm collapses vertically flat against the mounting wall.
        collapsed_h = max(arm_h, h_arm)
        parts = [
            _span_box(0.0, bt, -bw / 2.0, bw / 2.0, hz - arm_h, hz),
            _span_box(bt, bt * 1.85, -bw * 0.42, bw * 0.42, hz - collapsed_h, hz),
        ]
    else:
        parts = [
            _span_box(0.0, bt, -bw / 2.0, bw / 2.0, hz - arm_h, hz),
            _span_box(0.0, h_arm, -bw / 2.0, bw / 2.0, hz - bt, hz),
        ]

        du_o = h_arm * 0.72 - bt * 0.5
        du_z = arm_h * 0.82 - bt * 0.5
        strut_len = hypot(du_o, du_z)
        if strut_len > 1e-3:
            uo, uz = du_o / strut_len, du_z / strut_len
            no, nz = -uz, uo
            ht = 5.5
            hw = bw * 0.35
            low = (hx + ox * bt * 0.5, hy + oy * bt * 0.5, hz - arm_h * 0.82)
            high = (hx + ox * h_arm * 0.72, hy + oy * h_arm * 0.72, hz - bt * 0.5)
            corners = []
            for bx, by, bz in (low, high):
                for s_n, s_t in ((-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)):
                    corners.append(
                        _pt(
                            bx + ox * no * ht * s_n + tx * hw * s_t,
                            by + oy * no * ht * s_n + ty * hw * s_t,
                            bz + nz * ht * s_n,
                        )
                    )
            parts.append(_hexahedron_mesh("strut", "", corners))

    combined = combine_meshes(
        h.id,
        "",
        parts,
        role="hardware",
        color=_STEEL_COLOR,
        offset=(0.0, 0.0, 0.0),
    )
    sx, sy, sz = _bounds_size(combined["points"])
    detail = _fmt_detail(h.id, f"hardware ({h.kind})", sx, sy, sz)
    combined["detail"] = detail + (" [folded]" if folded else "")
    return combined


def build_folded_bracket_meshes(job) -> dict[str, dict]:
    """Return collapsed vertical bracket meshes keyed by hardware ID for Folded 3D views."""
    by_id = {p.id: p for p in job.pieces}
    folded_map: dict[str, dict] = {}
    if not getattr(job, "wings", ()):
        return folded_map
    for h in job.hardware:
        kind = h.kind.lower()
        if "bracket" in kind or "folding" in kind:
            folded_map[h.id] = _bracket_mesh(h, job, by_id, folded=True)
    return folded_map


def _released_latch_mesh(h) -> dict:
    """Separate +X face stations allow the released latch and keeper to move apart."""
    x, y, z = h.at
    if h.kind.lower() == "toggle-latch-keeper":
        return box_mesh(
            h.id, _fmt_detail(h.id, "Latch keeper (+X face, illustrative)", 14, 24, 18),
            (x, y - 12, z - 9), (14, 24, 18), color=_STAINLESS_COLOR,
        )
    # Both base and parked bail stay on the operating cart. The station
    # is the centre of the mounting face, not the centre of a closed latch.
    plate = box_mesh("plate", "", (x, y - 16, z - 21), (4, 32, 42))
    lever = box_mesh("lever", "", (x + 4, y - 12, z - 14), (12, 24, 28))
    bail = box_mesh("bail", "", (x + 16, y - 8, z - 10), (4, 16, 20))
    return combine_meshes(
        h.id, _fmt_detail(h.id, "Released latch (+X face, illustrative)", 20, 32, 42),
        [plate, lever, bail], color=_STAINLESS_COLOR,
    )


def _latch_mesh(h) -> dict:
    cx, cy, cz = h.at
    body = box_mesh("body", "", (cx - 32.0, cy - 16.0, cz - 8.0), (42.0, 32.0, 16.0))
    catch = box_mesh("catch", "", (cx + 14.0, cy - 12.0, cz - 7.0), (18.0, 24.0, 14.0))
    bail = box_mesh("bail", "", (cx + 6.0, cy - 10.0, cz + 4.0), (16.0, 20.0, 4.0))
    return combine_meshes(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 64.0, 32.0, 16.0),
        [body, catch, bail],
        role="hardware",
        color=_STAINLESS_COLOR,
        offset=(0.0, 0.0, 0.0),
    )


def _handle_mesh(h, by_id: dict | None = None, mount=None) -> dict:
    cx, cy, cz = h.at
    piece = by_id.get(h.piece) if by_id else None
    vertical = "vertical" in h.kind.lower() or (
        piece is not None
        and piece.role == "door"
        and piece.size[2] > piece.size[0]
    )
    if mount:
        # The post centres are measured. The rest of the bar remains illustrative.
        axis, spacing = mount
        vertical = axis == "z"
        k = 2 if vertical else 0
        posts = []
        for sign in (-1, 1):
            point = [cx - 6, cy - 20, cz - 6]
            point[k] = h.at[k] + sign * spacing / 2 - 5
            sizes = [12, 20, 12]
            sizes[k] = 10
            posts.append(box_mesh(f"post-{sign}", "", tuple(point), tuple(sizes)))
        start = [cx - 6, cy - 28, cz - 6]
        start[k] = h.at[k] - spacing / 2 - 5
        size = [12, 8, 12]
        size[k] = spacing + 10
        bar = box_mesh("bar", "", tuple(start), tuple(size))
        return combine_meshes(h.id, f"{h.id} / illustrative pull, {spacing:g} mm centers",
                              [*posts, bar], role="hardware", color=_HANDLE_COLOR, offset=(0, 0, 0))
    if vertical:
        post_b = box_mesh("post-b", "", (cx - 6.0, cy - 20.0, cz - 50.0), (12.0, 20.0, 10.0))
        post_t = box_mesh("post-t", "", (cx - 6.0, cy - 20.0, cz + 40.0), (12.0, 20.0, 10.0))
        bar = box_mesh("bar", "", (cx - 6.0, cy - 28.0, cz - 50.0), (12.0, 8.0, 100.0))
        return combine_meshes(
            h.id,
            _fmt_detail(h.id, f"hardware ({h.kind})", 12.0, 28.0, 100.0),
            [post_b, post_t, bar],
            role="hardware",
            color=_HANDLE_COLOR,
            offset=(0.0, 0.0, 0.0),
        )
    post_l = box_mesh("post-l", "", (cx - 50.0, cy - 20.0, cz - 6.0), (10.0, 20.0, 12.0))
    post_r = box_mesh("post-r", "", (cx + 40.0, cy - 20.0, cz - 6.0), (10.0, 20.0, 12.0))
    bar = box_mesh("bar", "", (cx - 50.0, cy - 28.0, cz - 6.0), (100.0, 8.0, 12.0))
    return combine_meshes(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 100.0, 28.0, 12.0),
        [post_l, post_r, bar],
        role="hardware",
        color=_HANDLE_COLOR,
        offset=(0.0, 0.0, 0.0),
    )


def _knob_mesh(h) -> dict:
    cx, cy, cz = h.at
    stem = cylinder_mesh("stem", "", (cx, cy - 9.0, cz), 6.0, 18.0, axis=1, sides=10)
    cap = cylinder_mesh("cap", "", (cx, cy - 22.0, cz), 15.0, 8.0, axis=1, sides=12)
    return combine_meshes(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 30.0, 26.0, 30.0),
        [stem, cap],
        role="hardware",
        color=_HANDLE_COLOR,
        offset=(0.0, 0.0, 0.0),
    )


_SLIDE_LEN_IN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*in\b", re.IGNORECASE)
_BRASS_COLOR = [0.76, 0.62, 0.24]
_TTRACK_BLUE = [0.16, 0.42, 0.72]
_BEARING_CAST = [0.22, 0.30, 0.34]
_ROUTER_PLATE_COLOR = [0.64, 0.68, 0.72]


def _slide_mesh(h, by_id: dict) -> dict:
    hx, hy, hz = h.at
    piece = by_id.get(h.piece)
    slide_len = h.length_mm
    if slide_len is None:
        m = _SLIDE_LEN_IN_RE.search(h.kind)
        if m:
            slide_len = float(m.group(1)) * 25.4
    if slide_len is None:
        # Unspecified extra hardware has only a mounting point.
        piece_d = float(piece.size[1]) if piece is not None else 450.0
        slide_len = min(380.0, piece_d * 0.8)
    if piece is not None and abs(hx - (piece.origin[0] + piece.size[0])) < 1e-3:
        x0 = hx
    elif piece is not None and abs(hx - piece.origin[0]) < 1e-3:
        x0 = hx - 10.0
    else:
        x0 = hx - 5.0
    return box_mesh(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 10.0, slide_len, 36.0),
        (x0, hy - slide_len / 2.0, hz - 18.0),
        (10.0, slide_len, 36.0),
        role="hardware",
        color=_SLIDE_COLOR,
        offset=(0.0, 0.0, 0.0),
    )


def _bearing_mesh(h) -> dict:
    hx, hy, hz = h.at
    flange = box_mesh("flange", "", (hx - 12.0, hy - 43.0, hz - 43.0), (24.0, 86.0, 86.0))
    collar = cylinder_mesh("collar", "", (hx - 18.0, hy, hz), 16.0, 36.0, axis=0, sides=12)
    return combine_meshes(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 36.0, 86.0, 86.0),
        [flange, collar],
        role="hardware",
        color=_BEARING_CAST,
        offset=(0.0, 0.0, 0.0),
    )


def _ttrack_mesh(h) -> dict:
    hx, hy, hz = h.at
    if "intersection" in h.kind.lower():
        arm_x = box_mesh("ax", "", (hx - 38.0, hy - 9.5, hz - 9.5), (76.0, 19.0, 9.5))
        arm_y = box_mesh("ay", "", (hx - 9.5, hy - 38.0, hz - 9.5), (19.0, 76.0, 9.5))
        return combine_meshes(
            h.id,
            _fmt_detail(h.id, f"hardware ({h.kind})", 76.0, 76.0, 9.5),
            [arm_x, arm_y],
            role="hardware",
            color=_TTRACK_BLUE,
            offset=(0.0, 0.0, 0.0),
        )
    return box_mesh(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 304.8, 19.05, 9.5),
        (hx - 152.4, hy - 9.525, hz - 9.5),
        (304.8, 19.05, 9.5),
        role="hardware",
        color=_TTRACK_BLUE,
        offset=(0.0, 0.0, 0.0),
    )


def _router_plate_mesh(h) -> dict:
    hx, hy, hz = h.at
    slab = box_mesh("plate", "", (hx - 117.5, hy - 149.2, hz - 9.5), (235.0, 298.4, 9.5))
    ring = cylinder_mesh("ring", "", (hx, hy, hz - 1.5), 42.0, 2.0, axis=2, sides=16)
    return combine_meshes(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 235.0, 298.4, 9.5),
        [slab, ring],
        role="hardware",
        color=_ROUTER_PLATE_COLOR,
        offset=(0.0, 0.0, 0.0),
    )


def _door_hinge_mesh(h, cup=None) -> dict:
    hx, hy, hz = h.at
    if cup is not None:
        # The concealed fitting's linkage isn't specified. Only illustrate the
        # scheduled cup inside the door, measured inwards from the back face.
        diameter, depth = cup.size[0], cup.depth
        mesh = cylinder_mesh(
            h.id, _fmt_detail(h.id, "hinge cup only", diameter, depth, diameter),
            (hx, hy - depth / 2, hz), diameter / 2, depth, axis=1, sides=32,
            color=_BRASS_COLOR,
        )
        mesh["hingeCup"] = True
        return mesh
    barrel = cylinder_mesh("barrel", "", (hx, hy - 50.8, hz), 6.0, 101.6, axis=1, sides=10)
    leaf = box_mesh("leaf", "", (hx - 3.0, hy - 50.8, hz - 25.0), (6.0, 101.6, 50.0))
    return combine_meshes(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 12.0, 101.6, 50.0),
        [barrel, leaf],
        role="hardware",
        color=_BRASS_COLOR,
        offset=(0.0, 0.0, 0.0),
    )


def _switch_meshes(h) -> list[dict]:
    hx, hy, hz = h.at
    housing = box_mesh(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 60.0, 55.0, 90.0),
        (hx - 60.0, hy - 27.5, hz - 45.0),
        (60.0, 55.0, 90.0),
        role="hardware",
        color=_SWITCH_BODY_COLOR,
        offset=(0.0, 0.0, 0.0),
    )
    paddle = box_mesh(
        f"{h.id}-paddle",
        _fmt_detail(f"{h.id}-paddle", f"hardware ({h.kind} safety paddle)", 55.0, 14.0, 110.0),
        (hx - 57.5, hy - 41.5, hz - 70.0),
        (55.0, 14.0, 110.0),
        role="hardware",
        color=_SWITCH_PADDLE_COLOR,
        offset=(0.0, 0.0, 0.0),
    )
    return [housing, paddle]


def _bolt_mesh(h) -> dict:
    hx, hy, hz = h.at
    washer = cylinder_mesh("washer", "", (hx, hy, hz - 3.5), 9.0, 3.0, axis=2, sides=8)
    head = cylinder_mesh("head", "", (hx, hy, hz + 1.5), 6.5, 7.0, axis=2, sides=6)
    return combine_meshes(
        h.id,
        _fmt_detail(h.id, f"hardware ({h.kind})", 18.0, 18.0, 10.0),
        [washer, head],
        role="hardware",
        color=_BOLT_COLOR,
        offset=(0.0, 0.0, 0.0),
    )


def _connection_mesh(h):
    """Illustrative head and a length-true shank. Unsized fasteners have no invented shaft."""
    axis = "xyz".index(h.face[0])
    sign = 1 if h.face[1] == "-" else -1
    radius = (h.diameter_mm or 4.0) / 2
    detail = f"{h.id} / {h.kind} · {h.piece} to {h.mate}"
    detail += f" · {h.length_mm:g} mm" if h.length_mm else " · length unknown"
    detail += " · proposed" if h.basis == "proposed" else ""
    if h.kind == "dowel":
        return cylinder_mesh(h.id, detail, h.at, radius, h.length_mm, axis=axis, sides=12,
                             color=[.70, .49, .28])
    def center(distance):
        return [x + (sign * distance if i == axis else 0) for i, x in enumerate(h.at)]

    # Keep the illustrated head flush with the entry surface, apart from
    # a small drawing offset so its top does not flicker against the stock.
    head = min(1.2, radius * .5, (h.length_mm or 5) / 2)
    parts = [cylinder_mesh("head", "", center(head / 2 - .05), radius * 1.9, head, axis=axis, sides=12)]
    if h.length_mm:
        parts.append(cylinder_mesh("shaft", "", center(h.length_mm / 2), radius,
                                   h.length_mm, axis=axis, sides=10))
    return combine_meshes(h.id, detail + " · illustrative", parts, color=_BOLT_COLOR)


def build_hardware_meshes(job) -> list[dict]:
    """Build pure-Python hardware meshes for viewer_meshes (never touches STEP/verify)."""
    by_id = {p.id: p for p in job.pieces}
    cups = {(o.piece, o.id): o for o in job.operations
            if o.kind == "hinge-cup" and o.face == "y+"}
    meshes: list[dict] = []
    for h in job.hardware:
        if h.is_mounting_fastener:
            continue
        kind = h.kind.lower()
        start = len(meshes)
        if h.mate and h.face:
            meshes.append(_connection_mesh(h))
        elif kind == "caster" and job.casters:
            meshes.extend(_caster_meshes(h, job.casters))
        elif kind == "caster" and job.cart_motion:
            meshes.extend(_caster_meshes(h, job.cart_motion))
        elif kind == "lift-off-hinge" and job.cart_motion:
            meshes.append(cylinder_mesh(
                h.id, f"{h.id} / Vertical hinge pin (illustrative)", h.at,
                5, 80, axis=2, sides=12, color=_STAINLESS_COLOR,
            ))
        elif job.cart_motion and h.id in job.cart_motion["spacers"]:
            meshes.append(box_mesh(
                h.id, f"{h.id} / Field-fit spacer (illustrative)",
                *job.cart_motion["spacers"][h.id], color=_PAD_ORANGE,
            ))
        elif "bracket" in kind:
            meshes.append(_bracket_mesh(h, job, by_id))
        elif kind in ("released-toggle-latch", "toggle-latch-keeper"):
            meshes.append(_released_latch_mesh(h))
        elif "latch" in kind:
            meshes.append(_latch_mesh(h))
        elif "handle" in kind or "pull" in kind:
            meshes.append(_handle_mesh(h, by_id, job.pull_mounts.get(h.id)))
        elif "knob" in kind:
            meshes.append(_knob_mesh(h))
        elif "slide" in kind:
            meshes.append(_slide_mesh(h, by_id))
        elif "bearing" in kind:
            meshes.append(_bearing_mesh(h))
        elif "t-track" in kind or "ttrack" in kind:
            meshes.append(_ttrack_mesh(h))
        elif "router" in kind and "plate" in kind:
            meshes.append(_router_plate_mesh(h))
        elif kind == "hinge":
            meshes.append(_door_hinge_mesh(h, cups.get((h.piece, h.id + "-cup"))))
        elif "switch" in kind:
            meshes.extend(_switch_meshes(h))
        elif "bolt" in kind:
            meshes.append(_bolt_mesh(h))
        if job.cart_motion:
            for entry in meshes[start:]:
                entry["cartHardware"] = {"id": h.id, "kind": kind}
                if h.piece in job.cart_motion["moving"]:
                    entry["swing"] = job.cart_motion["moving"][h.piece]
    return meshes


def is_tote_keepout(k) -> bool:
    """Return True when a keep-out represents a storage tote, bin, or crate prop."""
    haystack = f"{k.id} {k.label} {k.arsenal_ref or ''}".lower()
    if "saw" in haystack or "roll-cage" in haystack:
        return False
    return any(tok in haystack for tok in ("tote", "bin", "crate"))


def _tote_meshes(k) -> list[dict]:
    x0, y0, z0 = (float(v) for v in k.origin)
    sx, sy, sz = (float(v) for v in k.size)
    if sx <= 0.0 or sy <= 0.0 or sz <= 0.0:
        return []
    x1, y1, z1 = x0 + sx, y0 + sy, z0 + sz

    inset_x = min(8.0, sx * 0.15)
    inset_y = min(8.0, sy * 0.15)
    body_x0, body_y0 = x0 + inset_x, y0 + inset_y
    body_sx, body_sy = sx - 2.0 * inset_x, sy - 2.0 * inset_y
    body_h = sz * 0.84
    lid_z0 = z0 + body_h
    lid_total_h = sz - body_h
    rib_h = min(6.0, lid_total_h * 0.2)
    lid_slab_h = max(0.1, lid_total_h - rib_h)
    rib_z0 = z1 - rib_h

    body = box_mesh(
        f"{k.id}-body",
        _fmt_detail(f"{k.id}-body", "prop tote body", body_sx, body_sy, body_h),
        (body_x0, body_y0, z0),
        (body_sx, body_sy, body_h),
        role="prop",
        color=_TOTE_BODY_COLOR,
        offset=(0.0, 0.0, 0.0),
    )

    grip_t = min(2.0, inset_x * 0.35, inset_y * 0.35)
    grip_h = min(20.0, body_h * 0.12)
    grip_z0 = max(z0, lid_z0 - grip_h - min(18.0, body_h * 0.08))
    grip_lx = min(160.0, body_sx * 0.45)
    grip_ly = min(160.0, body_sy * 0.45)
    grips = combine_meshes(
        f"{k.id}-grips",
        _fmt_detail(f"{k.id}-grips", "prop tote side grips", sx, sy, grip_h),
        [
            box_mesh("g-f", "", (x0 + (sx - grip_lx) / 2.0, body_y0 - grip_t, grip_z0), (grip_lx, grip_t, grip_h)),
            box_mesh("g-b", "", (x0 + (sx - grip_lx) / 2.0, body_y0 + body_sy, grip_z0), (grip_lx, grip_t, grip_h)),
            box_mesh("g-l", "", (body_x0 - grip_t, y0 + (sy - grip_ly) / 2.0, grip_z0), (grip_t, grip_ly, grip_h)),
            box_mesh("g-r", "", (body_x0 + body_sx, y0 + (sy - grip_ly) / 2.0, grip_z0), (grip_t, grip_ly, grip_h)),
        ],
        role="prop",
        color=_TOTE_GRIP_COLOR,
        offset=(0.0, 0.0, 0.0),
    )

    lid = box_mesh(
        f"{k.id}-lid",
        _fmt_detail(f"{k.id}-lid", "prop tote lid", sx, sy, lid_slab_h),
        (x0, y0, lid_z0),
        (sx, sy, lid_slab_h),
        role="prop",
        color=_TOTE_LID_COLOR,
        offset=(0.0, 0.0, 0.0),
    )

    if sy >= sx:
        rib_w = min(38.0, sx * 0.11)
        rib_len = max(4.0, sy - 2.0 * min(36.0, sy * 0.09))
        ry = y0 + (sy - rib_len) / 2.0
        rib_parts = [
            box_mesh("r1", "", (x0 + sx * 0.28 - rib_w / 2.0, ry, rib_z0), (rib_w, rib_len, rib_h)),
            box_mesh("r2", "", (x0 + sx * 0.72 - rib_w / 2.0, ry, rib_z0), (rib_w, rib_len, rib_h)),
        ]
    else:
        rib_w = min(38.0, sy * 0.11)
        rib_len = max(4.0, sx - 2.0 * min(36.0, sx * 0.09))
        rx = x0 + (sx - rib_len) / 2.0
        rib_parts = [
            box_mesh("r1", "", (rx, y0 + sy * 0.28 - rib_w / 2.0, rib_z0), (rib_len, rib_w, rib_h)),
            box_mesh("r2", "", (rx, y0 + sy * 0.72 - rib_w / 2.0, rib_z0), (rib_len, rib_w, rib_h)),
        ]
    ribs = combine_meshes(
        f"{k.id}-lid-ribs",
        "",
        rib_parts,
        role="prop",
        color=_TOTE_RIB_COLOR,
        offset=(0.0, 0.0, 0.0),
    )
    rsx, rsy, rsz = _bounds_size(ribs["points"])
    ribs["detail"] = _fmt_detail(f"{k.id}-lid-ribs", "prop tote lid ribs", rsx, rsy, rsz)

    return [body, grips, lid, ribs]


def build_keepout_silhouette_meshes(job) -> list[dict]:
    """Build recognizable internal tool silhouettes and tote prop meshes for keepouts."""
    meshes: list[dict] = []
    for k in job.keepouts:
        haystack = f"{k.id} {k.label} {k.arsenal_ref or ''}".lower()
        if "saw" not in haystack and "roll-cage" not in haystack:
            if is_tote_keepout(k):
                meshes.extend(_tote_meshes(k))
            continue
        x0, y0, z0 = (float(v) for v in k.origin)
        sx, sy, sz = (float(v) for v in k.size)
        x1, y1, z1 = x0 + sx, y0 + sy, z0 + sz
        cx, cy = x0 + sx / 2.0, y0 + sy / 2.0

        # 1. Aluminum tabletop slab near z1.
        ix = 25.0 if (sx > 500.0 and sy > 500.0) else min(25.0, sx * 0.08)
        iy = 60.0 if (sx > 500.0 and sy > 500.0) else min(60.0, sy * 0.12)
        table_h = min(24.0, sz * 0.4)
        table_sx = max(10.0, sx - 2.0 * ix)
        table_sy = max(10.0, sy - 2.0 * iy)
        meshes.append(
            box_mesh(
                f"{k.id}-table",
                _fmt_detail(f"{k.id}-table", "keep-out tool tabletop", table_sx, table_sy, table_h),
                (x0 + ix, y0 + iy, z1 - table_h),
                (table_sx, table_sy, table_h),
                role="keepout",
                color=_SILHOUETTE_TABLE_COLOR,
                offset=(0.0, 0.0, 0.0),
            )
        )

        # 2. Red throat plate insert flush at z1 - 2 .. z1 + 1.
        tp_sx = min(100.0, sx * 0.3)
        tp_sy = min(340.0, sy * 0.7)
        meshes.append(
            box_mesh(
                f"{k.id}-throat-plate",
                _fmt_detail(f"{k.id}-throat-plate", "keep-out throat plate", tp_sx, tp_sy, 3.0),
                (cx - tp_sx / 2.0, cy - tp_sy / 2.0, z1 - 2.0),
                (tp_sx, tp_sy, 3.0),
                role="keepout",
                color=_SILHOUETTE_THROAT_COLOR,
                offset=(0.0, 0.0, 0.0),
            )
        )

        # 3. Vertical 10" octagonal saw blade protruding 45 mm above z1.
        blade_r = min(127.0, max(20.0, sy * 0.45))
        protrude = min(45.0, blade_r * 0.8)
        meshes.append(
            cylinder_mesh(
                f"{k.id}-blade",
                _fmt_detail(
                    f"{k.id}-blade",
                    "keep-out 10-in saw blade",
                    4.0,
                    2.0 * blade_r,
                    2.0 * blade_r,
                ),
                (cx, cy, z1 + protrude - blade_r),
                blade_r,
                4.0,
                axis=0,
                sides=8,
                role="keepout",
                color=_SILHOUETTE_BLADE_COLOR,
                offset=(0.0, 0.0, 0.0),
            )
        )

        # 4. Rip fence rail + fence bar along X near -Y / center.
        rail_y = y0 + min(30.0, sy * 0.06)
        rail_h = min(26.0, sz * 0.3)
        rail = box_mesh(
            "rail",
            "",
            (x0, rail_y, z1 - rail_h - 2.0),
            (sx, min(22.0, sy * 0.08), rail_h),
        )
        fence_x = min(x1 - 45.0, cx + min(110.0, sx * 0.22))
        fence_len = max(20.0, sy - 2.0 * min(30.0, sy * 0.06))
        fence_bar = box_mesh(
            "fence",
            "",
            (fence_x, rail_y, z1 + 1.0),
            (min(38.0, sx * 0.1), fence_len, 44.0),
        )
        fence_combined = combine_meshes(
            f"{k.id}-fence",
            "",
            [rail, fence_bar],
            role="keepout",
            color=_SILHOUETTE_FENCE_COLOR,
            offset=(0.0, 0.0, 0.0),
        )
        fsx, fsy, fsz = _bounds_size(fence_combined["points"])
        fence_combined["detail"] = _fmt_detail(
            f"{k.id}-fence", "keep-out rip fence", fsx, fsy, fsz
        )
        meshes.append(fence_combined)

        # 5. Roll-cage base perimeter tubes at z0.
        tube = min(25.0, sx * 0.08, sy * 0.08, sz * 0.25)
        side_y_len = max(4.0, sy - 2.0 * tube)
        cage_parts = [
            box_mesh("tube-f", "", (x0, y0, z0), (sx, tube, tube)),
            box_mesh("tube-r", "", (x0, y1 - tube, z0), (sx, tube, tube)),
            box_mesh("tube-l", "", (x0, y0 + tube, z0), (tube, side_y_len, tube)),
            box_mesh("tube-right", "", (x1 - tube, y0 + tube, z0), (tube, side_y_len, tube)),
        ]
        meshes.append(
            combine_meshes(
                f"{k.id}-roll-cage",
                _fmt_detail(f"{k.id}-roll-cage", "keep-out roll-cage base", sx, sy, tube),
                cage_parts,
                role="keepout",
                color=_SILHOUETTE_CAGE_COLOR,
                offset=(0.0, 0.0, 0.0),
            )
        )
    return meshes
