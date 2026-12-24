"""Straight fasteners and registered joinery on the common face of two pieces.

The connection schedule is shared by the dry run, native build and viewer.
Length is measured from the outside of the first member. A centered dowel
instead spans equal depths on the two sides of the interface.
"""

from __future__ import annotations

from math import dist

from .. import core
from ..parts.catalog import number, require
from . import solids
from .types import Hardware, Op

EPS = 1e-5
KINDS = ("screw", "wood-screw", "deck-screw", "nail", "dowel", "glue")
MAX_STATIONS = 200
SIZES = ("length", "diameter", "pilot", "pilot_depth")


def needs_review(row):
    """Accept the native draft or a checked, expanded connection."""
    return (row.get("basis") == "proposed" or row.get("count") == "unknown"
            or bool(row.get("quantity_unknown"))
            or (row["kind"] != "glue" and not (row.get("length_mm") or row.get("length_in"))))


def groups(links):
    """Stable components of an undirected contact or connection graph."""
    pending = set(links)
    result = []
    for key in links:
        if key not in pending:
            continue
        group, todo = set(), [key]
        while todo:
            current = todo.pop()
            if current in pending:
                pending.remove(current)
                group.add(current)
                todo.extend(links[current])
        result.append(sorted(group))
    return sorted(result, key=len, reverse=True)


def joint_groups(ids, rows):
    links = {k: set() for k in ids}
    for row in rows:
        a, b = row.get("piece"), row.get("mate")
        if a in links and b in links:
            links[a].add(b)
            links[b].add(a)
    return groups(links)


def interface(piece, mate):
    """Outside entry face, perpendicular axis, intersection minimum and spans."""
    lo = tuple(max(a, b) for a, b in zip(piece.origin, mate.origin))
    hi = tuple(min(a + u, b + v) for a, b, u, v in zip(piece.origin, mate.origin, piece.size, mate.size))
    spans = tuple(b - a for a, b in zip(lo, hi))
    if min(spans) < -EPS or sum(v > EPS for v in spans) != 2:
        return None
    axis = spans.index(min(spans))
    side = "-" if piece.origin[axis] < mate.origin[axis] else "+"
    return "xyz"[axis] + side, axis, lo, spans


def missing_ends(pieces, rows):
    """Inspect both bearing ends of a spanning member, independently of graph connectivity.

    A board lying across supports can instead attach through its broad face.
    A rail touching a slat along its side doesn't secure either end of the rail.
    """
    spans = {"slat", "shelf", "shelf-slat", "rail", "apron", "stretcher", "rung", "beam", "stringer"}
    pairs = {frozenset((r["piece"], r["mate"])) for r in rows if r.get("piece") and r.get("mate")}
    missing = []
    for p in pieces:
        if p.role not in spans:
            continue
        axis = p.axes[0] if p.stock == "board" else max(range(3), key=p.size.__getitem__)
        ends = {"-": [], "+": []}
        attached = set()
        for q in pieces:
            if p.id == q.id:
                continue
            contact = interface(p, q)
            if not contact or contact[1] != axis:
                continue
            # interface() returns the entry face, opposite the bearing face.
            side = "+" if contact[0].endswith("-") else "-"
            ends[side].append(q.id)
            if frozenset((p.id, q.id)) in pairs:
                attached.add(side)
        if not all(ends.values()):
            continue
        for side, mates in ends.items():
            if side not in attached:
                missing.append(dict(piece=p.id, face="xyz"[axis] + side, mates=sorted(mates),
                                    other_end_attached=bool(attached)))
    return missing


def end_message(row):
    return (f"Missing attachment at {row['piece']}.{row['face']} to "
            f"{' or '.join(row['mates'][:4])}. Check that end separately.")


def check_dowels(job):
    """Match each registered dowel to two opposed bores in assembly coordinates."""
    if not any(j["kind"] == "dowel" for j in job.connections):
        return []
    parts = {p.id: p for p in job.pieces}
    ops = {op.id: op for op in job.operations if op.kind == "dowel-bore"}
    pins = {h.id: h for h in job.hardware if h.kind == "dowel" and h.mate}
    pairs = []
    for row in job.connections:
        if row["kind"] != "dowel":
            continue
        for i in range(1, row["count"] + 1):
            uid = f"{row['id']}-{i:02d}"
            pin = pins.get(uid)
            require(pin and (pin.piece, pin.mate) == (row["piece"], row["mate"]),
                    f"Missing dowel station {uid} or wrong receiving part.")
            faces = []
            for suffix, pid in (("-a", pin.piece), ("-b", pin.mate)):
                op = ops.get(uid + suffix)
                require(op and op.piece == pid, f"Missing paired bore {uid + suffix} on {pid}.")
                _, _, _, center, _ = solids.local(parts[pid], op)
                require(dist(pin.at, center) <= EPS and abs(op.depth * 2 - pin.length_mm) <= EPS
                        and len(op.size) == 1 and abs(op.size[0] - pin.diameter_mm) <= EPS,
                        f"Check center, depth and diameter of paired bore {op.id} on {pid}.")
                faces.append(op.face)
            require(faces[0][0] == faces[1][0] and faces[0][1] != faces[1][1] and faces[1] == pin.face,
                    f"Paired bore directions do not oppose at {uid}.")
            pairs.append(dict(id=uid, piece=pin.piece, mate=pin.mate, faces=faces,
                              bores=[uid + "-a", uid + "-b"], at_mm=[round(v, 6) for v in pin.at]))
    require(len(pairs) == len(pins), "Unmatched dowel station.")
    return pairs


def _points(row, spans, axes):
    # Local UV measured from the minimum of the shared rectangle, not the
    # whole piece. The same station pattern can be used on repeated joints.
    if "points_mm" in row:
        points = row["points_mm"]
        require("count" not in row and isinstance(points, list) and 1 <= len(points) <= 16,
                "Use 1 to 16 contact points or a count, never both.")
        for pt in points:
            require(isinstance(pt, list) and len(pt) == 2, "Give [u, v] for each contact point.")
            yield [number(n, "Contact coordinate", 0) for n in pt]
        return
    count = row.get("count", 1)
    require(type(count) is int and 1 <= count <= 16, "Use 1 to 16 stations per contact.")
    longest = max(axes, key=spans.__getitem__)
    for i in range(count):
        yield [spans[k] * ((i + .5) / count if k == longest else .5) for k in axes]


def _path(a, b, radius, uid):
    return tuple(map(min, a, b)), tuple(map(max, a, b)), radius, uid


def _check_path(path, paths):
    """Exact centerline distances between axis-aligned segments, including orthogonal axes."""
    lo, hi, radius, uid = path
    for start, stop, other, name in paths:
        gap = [max(0, x - v, u - y) for x, y, u, v in zip(lo, hi, start, stop)]
        require(dist(gap, (0, 0, 0)) > radius + other + EPS,
                f"Fastener or bore paths {name} and {uid} intersect. Check the station positions.")
    paths.append(path)


def _bore(job, part, uid, face, at, diameter, depth, kind):
    uv = tuple(at[i] - part.origin[i] for i in range(3) if "xyz"[i] != face[0])
    op = Op(uid, part.id, face, uv, (diameter,), depth, kind)
    solids.local(part, op)
    job.operations.append(op)


def apply(job, rows, prices=None):
    """Validate native, per-contact rows. Never infer pilot sizes from nominal lumber."""
    require(isinstance(rows, list) and len(rows) <= MAX_STATIONS, "Use at most 200 wood connections.")
    if not rows:
        return
    by_id = {p.id: p for p in job.pieces}
    names, paths, glued = set(), [], set()
    station_ids = set(by_id) | {h.id for h in job.hardware} | {o.id for o in job.operations}
    for op in job.operations:
        if len(op.size) == 1 and op.piece in by_id:
            _, _, _, at, direction = solids.local(by_id[op.piece], op)
            tip = [c + d * op.depth for c, d in zip(at, direction)]
            paths.append(_path(at, tip, op.size[0] / 2, op.id))
    count = 0
    for row in rows:
        allowed = {"id", "kind", "piece", "mate", "face", "count", "points_mm", "basis", "unit_cost"}
        require(isinstance(row, dict) and row.keys() <= allowed | {k + "_mm" for k in SIZES},
                "Unknown wood connection fields.")
        for field in ("id", "piece", "mate"):
            require(isinstance(row.get(field), str), f"Give a connection {field}.")
            core.valid_name(row[field])
        name = row["id"]
        require(len(name) <= 50 and name not in names, "Use unique connection IDs up to 50 characters.")
        names.add(name)
        kind, basis = row.get("kind"), row.get("basis", "specified")
        require(kind in KINDS, "Choose a screw, wood-screw, deck-screw, nail, dowel or glue connection.")
        require(basis in ("specified", "proposed"), "Choose specified or proposed for the connection basis.")
        a, b = by_id.get(row["piece"]), by_id.get(row["mate"])
        require(a and b and a != b, f"{name} needs two different existing members.")
        contact = interface(a, b)
        require(contact, f"{a.id} and {b.id} need a shared face at {name}.")
        face, axis, lo, spans = contact
        require(row.get("face", face) == face, f"Enter {a.id} at {face} to reach {b.id} for {name}.")
        axes = [k for k in range(3) if k != axis]
        sign = 1 if face[1] == "-" else -1
        opposite = face[0] + ("+" if sign == 1 else "-")
        spec = dict(id=name, piece=a.id, mate=b.id, kind=kind, basis=basis, face=face)
        if kind == "glue":
            require(row.keys() <= {"id", "piece", "mate", "kind", "basis", "face"},
                    "Glue covers the contact area. Omit fastener dimensions and station counts.")
            key = frozenset((a.id, b.id))
            require(key not in glued, f"Duplicate glue joint at {name}.")
            glued.add(key)
            job.connections.append(dict(spec, count=0))
            continue
        for key in SIZES:
            if key + "_mm" in row:
                spec[key + "_mm"] = number(row[key + "_mm"], f"{name} {key}")
        length, diameter = spec.get("length_mm"), spec.get("diameter_mm")
        pilot, depth = spec.get("pilot_mm"), spec.get("pilot_depth_mm")
        require(bool(pilot) == bool(depth), f"Give both pilot diameter and total depth on {name}.")
        unknown = row.get("count") == "unknown"
        if unknown:
            require(kind != "dowel" and "points_mm" not in row and not pilot and "unit_cost" not in row,
                    "Count unknown is for screw or nail contacts without stations or drilling.")
        if kind == "dowel":
            require(length and diameter and not pilot, f"{name} needs dowel length and diameter, without a pilot.")
            require(length / 2 < min(a.size[axis], b.size[axis]) - EPS,
                    f"Centered dowel {name} would break through the stock.")
        else:
            if length:
                require(a.size[axis] + EPS < length < a.size[axis] + b.size[axis] - EPS,
                        f"{name} needs a length through {a.id} into {b.id} without breaking through "
                        f"({a.size[axis]:g} to {a.size[axis]+b.size[axis]:g} mm, exclusive).")
            if pilot:
                require(length and a.size[axis] + EPS < depth <= length and (not diameter or pilot <= diameter),
                        f"Check {name} pilot against the screw diameter, thickness and length.")
        if unknown:
            # Keep the named pair in the guide without inventing a purchase.
            job.connections.append(dict(spec, count=0, quantity_unknown=True))
            continue
        rate = number(row.get("unit_cost", (prices or {}).get(kind, 0)), "Fastener unit cost", 0, 100000)
        positions = list(_points(row, spans, axes))
        count += len(positions)
        require(count <= MAX_STATIONS, "Use at most 200 connection stations.")
        for index, pt in enumerate(positions, 1):
            uid = f"{name}-{index:02d}"
            require(uid not in station_ids, f"Duplicate station or part ID {uid}.")
            station_ids.add(uid)
            at = list(lo)
            radius = max(diameter or 0, pilot or 0) / 2
            for k, offset in zip(axes, pt):
                require(radius + EPS < offset < spans[k] - radius - EPS,
                        f"{uid} misses usable backing on {a.id} or {b.id}. Check contact offsets.")
                at[k] += offset
            if kind == "dowel":
                start, tip = list(at), list(at)
                start[axis] -= sign * length / 2
                tip[axis] += sign * length / 2
                _bore(job, a, uid + "-a", opposite, at, diameter, length / 2, "dowel-bore")
                _bore(job, b, uid + "-b", face, at, diameter, length / 2, "dowel-bore")
            else:
                at[axis] -= sign * a.size[axis]
                start, tip = list(at), list(at)
                tip[axis] += sign * (length or a.size[axis])
                if pilot:
                    _bore(job, a, uid + "-a", face, at, pilot, a.size[axis], "joint-pilot")
                    _bore(job, b, uid + "-b", face, at, pilot, depth - a.size[axis], "joint-pilot")
            _check_path(_path(start, tip, radius, uid), paths)
            job.hardware.append(Hardware(uid, kind, a.id, tuple(at), rate, length, b.id, face, diameter, basis))
        job.connections.append(dict(spec, count=len(positions)))
