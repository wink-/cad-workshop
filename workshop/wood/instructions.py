"""Vector woodworking assembly sheets with occlusion-tested exploded assemblies."""

from functools import lru_cache
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from pypdf import PdfReader
from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from shapely import Point, Polygon, STRtree, union_all

from ..parts.catalog import require
from ..plans.annotations import PT
from ..plans.inspect import pdf_texts
from . import joints

PAPER = (420, 297)
INK = "#173645"
MID = "#4B6874"
RULE = "#CBDAD8"
TEAL = "#006E63"
AMBER = "#AD4826"
PALE = "#F3F7F6"
WHITE = "#FFFFFF"
# Visible faces are right, front and top, respectively.
WOOD = ("#B98453", "#E2B785", "#F6D7AC")
PAINT = ("#367873", "#70ADA6", "#ACDAD1")
BOARD = ("#8A5D43", "#BF8965", "#DFAD80")
SHADE = ("#C1D0D3", "#DAE4E5", "#E9EEF0")
COS = math.sqrt(3) / 2

_TOKEN_RE = re.compile(
    rb"%[^\r\n]*|<<|>>|<[^>]*>|/[^\x00\t\n\f\r ()<>[\]{}/%]*|\(|(?<![^\x00\t\n\f\r ()<>[\]{}/%])(?:n|l|B\*?)(?=[\x00\t\n\f\r ()<>[\]{}/%]|\Z)"
)
_PAREN_RE = re.compile(rb"[\\()]")


@lru_cache(maxsize=64)
def _color(value):
    return HexColor(value)


def _count_polygons(data):
    polygons = 0
    edges = 0
    pos = 0
    n = len(data)
    while pos < n:
        match = _TOKEN_RE.search(data, pos)
        if match is None:
            break
        tok = match.group(0)
        pos = match.end()
        if tok == b"(":
            depth = 1
            while depth > 0:
                pm = _PAREN_RE.search(data, pos)
                if pm is None:
                    pos = n
                    break
                ch = pm.group(0)
                if ch == b"\\":
                    pos = pm.end() + 1
                elif ch == b"(":
                    depth += 1
                    pos = pm.end()
                else:
                    depth -= 1
                    pos = pm.end()
        elif tok == b"n":
            edges = 0
        elif tok == b"l":
            edges += 1
        elif tok in (b"B", b"B*") and edges >= 3:
            polygons += 1
    return polygons


def _is_imperial(data):
    return bool(data.get("_imperial_clearances") or data.get("units") == "in")


def _fmt_in(mm, *, quote=False):
    inches = mm / 25.4
    if abs(inches) < 1e-6:
        return '0"' if quote else "0"
    neg = "-" if inches < 0 else ""
    abs_in = abs(inches)
    # Match exact 1/16" first, then exact 1/32" (for 23/32, 15/32, 7/32 ply), else ~1/16".
    text = None
    for denom in (16, 32):
        ticks = round(abs_in * denom)
        if abs(abs_in - ticks / denom) <= 1e-4:
            whole, rem = divmod(ticks, denom)
            if rem == 0:
                text = f"{neg}{whole}"
            else:
                g = math.gcd(rem, denom)
                frac = f"{rem // g}/{denom // g}"
                text = f"{neg}{whole}-{frac}" if whole else f"{neg}{frac}"
            break
    if text is None:
        text = f"{neg}{abs_in:.3f}".rstrip("0").rstrip(".")
    return f'{text}"' if quote else text


def _fmt_scalar(value, imperial=False, *, unit=False):
    if imperial:
        return _fmt_in(value, quote=unit)
    return f"{value:g} mm" if unit else f"{value:g}"


def _xyz(values, imperial=False):
    if imperial:
        return " × ".join(_fmt_in(v) for v in values)
    return " × ".join(f"{v:.3f}".rstrip("0").rstrip(".") for v in values)


def _size(data):
    imperial = _is_imperial(data)
    unit = " in" if imperial else " mm"
    return _xyz((data[f"{key}_mm"] for key in ("width", "depth", "height")), imperial) + unit


def _id(number):
    return f"{number:02d}"


@dataclass
class Plate:
    title: str
    step: int
    pieces: list
    context: list


EXPLICIT_ROLE_ORDER = {
    "caster-block": (1, 0),
    "plinth": (1, 1),
    "base-frame": (1, 2),
    "leg": (1, 3),
    "apron": (1, 4),
    "rail": (1, 5),
    "stretcher": (1, 6),
    "brace": (1, 7),
    "support": (1, 8),
    "riser-post": (1, 9),
    "wing-apron": (1, 10),
    "case-side": (2, 0),
    "side": (2, 1),
    "divider": (2, 2),
    "case-back": (2, 3),
    "back": (2, 4),
    "cleat": (2, 5),
    "shelf": (2, 6),
    "top": (3, 0),
    "drawer-box": (4, 0),
    "drawer-side": (4, 1),
    "drawer-end": (4, 2),
    "drawer-bottom": (4, 3),
    "drawer-front": (4, 4),
    "door": (4, 5),
}


def explicit_stage_for(role: str) -> tuple[int, int]:
    """Return (stage, suborder) for explicit-frame roles in logical build sequence."""
    return EXPLICIT_ROLE_ORDER.get(role, (5, 0))


def connected_order(job):
    """Order receiver groups before the members that fasten into them.

    Keep the existing five stages for the printed overview. A closed frame
    can have reciprocal dependencies, so retain a stable dry-fit order there.
    """
    if not getattr(job, "connections", ()):
        return {}
    by_id = {p.id: p.role for p in job.pieces}
    after = {role: set() for role in by_id.values()}
    for joint in job.connections:
        a, b = by_id[joint["piece"]], by_id[joint["mate"]]
        if a != b:
            after[a].add(b)
    priority = {**EXPLICIT_ROLE_ORDER, "board": (1, 2), "post": (1, 3), "slat": (2, 6),
                "picket": (2, 6), "batten": (2, 6), "cap": (3, 0)}
    rank = {role: (*priority.get(role, (5, 0)), role) for role in after}
    result = {}
    while len(result) < len(after):
        remaining = after.keys() - result.keys()
        ready = [r for r in remaining if not (after[r] & remaining)]
        role = min(ready or remaining, key=rank.get)
        stage = max([rank[role][0], *(result[r][0] for r in after[role] if r in result)])
        result[role] = (stage, len(result))
    return result


def _groups(job, data):
    """Use the same stage sequence as the furniture generator, within each stage by bay."""
    if data["family"] in joints.FAMILIES:
        return [Plate("Joint detail", 0, job.pieces, [])]
    extra_ids = {
        entry["id"]
        for key in ("extra_boards", "extra_panels")
        for entry in data.get(key, ())
        if isinstance(entry, dict) and "id" in entry
    }
    wing_ids = {w.piece for w in job.wings} | {w.cleat for w in job.wings if w.cleat}
    groups = defaultdict(list)
    cases = defaultdict(list)
    order = connected_order(job)
    for p in job.pieces:
        if p.id in wing_ids or p.role in ("wing", "wing-cleat"):
            key = (8, 0, "Folding wings")
        elif data.get("frame") == "explicit":
            stage, sub = order.get(p.role, explicit_stage_for(p.role))
            if p.role == "drawer-box":
                prefix = re.sub(r"-(bottom|left|right|fb-front|fb-back)$", "", p.id)
                key = (stage, sub, f"{prefix} box")
            else:
                key = (stage, sub, p.role)
        elif p.id in extra_ids or p.role in ("custom-board", "custom-panel"):
            key = (7, 0, "Custom fixtures")
        elif p.role == "caster-block":
            key = (1, 0, "Caster backing blocks")
        elif p.role in ("rail", "leg", "support"):
            key = (1, 1, "Front frame" if p.id.endswith("front") else "Rear frame")
        elif p.role == "brace":
            key = (1, 2, "Transverse rails")
        elif p.role == "plinth":
            key = (1, 3, "Recessed plinth")
        elif p.role == "top":
            key = (6, 0, "Replaceable top")
        else:
            case = p.id[:6] if p.id.startswith("bay-") else "case"
            label = case.replace("-", " ").capitalize()
            if p.role.startswith("drawer-"):
                drawer = p.id.rsplit("-", 1)[0].replace("-", " ").capitalize()
                key = (3, 0, drawer)
            elif p.role == "door":
                key = (4, 0, label + " doors")
            elif p.role == "shelf" and p.id.endswith("-lower-shelf"):
                key = (5, 0, label + " lower shelf")
            elif p.role == "shelf":
                key = (5, 0, label + " shelves")
            else:
                key = (2, 0, label + " panels")
                cases[case].append(p)
        groups[key].append(p)
    stages = sorted({k[0] for k in groups})
    plates = []
    for stage, sub, title in sorted(groups):
        pieces = groups[(stage, sub, title)]
        context = []
        if title in ("Transverse rails", "Replaceable top"):
            context = [p for p in job.pieces if p.role == "rail"]
        elif stage in (4, 5) and data.get("frame") != "explicit":
            key = pieces[0].id[:6] if pieces[0].id.startswith("bay-") else "case"
            if pieces[0].id.endswith("-lower-shelf"):
                context = [p for p in job.pieces if p.id.startswith(key + "-support-")]
            else:
                context = cases[key]
        step_num = min(stages.index(stage) + 2, len(job.steps))
        for start in range(0, len(pieces), 9):
            section = pieces[start : start + 9]
            if order and stage != 8:
                selected = {p.id for p in section}
                backing = {r["mate"] for r in job.connections if r["piece"] in selected}
                context = [p for p in job.pieces if p.id in backing - selected]
            name = title + (f"  /  {start // 9 + 1}" if len(pieces) > 9 else "")
            plates.append(Plate(name, step_num, section, context))
    return plates


def _ends(piece):
    return tuple(a + b for a, b in zip(piece.origin, piece.size))


def _bounds(pieces):
    return tuple(min(p.origin[i] for p in pieces) for i in range(3)), tuple(
        max(_ends(p)[i] for p in pieces) for i in range(3)
    )


def _offsets(plate, data):
    """Keep every part oriented as built. Offsets are for legibility only."""
    low, high = _bounds(plate.pieces + plate.context)
    span = max(b - a for a, b in zip(low, high))
    center = [(a + b) / 2 for a, b in zip(low, high)]
    offsets = {}
    for p in plate.pieces:
        x, y, z = [a + b / 2 - c for a, b, c in zip(p.origin, p.size, center)]
        if data["family"] in joints.FAMILIES:
            if data["family"] == "dowel":
                v = (
                    0,
                    math.copysign(max(span * 0.20, data["dowel_length_mm"] * 0.7), y),
                    0,
                )
            else:
                v = (0, 0, 0) if p == plate.pieces[0] else (span * 0.53, 0, 0)
        elif p.role == "caster-block":
            v = (x * 0.55, y * 0.55, -span * 0.12)
        elif p.role == "wing":
            v = (x * 0.45, y * 0.45, span * 0.18)
        elif p.role == "wing-cleat":
            v = (x * 0.45, y * 0.45, -span * 0.15)
        elif p.role in ("custom-board", "custom-panel"):
            v = (x * 0.35, y * 0.35, z * 0.35)
        elif p.role in ("rail", "leg", "support", "plinth"):
            v = (
                (0, 0, span * 0.115 if p.role == "rail" else 0)
                if p.role != "plinth"
                else (x * 0.55, y * 0.55, 0)
            )
        elif p.role in ("brace", "top"):
            v = (x * 0.07, 0, span * 0.15)
        elif p.role == "shelf":
            v = (0, -span * 0.72, z * 0.42)
        elif p.role == "door":
            v = (x * 0.50, -span * 0.70, 0)
        elif p.role == "drawer-front":
            v = (0, -span * 0.72, 0)
        elif p.role == "drawer-bottom":
            v = (0, 0, -span * 0.42)
        elif p.role == "drawer-end":
            v = (0, math.copysign(span * 0.29, y), 0)
        elif p.role in ("side", "drawer-side"):
            v = (math.copysign(span * 0.42, x), 0, 0)
        elif p.role == "back":
            v = (0, span * 0.6, 0)
        else:
            if abs(z) <= 1e-3:
                v = (x * 0.14, y * 0.14, 0.0)
            else:
                v = (0, 0, math.copysign(span * 0.47, z))
        offsets[p.id] = v
    return offsets


def _cut(block, op):
    """Subtract a rectangular machining operation as up to six smaller blocks."""
    lo, hi = block
    a, b = op
    eps = 1e-6
    left = [max(v, w) for v, w in zip(lo, a)]
    right = [min(v, w) for v, w in zip(hi, b)]
    if any(v >= w - eps for v, w in zip(left, right)):
        return [block]
    pieces = []
    lo = list(lo)
    hi = list(hi)
    for axis in range(3):
        if lo[axis] < left[axis] - eps:
            edge = hi.copy()
            edge[axis] = left[axis]
            pieces.append((tuple(lo), tuple(edge)))
            lo[axis] = left[axis]
        if hi[axis] > right[axis] + eps:
            edge = lo.copy()
            edge[axis] = right[axis]
            pieces.append((tuple(edge), tuple(hi)))
            hi[axis] = right[axis]
    return pieces


def _blocks(p, ops):
    result = [(p.origin, _ends(p))]
    for op in ops:
        if len(op.size) != 2:
            continue
        axis = "xyz".index(op.face[0])
        start = list(op.uv)
        start.insert(axis, p.size[axis] - op.depth if op.face[1] == "+" else 0)
        a = tuple(v + w for v, w in zip(start, p.origin))
        size = list(op.size)
        size.insert(axis, op.depth)
        b = tuple(v + w for v, w in zip(a, size))
        result = [item for block in result for item in _cut(block, (a, b))]
    return result


def _project(x, y, z):
    return ((x + y) * COS, z + (y - x) / 2)


def _add(a, b):
    return tuple(v + w for v, w in zip(a, b))


@dataclass
class _Face:
    part: str
    axis: int
    at: float
    shape: object

    def depth(self, point):
        # At a single projected point, x-y increases towards the viewer.
        if self.axis == 0:
            return 2 * self.at - point.x / COS
        if self.axis == 1:
            return point.x / COS - 2 * self.at
        return 2 * (self.at - point.y)


def _faces(pieces, ops, offsets):
    planes = defaultdict(list)
    for piece in pieces:
        delta = offsets.get(piece.id, (0, 0, 0))
        for a, b in _blocks(piece, ops[piece.id]):
            lo, hi = _add(a, delta), _add(b, delta)
            for axis, at in enumerate((hi[0], lo[1], hi[2])):
                spans = [(v, w) for i, (v, w) in enumerate(zip(lo, hi)) if i != axis]
                pts = []
                for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    pt = [spans[0][u], spans[1][v]]
                    pt.insert(axis, at)
                    pts.append(_project(*pt))
                planes[piece.id, axis, at].append(Polygon(pts))
    return [
        _Face(*key, union_all(polys, grid_size=1e-6)) for key, polys in planes.items()
    ]


def _depths(axis, at, px, py):
    return np.where(
        axis == 0,
        2 * at - px / COS,
        np.where(axis == 1, px / COS - 2 * at, 2 * (at - py)),
    )


def _visible(faces):
    """Hide projected surfaces behind nearer boards, including partially obscured rails."""
    if not faces:
        return
    shapes = np.array([f.shape for f in faces], dtype=object)
    axes = np.array([f.axis for f in faces], dtype=np.int8)
    ats = np.array([f.at for f in faces], dtype=np.float64)
    bounds = shapely.bounds(shapes)
    xmin, ymin, xmax, ymax = bounds[:, 0], bounds[:, 1], bounds[:, 2], bounds[:, 3]
    min_d = np.where(
        axes == 0,
        2 * ats - xmax / COS,
        np.where(axes == 1, xmin / COS - 2 * ats, 2 * (ats - ymax)),
    )
    max_d = np.where(
        axes == 0,
        2 * ats - xmin / COS,
        np.where(axes == 1, xmax / COS - 2 * ats, 2 * (ats - ymin)),
    )
    index = STRtree(shapes)
    src, dst = index.query(shapes, predicate="intersects")
    mask = (
        (src != dst)
        & (max_d[dst] > min_d[src] + 1e-5)
        & ~((axes[dst] == axes[src]) & (np.abs(ats[dst] - ats[src]) <= 1e-5))
    )
    src = src[mask]
    dst = dst[mask]
    blockers_by_src = [[] for _ in range(len(faces))]
    if src.size:
        overlaps = shapely.intersection(shapes[src], shapes[dst])
        keep = shapely.area(overlaps) >= 1e-5
        if np.any(keep):
            src = src[keep]
            dst = dst[keep]
            coords = shapely.get_coordinates(shapely.point_on_surface(overlaps[keep]))
            px, py = coords[:, 0], coords[:, 1]
            front = _depths(axes[dst], ats[dst], px, py) > (
                _depths(axes[src], ats[src], px, py) + 1e-5
            )
            for s_idx, d_idx in zip(src[front].tolist(), dst[front].tolist()):
                blockers_by_src[s_idx].append(shapes[d_idx])
    for face, blockers in zip(faces, blockers_by_src):
        if not blockers:
            visible = face.shape
        elif len(blockers) == 1:
            visible = face.shape.difference(blockers[0], grid_size=1e-6)
        else:
            visible = face.shape.difference(union_all(blockers), grid_size=1e-6)
        for region in getattr(visible, "geoms", [visible]):
            if region.area > 1e-4:
                yield face, region


def _text(c, x, y, value, size=9, color=INK, bold=False, width=0, right=False):
    font = "VeraBold" if bold else "Vera"
    if width:
        size = min(size, width * PT / stringWidth(value, font, 1))
    require(size >= 5.5, "Assembly label is too long. Shorten project or material IDs.")
    c.setFont(font, size / PT)
    c.setFillColor(_color(color))
    (c.drawRightString if right else c.drawString)(x, y, value)


def _wrap(c, x, y, value, width, size=9, limit=3):
    lines = []
    current = ""
    for word in value.split():
        if stringWidth((current + " " + word).strip(), "Vera", size) > width * PT:
            lines.append(current)
            current = word
        else:
            current = (current + " " + word).strip()
    lines.append(current)
    if len(lines) > limit and size > 7:
        return _wrap(c, x, y, value, width, size - 0.5, limit)
    require(len(lines) <= limit, "Assembly instruction does not fit its page")
    for i, line in enumerate(lines):
        _text(c, x, y - i * size * 0.46, line, size, width=width)


def _rect(c, x, y, w, h, color):
    c.setFillColor(_color(color))
    c.rect(x, y, w, h, stroke=0, fill=1)


def _line(c, a, b, color=RULE, width=0.25):
    c.setStrokeColor(_color(color))
    c.setLineWidth(width)
    c.line(*a, *b)


def _badge(c, x, y, value, color=TEAL):
    c.setStrokeColor(_color(WHITE))
    c.setFillColor(_color(color))
    c.setLineWidth(0.45)
    c.circle(x, y, 4.1, stroke=1, fill=1)
    c.setFillColor(_color(WHITE))
    c.setFont("VeraBold", 7.3 / PT)
    c.drawCentredString(x, y - 0.91, value)


def _markers(c, anchors, labels, panel, dots, clearance):
    """Aim a short leader at narrow parts so the badge stays off their edges."""
    occupied = []
    x, y, w, h = panel
    for key, (_, anchor, room) in anchors.items():
        a, b = anchor
        candidates = [anchor] if room >= 4.5 else []
        for r in (11, 16, 23, 33, 45, 60):
            candidates.extend(
                (a + r * math.cos(i * math.pi / 8), b + r * math.sin(i * math.pi / 8))
                for i in (4, 12, 0, 8, 2, 6, 10, 14, 1, 3, 5, 7, 9, 11, 13, 15)
            )
        allowed = [
            p
            for p in candidates
            if x + 5 < p[0] < x + w - 5
            and y + 5 < p[1] < y + h - 5
            and all(math.dist(p, q) > 9.5 for q in occupied)
        ]
        require(allowed, "Assembly label placement failed")
        point = next(
            (
                p
                for p in allowed
                if (p == anchor or room >= 4.5 or clearance(p) >= 4.5)
                and all(math.dist(p, q) > 5 + r for q, r in dots)
                and all(
                    math.dist(p, q) > 6 for k, (_, q, _) in anchors.items() if k != key
                )
            ),
            allowed[0],
        )
        occupied.append(point)
        if point != anchor:
            _line(c, point, anchor, WHITE, 0.9)
            _line(c, point, anchor, INK, 0.32)
            c.setFillColor(_color(INK))
            c.circle(*anchor, 0.59, stroke=0, fill=1)
        _badge(c, *point, labels[key], INK)


def _polygon(c, polygon, plot, color, edge, width):
    path = c.beginPath()
    for ring in (polygon.exterior, *polygon.interiors):
        path.moveTo(*plot(ring.coords[0]))
        for pt in ring.coords[1:]:
            path.lineTo(*plot(pt))
        path.close()
    c.setFillColor(_color(color))
    c.setStrokeColor(_color(edge))
    c.setLineWidth(width)
    c.drawPath(path, stroke=1, fill=1, fillMode=0)


def _round_face(center, radius, axis):
    """Orthographic projection of a circle on a named stock face."""
    ends = []
    for i in range(24):
        t = i * math.pi / 12
        delta = [radius * math.cos(t), radius * math.sin(t)]
        delta.insert(axis, 0)
        ends.append(_project(*_add(center, delta)))
    return Polygon(ends)


def _pins(c, job, data, plot):
    for fitting in job.hardware:
        x, y, z = fitting.at
        half = data["dowel_length_mm"] / 2
        radius = data["dowel_diameter_mm"] / 2
        front = _round_face((x, y - half, z), radius, 1)
        rear = _round_face((x, y + half, z), radius, 1)
        _polygon(c, union_all([front, rear]).convex_hull, plot, "#DFA94E", INK, 0.16)
        _polygon(c, front, plot, "#FFE1A5", INK, 0.16)


def _palette(job, piece, context):
    """Share the finished surface colors between the print and interactive guides."""
    if piece in context:
        return SHADE
    if getattr(job, "appearance", None):
        from .appearance import resolve_piece_color

        if rgb := resolve_piece_color(piece, job.appearance):
            return tuple("#" + "".join(f"{round(v * 255 * shade):02x}" for v in rgb)
                         for shade in (.74, .88, 1.0))
    if piece.stock == "board":
        return BOARD
    return PAINT if piece.role in ("door", "drawer-front", "top", "shelf", "rail") else WOOD


def _diagram(c, job, data, plate, labels, panel):
    active = plate.pieces if plate else job.pieces
    context = plate.context if plate else []
    pieces = active + context
    offsets = _offsets(plate, data) if plate else {}
    pieces_by_id = {p.id: p for p in pieces}
    ops = defaultdict(list)
    for op in job.operations:
        ops[op.piece].append(op)
    faces = _faces(pieces, ops, offsets)
    x, y, w, h = panel
    u = min(f.shape.bounds[0] for f in faces)
    v = min(f.shape.bounds[1] for f in faces)
    s = max(f.shape.bounds[2] for f in faces)
    t = max(f.shape.bounds[3] for f in faces)
    scale = min((w - 20) / (s - u), (h - 20) / (t - v))

    def plot(point):
        return x + w / 2 + (point[0] - (s + u) / 2) * scale, y + h / 2 + (
            point[1] - (t + v) / 2
        ) * scale

    if plate:
        c.saveState()
        clip = c.beginPath()
        clip.rect(x, y, w, h)
        c.clipPath(clip, stroke=0, fill=0)
        c.setDash(1.7, 1)
        for p in active:
            center = _add(p.origin, [v / 2 for v in p.size])
            if data["family"] in ("mortise-tenon", "dado", "rabbet"):
                center = (p.origin[0], center[1], center[2])
            _line(
                c,
                plot(_project(*center)),
                plot(_project(*_add(center, offsets[p.id]))),
                "#8FA5A8",
                0.25,
            )
        c.setDash()
        c.restoreState()
    dots = []
    anchors = {}
    for face, polygon in _visible(faces):
        piece = pieces_by_id[face.part]
        palette = _palette(job, piece, context)
        _polygon(
            c,
            polygon,
            plot,
            palette[face.axis],
            "#95ABAE" if piece in context else INK,
            0.13 if not plate else 0.19,
        )
        if not plate or piece in context:
            continue
        if face.part not in anchors or polygon.area > anchors[face.part][0]:
            pt = polygon.representative_point()
            anchors[face.part] = (
                polygon.area,
                plot((pt.x, pt.y)),
                polygon.boundary.distance(pt) * scale,
            )
        for op in ops[face.part]:
            if len(op.size) != 1 or op.face != ("x+", "y-", "z+")[face.axis]:
                continue
            q = list(op.uv)
            q.insert(face.axis, piece.size[face.axis] if op.face[1] == "+" else 0)
            center = _add(_add(q, piece.origin), offsets[face.part])
            uv = _project(*center)
            if polygon.covers(Point(uv)):
                radius = op.size[0] / 2
                dots.append((plot(uv), max(0.68, scale * radius)))
                if scale * radius < 0.8:
                    c.setFillColor(_color(AMBER))
                    c.setStrokeColor(_color(WHITE))
                    c.setLineWidth(0.13)
                    c.circle(*plot(uv), 0.68, stroke=1, fill=1)
                else:
                    _polygon(
                        c,
                        _round_face(center, radius, face.axis),
                        plot,
                        AMBER,
                        INK,
                        0.10,
                    )
    if plate:
        if data["family"] == "dowel":
            _pins(c, job, data, plot)
        outline = union_all([f.shape for f in faces])
        ox, oy = plot((0, 0))

        def clearance(pt):
            return scale * outline.distance(
                Point((pt[0] - ox) / scale, (pt[1] - oy) / scale)
            )

        _markers(c, anchors, labels, panel, dots, clearance)
        return set(pieces_by_id) - set(anchors) - {p.id for p in context}
    return set()


def _header(c, data, page, total, title, subtitle):
    c.scale(PT, PT)
    _rect(c, 0, 282, 420, 15, INK)
    _rect(c, 0, 282, 6, 15, TEAL)
    _text(c, 13, 288, "CAD WORKSHOP    /    WOODWORKING", 10, WHITE, True)
    _text(c, 176, 288, data["name"], 9, WHITE, width=162)
    _text(
        c,
        407,
        288,
        f"ASSEMBLY      {_id(page)}   /   {_id(total)}",
        9,
        WHITE,
        True,
        right=True,
    )
    _text(c, 13, 265, title, 25, INK, True, width=250)
    _text(c, 13, 255, subtitle, 10, MID, width=250)
    _text(c, 407, 267, _size(data), 14, TEAL, True, width=132, right=True)
    _text(
        c, 407, 256, "OVERALL    /    WIDTH × DEPTH × HEIGHT", 8, MID, True, right=True
    )
    _line(c, (13, 15), (407, 15), RULE, 0.32)
    _text(c, 13, 8, "SCHEMATIC   /   Not to scale", 8, MID, True)
    _text(
        c,
        100,
        8,
        "Datum at front left bottom.   +X right    +Y back    +Z up.   "
        + ("Dimensions in in." if _is_imperial(data) else "Dimensions in mm."),
        8,
        MID,
    )
    _text(
        c,
        407,
        8,
        "Check the actual stock and hardware before cutting.",
        8,
        AMBER,
        True,
        right=True,
    )
    _rect(c, 13, 51, 248, 194, PALE)


def _summary(pieces, ops, fittings):
    return "    /    ".join(
        f"{n} {label}" + ("s" if n != 1 else "")
        for n, label in ((pieces, "piece"), (ops, "operation"), (fittings, "fitting"))
    )


def _totals(job):
    return _summary(len(job.pieces), len(job.operations), len(job.hardware))


def _cover(c, job, data, labels, total):
    title = data["family"].replace("-", " ").capitalize()
    _header(c, data, 1, total, title + " assembly", _totals(job))
    _text(c, 19, 235, "ASSEMBLED VIEW", 9, TEAL, True)
    _diagram(c, job, data, None, labels, (17, 70, 240, 161))
    _text(
        c,
        19,
        61,
        "Match IDs to panels.csv or cut-list.csv. Refer to operations.csv and hardware.csv for exact locations.",
        9,
        MID,
        width=230,
    )
    _text(c, 273, 238, "Assembly sequence", 14, INK, True)
    if len(job.steps) <= 5 and data["family"] not in joints.FAMILIES:
        _locator(c, job, {p.id for p in job.pieces}, 217 - 29 * len(job.steps))
    step_height = min(29, 181 / len(job.steps))
    for i, step in enumerate(job.steps, 1):
        y = 222 - step_height * (i - 1)
        _line(c, (273, y + 7), (407, y + 7))
        _badge(c, 277, y, _id(i))
        _wrap(c, 286, y - 1, step, 120, 10.8, 4)
    _rect(c, 13, 23, 394, 20, "#FDF1DD")
    _text(c, 19, 31, "BEFORE USE", 9, AMBER, True)
    _wrap(
        c,
        58,
        34,
        "Verify fit and movement on a dry assembly. Confirm connections, bracing, anchorage and load capacity with a qualified person. The drawings show part locations and do not certify structural performance.",
        342,
        9.5,
        2,
    )
    c.showPage()


def _operation_summary(c, ops, fittings, top, imperial=False, profiles=()):
    if ops or profiles:
        _text(c, 273, top, "Machining", 10, TEAL, True)
        rows = Counter((o.face, o.kind, o.depth) for o in ops)
        top -= 7
        for (face, kind, depth), qty in sorted(rows.items()):
            if top < 66:
                _text(
                    c,
                    273,
                    top,
                    "See operations.csv for the remaining cuts.",
                    8,
                    MID,
                )
                break
            _text(c, 273, top, f"{qty} × {kind}    /    {face.upper()}", 8.5)
            _text(
                c,
                407,
                top,
                f"depth {_fmt_scalar(depth, imperial, unit=True)}",
                8.5,
                MID,
                right=True,
            )
            top -= 6
        for prof in profiles:
            if top < 66:
                break
            edges = ", ".join(prof.edges)
            _text(
                c,
                273,
                top,
                f"1 × {prof.kind} {_fmt_scalar(prof.size_mm, imperial, unit=True)}    /    {prof.face.upper()}",
                8.5,
            )
            _text(c, 407, top, edges, 8.0, MID, right=True)
            top -= 6
    if fittings and top >= 64:
        _text(c, 273, top - 2, "Fittings", 10, TEAL, True)
        line = "     ".join(
            f"{qty} × {key}"
            for key, qty in sorted(Counter(f.kind for f in fittings).items())
        )
        _text(c, 273, top - 9, line, 8.5, width=133)
        top -= 16
    return top


def _locator(c, job, keys, top):
    """Front elevation showing which parts belong to this plate."""
    if top < 90:
        return
    height = min(top - 51, 62)
    _rect(c, 273, 51, 134, height, PALE)
    _text(c, 277, 51 + height - 6, "FRONT ELEVATION   /   XZ", 8, TEAL, True)
    if len(keys) < len(job.pieces):
        _text(c, 403, 51 + height - 6, "Active parts in teal", 8, MID, right=True)
    low, high = _bounds(job.pieces)
    w, h = high[0] - low[0], high[2] - low[2]
    scale = min(124 / w, (height - 15) / h)
    x = 340 - w * scale / 2
    z = 55 + (height - 15 - h * scale) / 2
    for p in sorted(job.pieces, key=lambda p: (p.id in keys, -p.origin[1])):
        active = p.id in keys
        c.setFillColor(_color("#80C9B9" if active else "#D8E1E3"))
        c.setStrokeColor(_color(TEAL if active else "#A5B6B9"))
        c.setLineWidth(0.18)
        c.rect(
            x + (p.origin[0] - low[0]) * scale,
            z + (p.origin[2] - low[2]) * scale,
            p.size[0] * scale,
            p.size[2] * scale,
            stroke=1,
            fill=1,
        )


def _material(value):
    # Preserve both ends of long material IDs. The CSV records the whole value.
    return (
        value
        if stringWidth(value, "Vera", 6) / PT <= 62
        else value[:18] + "..." + value[-6:]
    )


def _plate(c, job, data, plate, labels, page, total):
    imperial = _is_imperial(data)
    keys = {p.id for p in plate.pieces}
    ops = [o for o in job.operations if o.piece in keys]
    fittings = [o for o in job.hardware if o.piece in keys]
    subtitle = _summary(len(keys), len(ops), len(fittings))
    _header(c, data, page, total, plate.title, subtitle)
    _text(c, 19, 235, "EXPLODED VIEW", 9, TEAL, True)
    if plate.context:
        _text(c, 255, 235, "Gray parts show mounting context.", 8, MID, right=True)
    hidden = _diagram(c, job, data, plate, labels, (17, 67, 240, 165))
    legend = (
        "Amber marks visible bores. Small dots are enlarged."
        if any(len(o.size) == 1 for o in ops)
        else "Match the numbered parts to the list at right."
    )
    if hidden:
        legend = "Hidden in projection   /   " + ", ".join(
            labels[k] for k in sorted(hidden)
        )
    _text(c, 19, 59, legend, 8, MID, width=103)
    _text(c, 255, 59, "Dashed lines indicate diagram offsets only.", 8, MID, right=True)
    _text(c, 273, 238, "Part positions", 14, INK, True)
    _text(c, 273, 229, "ID  /  MATERIAL", 8, MID, True)
    _text(c, 407, 229, "SIZE XYZ  /  LOWER CORNER XYZ", 8, MID, True, right=True)
    y = 219
    for p in plate.pieces:
        _line(c, (273, y + 6), (407, y + 6))
        _badge(c, 277, y - 1, labels[p.id], INK)
        _text(c, 285, y, p.id, 9, INK, True, width=62)
        _text(c, 285, y - 5, _material(p.material), 8, MID, width=62)
        _text(c, 407, y, _xyz(p.size, imperial), 9, TEAL, True, width=57, right=True)
        _text(c, 407, y - 5, _xyz(p.origin, imperial), 8, MID, width=57, right=True)
        y -= 14
    _line(c, (273, y + 6), (407, y + 6))
    if data["family"] in joints.FAMILIES:
        _text(c, 273, y - 6, "Joint machining", 11, TEAL, True)
        _text(
            c,
            273,
            y - 14,
            "Face  /  Local UV from stock minimum  /  Size  /  Depth",
            8,
            MID,
        )
        y -= 24
        for op in ops[:6]:
            _text(c, 273, y, op.id, 9, INK, True, width=42)
            _text(
                c,
                407,
                y,
                f"{op.face.upper()}    /    {_xyz(op.uv, imperial)}    /    {_xyz(op.size, imperial)}    /    {_fmt_scalar(op.depth, imperial)}",
                8.5,
                TEAL,
                width=86,
                right=True,
            )
            y -= 9
        if len(ops) > 6:
            _text(
                c,
                273,
                y,
                f"{len(ops) - 6} more operations in operations.csv.",
                8,
                MID,
            )
        if data["family"] == "dowel":
            _text(
                c,
                273,
                y - 10,
                f"{len(fittings)} dowels    /    diameter {_fmt_scalar(data['dowel_diameter_mm'], imperial)}    /    length {_fmt_scalar(data['dowel_length_mm'], imperial)}",
                9,
                INK,
                True,
            )
        _wrap(
            c,
            273,
            79,
            "Coordinates use the two remaining XYZ axes in order. Use bore centers for round holes and the low corner for rectangular cuts.",
            132,
            9,
        )
        _text(
            c,
            273,
            57,
            "Stock sizes include material removed by machining.",
            8.5,
            AMBER,
            True,
        )
    else:
        profs = [pr for pr in getattr(job, "edge_profiles", ()) if pr.piece in keys]
        free = _operation_summary(c, ops, fittings, y - 2, imperial=imperial, profiles=profs)
        _locator(c, job, keys, free - 3)
    _rect(c, 13, 23, 394, 20, "#E2F1ED")
    if plate.step:
        _text(c, 19, 31, "STEP  " + _id(plate.step), 9, TEAL, True)
        message = job.steps[plate.step - 1]
    else:
        _text(c, 19, 31, "DRY FIT", 9, TEAL, True)
        message = job.steps[-1]
    _wrap(c, 51, 34, message, 349, 10.5, 2)
    c.showPage()


def write(path, job, data):
    plates = _groups(job, data)
    labels = {p.id: _id(i) for i, p in enumerate(job.pieces, 1)}
    require(plates and job.steps, "An assembly needs parts and steps")
    require(
        all(g.step <= len(job.steps) for g in plates), "Assembly step does not exist"
    )
    c = Canvas(
        str(path), pagesize=tuple(d * PT for d in PAPER), invariant=1, pageCompression=1
    )
    c.setTitle(data["name"] + " / Assembly")
    c.setAuthor("CAD Workshop")
    _cover(c, job, data, labels, len(plates) + 1)
    for index, plate in enumerate(plates, 2):
        _plate(c, job, data, plate, labels, index, len(plates) + 1)
    c.save()


def verify(path, job, data):
    """Reopen every sheet. Check the edition, action sequence and per-piece placement."""
    plates = _groups(job, data)
    pages = PdfReader(path).pages
    texts = pdf_texts(path)
    require(
        len(pages) == len(plates) + 1 and len(texts) == len(pages),
        "Missing assembly sheets",
    )
    imperial = _is_imperial(data)
    seen = []
    labels = {p.id: _id(i) for i, p in enumerate(job.pieces, 1)}
    for i, (page, raw) in enumerate(zip(pages, texts), 1):
        require(
            page.user_unit == 1 and not page.rotation, "Unexpected assembly page units"
        )
        for box in (page.mediabox, page.cropbox):
            require(
                math.dist([float(n) / PT for n in box], (0, 0, *PAPER)) < 0.01,
                "Incorrect assembly page size",
            )
        text = " ".join(raw.split())
        for token in (
            data["name"],
            _size(data),
            f"ASSEMBLY {_id(i)} / {_id(len(pages))}",
            "Not to scale",
        ):
            require(token in text, "Missing assembly title or dimensions")
        if i == 1:
            require(
                " ".join(_totals(job).split()) in text
                and all(" ".join(step.split()) in text for step in job.steps),
                "Incorrect assembly instructions",
            )
        else:
            plate = plates[i - 2]
            require(" ".join(plate.title.split()) in text, "Wrong assembly group")
            for p in plate.pieces:
                row = " ".join(
                    (
                        labels[p.id],
                        p.id,
                        _material(p.material),
                        _xyz(p.size, imperial),
                        _xyz(p.origin, imperial),
                    )
                )
                require(row in text, f"Missing or changed assembly piece {p.id}")
                seen.append(p.id)
            if data["family"] in joints.FAMILIES:
                for op in job.operations[:6]:
                    row = (
                        f"{op.id} {op.face.upper()} / {_xyz(op.uv, imperial)} "
                        f"/ {_xyz(op.size, imperial)} / {_fmt_scalar(op.depth, imperial)}"
                    )
                    require(row in text, f"Incorrect joint operation {op.id}")
            else:
                require(
                    " ".join(job.steps[plate.step - 1].split()) in text,
                    "Wrong assembly step for this group",
                )
        # Count filled polygon paths separately from the circular part badges.
        contents = page.get_contents()
        polygons = _count_polygons(contents.get_data()) if contents is not None else 0
        require(
            polygons >= 3,
            "Assembly illustration missing",
        )
    require(
        Counter(seen) == Counter(p.id for p in job.pieces),
        "Assembly list does not match the job",
    )
    return {
        "assembly_pages": len(pages),
        "assembly_pieces": len(seen),
        "assembly_steps": len(job.steps),
    }
