"""Pure-Python KiCad (.kicad_pcb) S-expression reader and geometry extractor."""

from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from pathlib import Path

from ..parts.catalog import require
from ..review.records import regular

MAX_PCB_BYTES = 20 * 1024 * 1024  # 20 MiB hard cap
MAX_SEXPR_DEPTH = 64
EDGE_PROXIMITY_MM = 5.0
MIN_MOUNTING_DRILL_MM = 1.2
DEFAULT_THICKNESS_MM = 1.6
DEFAULT_COMPONENT_HEIGHT_MM = 12.0

_CONNECTOR_REF_RE = re.compile(
    r"^(?!JP(?:\d|$))(?:J|USB|PWR|CON|HDMI|ETH)", re.IGNORECASE
)
_CONNECTOR_NAME_RE = re.compile(
    r"(?:^|[:_/\-])(USB|PWR|CON|HDMI|ETH)", re.IGNORECASE
)
_MOUNTING_NAME_RE = re.compile(
    r"(?:mounting[_-]?hole|mechanical[_-]?hole)", re.IGNORECASE
)
_MOUNTING_REF_RE = re.compile(r"^(?:MH|H)\d+$", re.IGNORECASE)

_CONNECTOR_DEFAULTS = {
    "USB": (10.0, 4.0),
    "HDMI": (16.0, 6.5),
    "ETH": (16.5, 14.0),
    "PWR": (9.0, 6.0),
    "CON": (10.0, 6.0),
    "J": (10.0, 6.0),
}


def parse_sexpr(text: str) -> list:
    """Parse a single KiCad S-expression iteratively with bounded nesting depth."""
    require(isinstance(text, str) and text.strip(), "Empty S-expression input")
    stack: list[list] = []
    root = None
    n = len(text)
    i = 0

    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "(":
            if root is not None:
                raise ValueError("Unexpected extra top-level S-expression")
            new_list: list = []
            if stack:
                stack[-1].append(new_list)
            stack.append(new_list)
            if len(stack) > MAX_SEXPR_DEPTH:
                raise ValueError(
                    f"S-expression nesting depth exceeds {MAX_SEXPR_DEPTH}"
                )
            i += 1
            continue
        if ch == ")":
            if not stack:
                raise ValueError("Unmatched closing parenthesis in S-expression")
            completed = stack.pop()
            if not stack:
                root = completed
            i += 1
            continue
        if not stack:
            raise ValueError("Expected '(' at start of KiCad S-expression")
        if ch == '"':
            i += 1
            buf = []
            closed = False
            while i < n:
                c = text[i]
                if c == "\\":
                    i += 1
                    if i >= n:
                        raise ValueError("Unterminated escape in quoted string")
                    esc = text[i]
                    buf.append(
                        {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}.get(
                            esc, esc
                        )
                    )
                    i += 1
                elif c == '"':
                    closed = True
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            if not closed:
                raise ValueError("Unterminated quoted string in S-expression")
            stack[-1].append("".join(buf))
            continue

        start = i
        while i < n and not text[i].isspace() and text[i] not in '()"':
            i += 1
        stack[-1].append(text[start:i])

    if stack:
        raise ValueError("Unclosed '(' in S-expression")
    if root is None:
        raise ValueError("No S-expression found")
    return root


def _read_pcb_bytes(path: Path | str) -> bytes:
    target = regular(Path(path))
    size = target.stat().st_size
    require(
        0 < size <= MAX_PCB_BYTES,
        f"KiCad PCB file must be between 1 byte and {MAX_PCB_BYTES // (1024 * 1024)} MiB",
    )
    raw = target.read_bytes()
    require(
        0 < len(raw) <= MAX_PCB_BYTES and b"\x00" not in raw,
        "Invalid or oversized KiCad PCB file",
    )
    return raw


def _children(node: list, tag: str) -> list[list]:
    return [item for item in node[1:] if isinstance(item, list) and item and item[0] == tag]


def _first(node: list, tag: str) -> list | None:
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == tag:
            return item
    return None


def _float(token, label: str) -> float:
    require(isinstance(token, str), f"Expected numeric {label}")
    val = float(token)
    require(math.isfinite(val), f"Non-finite {label}")
    return val


def _xy(sub: list, label: str) -> tuple[float, float]:
    require(len(sub) >= 3, f"Expected X Y coordinates for {label}")
    return _float(sub[1], f"{label}.x"), _float(sub[2], f"{label}.y")


def _layer_names(node: list) -> list[str]:
    layers: list[str] = []
    for tag in ("layer", "layers"):
        sub = _first(node, tag)
        if sub:
            layers.extend(item for item in sub[1:] if isinstance(item, str))
    return layers


def _sample_arc(
    start: tuple[float, float], mid: tuple[float, float], end: tuple[float, float]
) -> list[tuple[float, float]]:
    """Sample a 3-point KiCad arc for accurate bounding boxes."""
    ax, ay = start
    bx, by = mid
    cx, cy = end
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return [start, mid, end]
    a2 = ax * ax + ay * ay
    b2 = bx * bx + by * by
    c2 = cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)

    def ang(pt):
        return math.atan2(pt[1] - uy, pt[0] - ux)

    t0, tm, t1 = ang(start), ang(mid), ang(end)

    def ccw_delta(a, b):
        return (b - a) % (2.0 * math.pi)

    span = ccw_delta(t0, t1)
    if ccw_delta(t0, tm) > span:
        span = span - 2.0 * math.pi
    steps = max(8, min(32, int(abs(span) / (math.pi / 16)) + 1))
    return [
        (ux + r * math.cos(t0 + span * k / steps), uy + r * math.sin(t0 + span * k / steps))
        for k in range(steps + 1)
    ]


def _polygon_area(pts: list[tuple[float, float]]) -> float:
    total = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1], strict=True):
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def _verify_closed_segments(segments: list[tuple[tuple[float, float], tuple[float, float]]], arc_present: bool) -> None:
    if not segments:
        return
    require(
        len(segments) >= (1 if arc_present else 3),
        "Edge.Cuts line outline needs at least 3 segments to form a closed loop",
    )
    # Cluster endpoints within 0.02 mm to handle KiCad rounding at corners.
    tol = 0.02
    anchors: list[tuple[float, float]] = []

    def index_of(pt: tuple[float, float]) -> int:
        for idx, ref in enumerate(anchors):
            if math.hypot(pt[0] - ref[0], pt[1] - ref[1]) <= tol:
                return idx
        anchors.append(pt)
        return len(anchors) - 1

    degree: dict[int, int] = defaultdict(int)
    non_degenerate = 0
    for p1, p2 in segments:
        if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) <= 1e-6:
            continue
        non_degenerate += 1
        u = index_of(p1)
        v = index_of(p2)
        degree[u] += 1
        degree[v] += 1

    require(non_degenerate >= (1 if arc_present else 3), "Degenerate Edge.Cuts segments")
    require(
        degree and all(deg >= 2 and deg % 2 == 0 for deg in degree.values()),
        "Edge.Cuts outline is not a closed loop",
    )


def _extract_outline(tree: list) -> dict:
    points: list[tuple[float, float]] = []
    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    arc_present = False
    sources: set[str] = set()

    for rect in _children(tree, "gr_rect"):
        if "Edge.Cuts" not in _layer_names(rect):
            continue
        start = _first(rect, "start")
        end = _first(rect, "end")
        require(start is not None and end is not None, "Invalid Edge.Cuts gr_rect")
        x1, y1 = _xy(start, "gr_rect.start")
        x2, y2 = _xy(end, "gr_rect.end")
        require(
            abs(x2 - x1) > 1e-3 and abs(y2 - y1) > 1e-3,
            "Edge.Cuts gr_rect has zero width or depth",
        )
        points.extend([(x1, y1), (x2, y2)])
        sources.add("gr_rect")

    for line in _children(tree, "gr_line"):
        if "Edge.Cuts" not in _layer_names(line):
            continue
        start = _first(line, "start")
        end = _first(line, "end")
        require(start is not None and end is not None, "Invalid Edge.Cuts gr_line")
        p1 = _xy(start, "gr_line.start")
        p2 = _xy(end, "gr_line.end")
        points.extend([p1, p2])
        segments.append((p1, p2))
        sources.add("gr_line")

    for arc in _children(tree, "gr_arc"):
        if "Edge.Cuts" not in _layer_names(arc):
            continue
        start = _first(arc, "start")
        mid = _first(arc, "mid")
        end = _first(arc, "end")
        require(
            start is not None and mid is not None and end is not None,
            "Invalid Edge.Cuts gr_arc",
        )
        p1 = _xy(start, "gr_arc.start")
        pm = _xy(mid, "gr_arc.mid")
        p2 = _xy(end, "gr_arc.end")
        points.extend(_sample_arc(p1, pm, p2))
        segments.append((p1, p2))
        arc_present = True
        sources.add("gr_arc")

    for poly in _children(tree, "gr_poly"):
        if "Edge.Cuts" not in _layer_names(poly):
            continue
        pts_node = _first(poly, "pts")
        require(pts_node is not None, "Invalid Edge.Cuts gr_poly")
        poly_pts: list[tuple[float, float]] = []
        for item in pts_node[1:]:
            if not isinstance(item, list) or not item:
                continue
            if item[0] == "xy":
                poly_pts.append(_xy(item, "gr_poly.xy"))
            elif item[0] == "arc":
                s = _first(item, "start")
                m = _first(item, "mid")
                e = _first(item, "end")
                require(s is not None and m is not None and e is not None, "Invalid Edge.Cuts gr_poly arc")
                poly_pts.extend(
                    _sample_arc(
                        _xy(s, "arc.start"), _xy(m, "arc.mid"), _xy(e, "arc.end")
                    )
                )
        require(len(poly_pts) >= 3, "Edge.Cuts gr_poly needs at least 3 vertices")
        require(_polygon_area(poly_pts) > 1e-3, "Edge.Cuts gr_poly has zero area")
        points.extend(poly_pts)
        sources.add("gr_poly")

    require(points, "No Edge.Cuts board outline found")
    _verify_closed_segments(segments, arc_present)

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    width_mm = max_x - min_x
    depth_mm = max_y - min_y
    require(width_mm > 0.1 and depth_mm > 0.1, "Board outline dimensions must be positive")
    return {
        "min_x": min_x,
        "max_x": max_x,
        "min_y": min_y,
        "max_y": max_y,
        "width_mm": width_mm,
        "depth_mm": depth_mm,
        "sources": sorted(sources),
    }


def _transform_point(
    fx: float, fy: float, angle_deg: float, lx: float, ly: float
) -> tuple[float, float]:
    """Transform footprint-local (lx, ly) into KiCad board coordinates."""
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    # KiCad positive rotation is visual CCW in a Y-down sheet coordinate system.
    return fx + lx * c + ly * s, fy - lx * s + ly * c


def _to_cad_frame(
    bx: float, by: float, bounds: dict
) -> tuple[float, float]:
    """Convert KiCad Y-down board coordinates into bottom-left +X right, +Y up CAD mm."""
    return bx - bounds["min_x"], bounds["max_y"] - by


def _footprint_at(fp: list) -> tuple[float, float, float]:
    at = _first(fp, "at")
    require(at is not None and len(at) >= 3, "Footprint missing (at X Y)")
    fx = _float(at[1], "footprint.at.x")
    fy = _float(at[2], "footprint.at.y")
    angle = _float(at[3], "footprint.at.angle") if len(at) >= 4 else 0.0
    return fx, fy, angle


def _footprint_meta(fp: list) -> tuple[str, str, str, dict[str, str]]:
    fp_name = fp[1] if len(fp) > 1 and isinstance(fp[1], str) else ""
    props: dict[str, str] = {}
    for prop in _children(fp, "property"):
        if len(prop) >= 3 and isinstance(prop[1], str) and isinstance(prop[2], str):
            props[prop[1].lower()] = prop[2]
    ref = props.get("reference", "")
    value = props.get("value", "")
    if not ref or not value:
        for ft in _children(fp, "fp_text"):
            if len(ft) >= 3 and isinstance(ft[1], str) and isinstance(ft[2], str):
                kind = ft[1].lower()
                if kind == "reference" and not ref:
                    ref = ft[2]
                elif kind == "value" and not value:
                    value = ft[2]
    return fp_name, ref, value, props


def _parse_float_prop(props: dict[str, str], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        raw = props.get(key.lower())
        if raw is None:
            continue
        try:
            val = float(raw.strip())
        except ValueError:
            continue
        if math.isfinite(val) and val > 0:
            return val
    return None


def _pad_drill(pad: list) -> float | None:
    drill = _first(pad, "drill")
    if not drill or len(drill) < 2:
        return None
    if drill[1] == "oval" and len(drill) >= 4:
        w = _float(drill[2], "pad.drill.w")
        h = _float(drill[3], "pad.drill.h")
        return min(w, h)
    vals = []
    for tok in drill[1:]:
        if isinstance(tok, str):
            try:
                v = float(tok)
            except ValueError:
                break
            if math.isfinite(v) and v > 0:
                vals.append(v)
        else:
            break
    return min(vals) if vals else None


def _footprint_bbox_cad(
    fp: list, fx: float, fy: float, angle: float, bounds: dict, *, courtyard_only: bool
) -> tuple[float, float, float, float] | None:
    pts_cad: list[tuple[float, float]] = []

    def add_local(lx: float, ly: float) -> None:
        bx, by = _transform_point(fx, fy, angle, lx, ly)
        pts_cad.append(_to_cad_frame(bx, by, bounds))

    if courtyard_only:
        for tag in ("fp_rect", "fp_line", "fp_poly"):
            for item in _children(fp, tag):
                layers = _layer_names(item)
                if not any(layer in ("F.CrtYd", "B.CrtYd") for layer in layers):
                    continue
                if tag in ("fp_rect", "fp_line"):
                    s, e = _first(item, "start"), _first(item, "end")
                    if s and e:
                        add_local(*_xy(s, f"{tag}.start"))
                        add_local(*_xy(e, f"{tag}.end"))
                else:
                    pts_node = _first(item, "pts")
                    if pts_node:
                        for pt in pts_node[1:]:
                            if isinstance(pt, list) and pt and pt[0] == "xy":
                                add_local(*_xy(pt, "fp_poly.xy"))
    else:
        for pad in _children(fp, "pad"):
            at = _first(pad, "at")
            size = _first(pad, "size")
            if not at or len(at) < 3:
                continue
            px, py = _xy(at, "pad.at")
            sw, sh = _xy(size, "pad.size") if size and len(size) >= 3 else (1.0, 1.0)
            p_ang = _float(at[3], "pad.at.angle") if len(at) >= 4 else 0.0
            rad = math.radians(p_ang)
            cp, sp = math.cos(rad), math.sin(rad)
            for dx in (-sw / 2, sw / 2):
                for dy in (-sh / 2, sh / 2):
                    add_local(px + dx * cp + dy * sp, py - dx * sp + dy * cp)

    if not pts_cad:
        return None
    xs = [p[0] for p in pts_cad]
    ys = [p[1] for p in pts_cad]
    return min(xs), min(ys), max(xs), max(ys)


def _connector_family(ref: str, fp_name: str, value: str) -> str | None:
    if _CONNECTOR_REF_RE.match(ref):
        upper = ref.upper()
        for prefix in ("USB", "HDMI", "ETH", "PWR", "CON", "J"):
            if upper.startswith(prefix):
                return prefix
    for candidate in (value, fp_name):
        match = _CONNECTOR_NAME_RE.search(candidate)
        if match:
            return match.group(1).upper()
    return None


def parse_pcb(path: Path | str) -> dict:
    """Safely parse a KiCad 6/7/8/9 .kicad_pcb file into CAD-normalized geometry."""
    raw = _read_pcb_bytes(path)
    source_sha256 = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8-sig")
    tree = parse_sexpr(text)
    require(
        isinstance(tree, list) and tree and tree[0] == "kicad_pcb",
        "Expected top-level (kicad_pcb ...) S-expression",
    )

    assumptions: list[str] = [
        "Coordinates are normalized to a bottom-left board origin in mm (+X right, +Y up, converted via y_cad = max_y - y_kicad).",
    ]

    version_node = _first(tree, "version")
    kicad_version = (
        int(version_node[1])
        if version_node and len(version_node) >= 2 and version_node[1].isdigit()
        else (version_node[1] if version_node and len(version_node) >= 2 else None)
    )

    thickness_mm = DEFAULT_THICKNESS_MM
    thickness_explicit = False
    general = _first(tree, "general")
    if general:
        t_node = _first(general, "thickness")
        if t_node and len(t_node) >= 2:
            thickness_mm = _float(t_node[1], "general.thickness")
            require(0.1 <= thickness_mm <= 20.0, "Board thickness outside 0.1–20.0 mm")
            thickness_explicit = True
    if not thickness_explicit:
        assumptions.append(
            f"PCB thickness defaulted to {DEFAULT_THICKNESS_MM} mm because (general (thickness ...)) was absent."
        )

    bounds = _extract_outline(tree)

    # Top-level declared nets (net 0 "" is unconnected).
    net_ids: set[int] = set()
    for net in _children(tree, "net"):
        if len(net) >= 2 and isinstance(net[1], str):
            try:
                nid = int(net[1])
            except ValueError:
                continue
            if nid > 0:
                net_ids.add(nid)

    footprints = _children(tree, "footprint") + _children(tree, "module")
    mounting_holes: list[dict] = []
    connectors: list[dict] = []
    explicit_heights: list[float] = []
    default_conn_heights: list[str] = []
    default_conn_widths: list[str] = []
    courtyard_conn_widths: list[str] = []

    for fp in footprints:
        fx, fy, angle = _footprint_at(fp)
        fp_name, ref, value, props = _footprint_meta(fp)
        bx, by = fx, fy
        x_rel, y_rel = _to_cad_frame(bx, by, bounds)

        comp_height = _parse_float_prop(
            props, ("height_mm", "component_height_mm", "height")
        )
        if comp_height is not None:
            explicit_heights.append(comp_height)

        is_mounting_fp = bool(
            _MOUNTING_NAME_RE.search(fp_name)
            or _MOUNTING_NAME_RE.search(value)
            or _MOUNTING_REF_RE.match(ref)
        )

        for pad in _children(fp, "pad"):
            pad_type = pad[2] if len(pad) >= 3 and isinstance(pad[2], str) else ""
            if pad_type not in ("np_thru_hole", "thru_hole"):
                continue
            drill_mm = _pad_drill(pad)
            if drill_mm is None or drill_mm < MIN_MOUNTING_DRILL_MM:
                continue
            if pad_type == "np_thru_hole" or is_mounting_fp:
                at = _first(pad, "at")
                px, py = _xy(at, "pad.at") if at and len(at) >= 3 else (0.0, 0.0)
                pbx, pby = _transform_point(fx, fy, angle, px, py)
                hx, hy = _to_cad_frame(pbx, pby, bounds)
                mounting_holes.append(
                    {
                        "ref": ref or "MH",
                        "footprint": fp_name,
                        "x_rel_mm": round(hx, 6),
                        "y_rel_mm": round(hy, 6),
                        "drill_mm": round(drill_mm, 6),
                        "pad_type": pad_type,
                    }
                )

        family = _connector_family(ref, fp_name, value)
        if family is not None:
            # Measure proximity from footprint origin (and courtyard/pads if present).
            edges_center = {
                "left": abs(x_rel),
                "right": abs(bounds["width_mm"] - x_rel),
                "front": abs(y_rel),
                "back": abs(bounds["depth_mm"] - y_rel),
            }
            edge = min(edges_center, key=edges_center.__getitem__)
            dist = edges_center[edge]

            courtyard = _footprint_bbox_cad(
                fp, fx, fy, angle, bounds, courtyard_only=True
            )
            pad_bbox = _footprint_bbox_cad(
                fp, fx, fy, angle, bounds, courtyard_only=False
            )
            bbox = courtyard or pad_bbox
            if dist > EDGE_PROXIMITY_MM and bbox is not None:
                xmin, ymin, xmax, ymax = bbox
                edges_bbox = {
                    "left": abs(xmin),
                    "right": abs(bounds["width_mm"] - xmax),
                    "front": abs(ymin),
                    "back": abs(bounds["depth_mm"] - ymax),
                }
                bbox_edge = min(edges_bbox, key=edges_bbox.__getitem__)
                if edges_bbox[bbox_edge] <= EDGE_PROXIMITY_MM:
                    edge = bbox_edge
                    dist = edges_bbox[bbox_edge]

            if dist <= EDGE_PROXIMITY_MM:
                default_w, default_h = _CONNECTOR_DEFAULTS[family]
                conn_w = _parse_float_prop(props, ("width_mm", "cutout_width_mm"))
                if conn_w is None:
                    if courtyard is not None:
                        span = (
                            courtyard[3] - courtyard[1]
                            if edge in ("left", "right")
                            else courtyard[2] - courtyard[0]
                        )
                        if span > 0.5:
                            conn_w = span
                            courtyard_conn_widths.append(ref or family)
                    elif pad_bbox is not None:
                        span = (
                            pad_bbox[3] - pad_bbox[1]
                            if edge in ("left", "right")
                            else pad_bbox[2] - pad_bbox[0]
                        )
                        if span > 0.5:
                            conn_w = max(span + 2.0, default_w * 0.6)
                            courtyard_conn_widths.append(ref or family)
                if conn_w is None:
                    conn_w = default_w
                    default_conn_widths.append(f"{ref or family}={default_w:g} mm")

                conn_h = comp_height
                if conn_h is None:
                    conn_h = default_h
                    default_conn_heights.append(f"{ref or family}={default_h:g} mm")
                else:
                    explicit_heights.append(conn_h)

                offset_mm = y_rel if edge in ("left", "right") else x_rel
                connectors.append(
                    {
                        "ref": ref or family,
                        "footprint": fp_name,
                        "value": value,
                        "edge": edge,
                        "offset_mm": round(offset_mm, 6),
                        "width_mm": round(conn_w, 6),
                        "height_mm": round(conn_h, 6),
                        "x_rel_mm": round(x_rel, 6),
                        "y_rel_mm": round(y_rel, 6),
                        "distance_to_edge_mm": round(dist, 6),
                    }
                )

    if explicit_heights:
        max_component_height_mm = max(
            explicit_heights
            + ([max(c["height_mm"] for c in connectors)] if connectors else [])
        )
    else:
        max_component_height_mm = max(
            [DEFAULT_COMPONENT_HEIGHT_MM]
            + ([max(c["height_mm"] for c in connectors)] if connectors else [])
        )
        assumptions.append(
            f"max_component_height_mm defaulted to {max_component_height_mm:g} mm because no (property \"Height_mm\" ...) values were present."
        )

    if courtyard_conn_widths:
        assumptions.append(
            "Connector cutout widths derived from courtyard/pad bounding spans for: "
            + ", ".join(courtyard_conn_widths)
            + "."
        )
    if default_conn_widths:
        assumptions.append(
            "Conservative default connector cutout widths assumed for: "
            + ", ".join(default_conn_widths)
            + "."
        )
    if default_conn_heights:
        assumptions.append(
            "Conservative default connector cutout heights assumed for: "
            + ", ".join(default_conn_heights)
            + "."
        )
    assumptions.append(
        "Verify physical PCB dimensions, connector clearances, component heights, and mounting hole diameters on the actual board before fabrication."
    )

    mounting_holes.sort(key=lambda h: (h["y_rel_mm"], h["x_rel_mm"], h["ref"]))
    connectors.sort(key=lambda c: (c["edge"], c["offset_mm"], c["ref"]))

    return {
        "source_sha256": source_sha256,
        "board": {
            "origin_mm": [round(bounds["min_x"], 6), round(bounds["min_y"], 6)],
            "width_mm": round(bounds["width_mm"], 6),
            "depth_mm": round(bounds["depth_mm"], 6),
            "thickness_mm": round(thickness_mm, 6),
            "max_component_height_mm": round(max_component_height_mm, 6),
            "outline_sources": bounds["sources"],
            "kicad_version": kicad_version,
        },
        "mounting_holes": mounting_holes,
        "connectors": connectors,
        "footprint_count": len(footprints),
        "net_count": len(net_ids),
        "assumptions": assumptions,
    }
