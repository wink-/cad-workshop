"""Compose rectangular wood stock, check a dry run, then emit native explicit frames.

The wire format is data. Only numeric fields can use the wood engine's arithmetic
expressions. Python callers may use ordinary loops to generate the same data.
"""

from __future__ import annotations

import json
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from itertools import combinations
from math import dist, isfinite

from .. import core
from ..parts.catalog import require
from . import connections, params, requirements, stock_plan
from .types import Piece

MAX_PIECES = 100
MAX_PROGRAM_BYTES = 64 * 1024
DIMENSIONS = ("width_mm", "depth_mm", "height_mm")
EPS_MM = 1e-5  # numerical contact tolerance, never a machining allowance
REVIEW_NOTE = (
    "Check actual stock, joinery, fasteners, bracing and loads. "
    "Face contact alone does not establish a secure connection."
)
DRAWER_NOTE = (
    "Verify slide travel and fastening to the side supports. "
    "Check pull-bolt reach through the applied front and drawer box when fitting handles."
)
POCKET_NOTE = (
    "Pocket locations use nominal mid-thickness exits. Verify jig settings, actual screw length, "
    "penetration, grain and edge distances on scrap."
)


def _fields(row, allowed, label):
    require(isinstance(row, dict), f"{label} must be an object.")
    require(row.keys() <= allowed, f"Unknown {label} field. Use {', '.join(sorted(allowed))}.")


def _name(value, label):
    try:
        require(isinstance(value, str), "Expected a name.")
        core.valid_name(value)
    except ValueError:
        raise ValueError(f"Use a lowercase name with letters, numbers, _ or - for {label}.") from None
    return value


def _number(value, env, label):
    if isinstance(value, str) and value.startswith("="):
        value = params._eval_expr(value[1:].strip(), env)
    require(type(value) in (float, int) and isfinite(value), f"{label} must be a number or =formula.")
    return float(value)


def _face(ref, pieces, axis, label):
    require(isinstance(ref, str), f"Use a part ID and a face such as post-01.x+ for {label}.")
    name, _, side = ref.rpartition(".")
    require(side in ("x-", "x+", "y-", "y+", "z-", "z+"), f"Unknown face for {label}.")
    name = _name(name, "face reference")
    require(name in pieces, f"Place {name} before referring to it in {label}. Use the expanded ID for a copy.")
    require("xyz"[axis] == side[0], f"Use a face on the {'XYZ'[axis]} axis for {label}.")
    p = pieces[name]
    return p.origin[axis] + (p.size[axis] if side[1] == "+" else 0)


def _length(value, env, scale, label, pieces, axis):
    """Resolve a vector entry in mm. Only earlier fixed members can be referenced."""
    if pieces is None or not isinstance(value, dict):
        return _number(value, env, label) * scale
    _fields(value, {"face", "between", "along", "fraction", "offset"}, "face reference")
    require(len(value.keys() & {"face", "between", "along"}) == 1,
            f"Choose face, between or along for {label}.")
    require(("along" in value) == ("fraction" in value), f"Use along and fraction together for {label}.")
    adjustment = _number(value.get("offset", 0), env, label) * scale
    if "face" in value:
        return _face(value["face"], pieces, axis, label) + adjustment
    pair = value.get("along", value.get("between"))
    require(isinstance(pair, (list, tuple)) and len(pair) == 2, f"Give two faces for {label}.")
    start, stop = (_face(ref, pieces, axis, label) for ref in pair)
    require(stop > start, f"Order faces from low to high for {label}.")
    if "along" in value:
        fraction = _number(value["fraction"], env, f"{label} fraction")
        require(0 <= fraction <= 1, f"Use a fraction from 0 to 1 for {label}.")
        return start + (stop - start) * fraction + adjustment
    return stop - start + adjustment


def _vector(values, env, scale, label, *, length=3, low=0.001, pieces=None, axis=None):
    require(isinstance(values, (list, tuple)) and len(values) == length,
            f"Give {length} values for {label}.")
    v = tuple(round(_length(x, env, scale, label, pieces, i if axis is None else axis), 6)
              for i, x in enumerate(values))
    require(all(low <= x <= 10000 for x in v), f"{label} must be within {low:g} to 10000 mm.")
    return v


def _count(value, env, label):
    n = _number(value, env, label)
    require(n.is_integer() and 1 <= n <= MAX_PIECES, f"{label} must be an integer from 1 to {MAX_PIECES}.")
    return int(n)


def _part(row, env, scale, stock, material, pieces):
    _fields(row, {"id", "at", "size", "stock", "length", "axes", "kind", "material", "grain",
                  "role", "count", "step", "end"}, "part")
    name = _name(row.get("id"), "part ID")
    kind = row.get("kind", "board")
    require(kind in ("board", "panel"), f"{name} must be a board or panel.")
    mat = _name(row.get("material", material), f"{name} material")
    role = _name(row.get("role", kind), f"{name} role")
    require(len(role) <= 40, f"{name} role is too long.")
    grain = row.get("grain", "width")
    require(grain in ("width", "height", "none"), f"Invalid grain for {name}.")
    at = _vector(row.get("at"), env, scale, f"{name} origin", low=0, pieces=pieces)
    axes = row.get("axes")
    if axes is not None:
        require(isinstance(axes, str) and sorted(axes) == list("xyz"),
                f"{name} axes must be a permutation of xyz.")
        axes = tuple("xyz".index(c) for c in axes)
    if "stock" in row or "length" in row:
        key = _name(row.get("stock"), f"{name} stock")
        require(key in stock, f"Define the cross-section of stock '{key}' before placing {name}.")
        require("size" not in row and kind == "board" and axes is not None,
                f"Use stock, length and axes together for {name}, or just size.")
        length, = _vector([row.get("length")], env, scale, f"{name} length",
                          length=1, pieces=pieces, axis=axes[0])
        local = (length, *stock[key])
        size = tuple(local[axes.index(i)] for i in range(3))
    else:
        size = _vector(row.get("size"), env, scale, f"{name} size", pieces=pieces)
    if axes is None:
        if kind == "board":
            thin, wide, long = sorted(range(3), key=size.__getitem__)
            axes = (long, thin, wide)
        else:
            normal = min(range(3), key=lambda i: (size[i], i != 2))
            axes = ((1, 2, 0), (0, 2, 1), (0, 1, 2))[normal]

    count = _count(row.get("count", 1), env, f"{name} count")
    spacing = row.keys() & {"step", "end"}
    require(len(spacing) == (count > 1),
            f"For repeated {name} use count and exactly one of step or end (last origin).")
    step = (0, 0, 0)
    if "step" in row:
        step = _vector(row["step"], env, scale, f"{name} step", low=-10000, pieces=pieces)
    elif "end" in row:
        end = _vector(row["end"], env, scale, f"{name} last origin", low=0, pieces=pieces)
        step = tuple((b - a) / (count - 1) for a, b in zip(at, end))
    for i in range(count):
        pid = name if count == 1 else _name(f"{name}-{i+1:02d}", "repeated part ID")
        origin = tuple(round(a + i * d, 6) for a, d in zip(at, step))
        require(all(0 <= v <= 10000 for v in origin), f"{pid} lies outside the work area.")
        yield Piece(pid, origin, size, mat, "board" if kind == "board" else "sheet", axes, grain, role)


def _connections(pieces, issues):
    """Only a shared face joins a group. Edge or point contact is insufficient."""
    links = {p.id: set() for p in pieces}
    for a, b in combinations(pieces, 2):
        overlap = [min(x + w, y + d) - max(x, y)
                   for x, w, y, d in zip(a.origin, a.size, b.origin, b.size)]
        if min(overlap) < -EPS_MM:
            continue
        if min(overlap) > EPS_MM:
            if len(issues) < 12:
                axis = "XYZ"[overlap.index(min(overlap))]
                issues.append(f"{a.id} overlaps {b.id} by {min(overlap):g} mm on {axis}.")
        elif sum(s > EPS_MM for s in overlap) == 2:
            links[a.id].add(b.id)
            links[b.id].add(a.id)
    groups = connections.groups(links)
    if len(groups) > 1 and not issues:
        others = ", ".join(g[0] for g in groups[1:7])
        issues.append(f"{len(groups)} disconnected groups. Check face contact at {others}.")
        # A separated parallel face pair is usually an incorrect offset. Report the
        # shortest such gap without assuming which board or measurement may move.
        main = set(groups[0])
        nearest = None
        for a in pieces:
            if a.id not in main:
                continue
            for b in pieces:
                if b.id in main:
                    continue
                spans = [min(x + w, y + d) - max(x, y)
                         for x, w, y, d in zip(a.origin, a.size, b.origin, b.size)]
                if sum(v > EPS_MM for v in spans) == 2 and min(spans) < -EPS_MM:
                    gap = (-min(spans), a.id, b.id, "XYZ"[spans.index(min(spans))])
                    if nearest is None or gap < nearest:
                        nearest = gap
        if nearest:
            gap, a, b, axis = nearest
            issues.append(f"Nearest faces of {a} and {b} are {gap:g} mm apart on {axis}.")
    return sum(map(len, links.values())) // 2


def _drawer_stacks(raw, env, scale, material, size, fixed, issues):
    """Ask the native drawer generator for its actual fronts, boxes and slide stations."""
    from . import parse

    require(isinstance(raw, list) and len(raw) <= 16, "Use at most 16 drawer openings.")
    stacks = []
    names = set()
    supports = {p.id: p for p in fixed}
    total = len(fixed)
    for row in raw:
        lengths = {"slide_length", "front_thickness", "box_thickness", "reveal",
                   "slide_clearance", "side_inset"}
        _fields(row, lengths | {"id", "at", "size", "count", "front_material", "box_material",
                               "handles"}, "drawer")
        name = _name(row.get("id"), "drawer ID")
        require(name not in names, f"Duplicate drawer ID {name}.")
        names.add(name)
        require(len(name) <= 42, "Use up to 42 characters for a drawer ID.")
        origin = _vector(row.get("at"), env, scale, f"{name} origin", low=0, pieces=supports)
        opening = _vector(row.get("size"), env, scale, f"{name} opening", pieces=supports)
        require(all(a + d <= w + EPS_MM for a, d, w in zip(origin, opening, size)),
                f"Drawer opening {name} extends outside the frame.")
        count = _count(row.get("count", 1), env, f"{name} count")
        total += count * 6
        require(total <= MAX_PIECES, "Use at most 100 pieces including six panels per drawer.")
        # Specify all unit-sensitive defaults so changing display units cannot change the fit.
        stack = dict(id=name, origin_mm=list(origin), size_mm=list(opening), count=count,
                     front_material=_name(row.get("front_material", material), "drawer face material"),
                     box_material=_name(row.get("box_material", "plywood"), "drawer box material"),
                     front_thickness_mm=19.05 if scale != 1 else 18,
                     box_thickness_mm=12.7 if scale != 1 else 12,
                     reveal_mm=3.175 if scale != 1 else 2,
                     front_gap_mm=0.79375 if scale != 1 else 1,
                     include_handles=row.get("handles", True))
        for key in sorted(lengths & row.keys()):
            stack[key + "_mm"] = round(_number(row[key], env, f"{name} {key}") * scale, 6)
        require(stack.get("slide_clearance_mm", 12.7) >= 10,
                f"Allow at least 10 mm per side for the illustrated slides on {name}.")
        stacks.append(stack)
    if not stacks:
        return [], ()
    job = parse(dict(kind="wood", family="workshop", frame="explicit", units="mm", name="drawer-check",
                     material=material, currency="USD", thickness_mm=18, drawer_stacks=stacks,
                     **dict(zip(DIMENSIONS, size))))
    ids = {p.id for p in fixed}
    require(not any(p.id in ids for p in (*job.pieces, *job.hardware)), "Duplicate drawer or frame ID.")
    by_stack = {st["id"]: st for st in stacks}
    for h in job.hardware:
        if h.kind != "slide":
            continue
        x, y, z = h.at
        left = h.id.endswith("-slide-l")
        stack = by_stack[h.id.rsplit("-", 3)[0]]
        # The slide centerline must be backed for its modeled length.
        host = next((p for p in fixed if
                     abs(x - (p.origin[0] + (p.size[0] if left else 0))) <= EPS_MM
                     and p.origin[1] <= y - h.length_mm / 2 + EPS_MM
                     and p.origin[1] + p.size[1] >= y + h.length_mm / 2 - EPS_MM
                     and p.origin[2] <= z <= p.origin[2] + p.size[2]), None)
        key = "slide_piece_left" if left else "slide_piece_right"
        if host is None:
            issues.append(f"{h.id} needs continuous side backing at X={x:g} mm, Z={z:g} mm.")
        elif stack.setdefault(key, host.id) != host.id:
            issues.append(f"Use separate drawer openings for different slide supports on {stack['id']}.")
    # Test each box and its own face together over the same straight travel
    # used by Try it. Other drawers stay closed. Fitting travel remains illustrative.
    moving = {p.id: p for p in job.pieces}
    def drawer_stem(p):
        return p.id.rsplit("-", 2 if p.id.endswith(("-fb-front", "-fb-back")) else 1)[0]

    for p in job.pieces:
        stem = drawer_stem(p)
        bottom = moving[stem + "-bottom"]
        for obstacle in (*fixed, *job.pieces):
            if obstacle.id in moving and drawer_stem(obstacle) == stem:
                continue
            if all(min(a + w, b + d) - max(a - (bottom.size[1] if i == 1 else 0), b) > EPS_MM
                   for i, (a, w, b, d) in enumerate(zip(p.origin, p.size, obstacle.origin, obstacle.size))):
                issues.append(f"{p.id} intersects {obstacle.id} in the closed position or during opening.")
                break
    return stacks, tuple(job.pieces)


def _joint_rows(raw, env, scale, groups, fixed):
    """Expand two repeat groups across their actual shared faces, never a blind Cartesian grid."""
    require(isinstance(raw, list) and len(raw) <= 100, "Use at most 100 joint groups.")
    ids = {p.id: p for p in fixed}
    rows = []
    names = set()

    def members(key):
        _name(key, "joint member")
        if key in groups:
            require(key not in ids or len(groups[key]) == 1, f"Ambiguous joint group {key}.")
            return groups[key]
        require(key in ids, f"Unknown joint member {key}. Name a fixed board, panel or repeat group.")
        return [ids[key]]

    for row in raw:
        _fields(row, {"id", "piece", "mate", "kind", "face", "count", "points", "basis", "expect",
                      *connections.SIZES}, "joint")
        name = _name(row.get("id"), "joint ID")
        require(name not in names and len(name) <= 46, "Use unique joint group IDs up to 46 characters.")
        names.add(name)
        owners, mates = members(row.get("piece")), members(row.get("mate"))
        require(not {p.id for p in owners} & {p.id for p in mates},
                f"Choose distinct piece and mate groups for {name}.")
        pairs = [(a, b) for a in owners for b in mates if connections.interface(a, b)]
        require(pairs and len({a.id for a, _ in pairs}) == len(owners)
                and len({b.id for _, b in pairs}) == len(mates),
                f"Every member in {name} needs shared face contact. Name individual IDs for a subset.")
        require(len(rows) + len(pairs) <= connections.MAX_STATIONS, "Use at most 200 wood connections.")
        spec = {k: row[k] for k in ("kind", "face", "basis") if k in row}
        if row.get("count") == "unknown":
            require("expect" not in row, "Omit expect when the fastener quantity is unknown.")
            spec["count"] = "unknown"
        elif "count" in row:
            spec["count"] = _count(row["count"], env, "Fastener count per contact")
        if "points" in row:
            values = row["points"]
            require(isinstance(values, (list, tuple)) and 1 <= len(values) <= 16,
                    "Give 1 to 16 [u,v] points per contact.")
            spec["points_mm"] = [list(_vector(pt, env, scale, "Joint offset", length=2)) for pt in values]
        for key in connections.SIZES:
            if key in row:
                spec[key + "_mm"] = round(_number(row[key], env, name + " " + key) * scale, 6)
        if "expect" in row:
            total = row["expect"]
            actual = len(pairs) * spec.get("count", len(spec.get("points_mm", [1])))
            require(type(total) is int and total == actual,
                    f"{name} expects the stated total to match {actual} station(s) across {len(pairs)} contacts.")
        for i, (a, b) in enumerate(pairs, 1):
            uid = name if len(pairs) == 1 else f"{name}-{i:02d}"
            rows.append(dict(spec, id=uid, piece=a.id, mate=b.id))
    return rows


def _profiles(rows, groups, fixed, env, scale):
    require(isinstance(rows, list) and len(rows) <= 64, "Use up to 64 edge profile groups.")
    pieces = {p.id: p for p in fixed}
    result, names = [], set()
    for row in rows:
        _fields(row, {"id", "piece", "face", "edges", "kind", "size", "radius", "depth"}, "edge profile")
        key = _name(row.get("piece"), "edge profile member")
        target = groups.get(key) or ([pieces[key]] if key in pieces else [])
        require(target and not (key in pieces and len(target) > 1), f"Use an unambiguous board ID for {key}.")
        name = _name(row.get("id"), "edge profile ID")
        spec = {k: row[k] for k in ("kind", "face", "edges") if k in row}
        for k in ("size", "radius", "depth"):
            if k in row:
                spec[k + "_mm"] = round(_number(row[k], env, name + " " + k) * scale, 6)
        for n, p in enumerate(target, 1):
            uid = name if len(target) == 1 else _name(f"{name}-{n:02d}", "expanded edge profile")
            require(uid not in names, f"Duplicate edge profile {uid}.")
            names.add(uid)
            result.append(dict(id=uid, piece=p.id, **spec))
            require(len(result) <= 64, "Use at most 64 expanded edge profiles.")
    return result


def _joinery(raw, env, scale, material, size, fixed, stacks, issues, joints, profiles):
    """Use the native engine to test requested drilling and receiving stock."""
    from . import parse

    require(isinstance(raw, list) and len(raw) <= 100, "Use up to 100 pocket-hole groups.")
    if not raw and not joints and not profiles:
        return [], []
    ids = {p.id for p in fixed}
    names = set()
    holes = []
    total = 0
    for row in raw:
        _fields(row, {"id", "piece", "mate", "face", "edge", "offsets", "count", "setback"}, "pocket")
        name = _name(row.get("id"), "pocket group")
        require(len(name) <= 50 and name not in names, "Give each pocket group a unique ID up to 50 characters.")
        names.add(name)
        piece = _name(row.get("piece"), "drilled piece")
        mate = _name(row.get("mate"), "receiving piece")
        require(piece in ids and mate in ids, f"Pocket {name} needs two named fixed pieces.")
        item = dict(id=name, piece=piece, mate=mate)
        for key in ("face", "edge"):
            require(row.get(key) in ("x-", "x+", "y-", "y+", "z-", "z+"), f"Choose a {key} for pocket {name}.")
            item[key] = row[key]
        require(("offsets" in row) != ("count" in row), f"Give offsets or a count for pocket {name}.")
        if "offsets" in row:
            values = row["offsets"]
            require(isinstance(values, (list, tuple)) and 1 <= len(values) <= 16,
                    f"Give 1 to 16 offsets for pocket {name}.")
            item["offsets_mm"] = list(_vector(values, env, scale, f"{name} offsets", length=len(values)))
            total += len(values)
        else:
            item["count"] = _count(row["count"], env, f"{name} count")
            total += item["count"]
        require(total <= 100, "Use up to 100 pocket holes per program.")
        if "setback" in row:
            item["setback_mm"] = round(_number(row["setback"], env, "setback") * scale, 6)
        holes.append(item)
    native = dict(kind="wood", family="workshop", frame="explicit", units="mm", name="pocket-check",
                  material=material, currency="USD", thickness_mm=18, drawer_stacks=stacks,
                  pocket_holes=holes, connections=joints, edge_profiles=profiles, extra_boards=[], extra_panels=[],
                  **dict(zip(DIMENSIONS, size)))
    for p in fixed:
        native["extra_boards" if p.stock == "board" else "extra_panels"].append(
            dict(id=p.id, material=p.material, role=p.role, axes=list(p.axes), grain=p.grain,
                 origin_mm=list(p.origin), size_mm=list(p.size)))
    job = parse(native)
    drills = [op for op in job.operations if op.kind == "pocket-hole"]
    require(len(drills) == total, "The native operation count differs from the requested pocket count.")
    for a, b in combinations(drills, 2):
        if a.piece == b.piece and a.face == b.face and dist(a.uv, b.uv) < (a.size[0] + b.size[0]) / 2 - EPS_MM:
            issues.append(f"Pocket entries {a.id} and {b.id} overlap on {a.piece}.")
            if len(issues) >= 12:
                break
    return holes, job.connections


def _gaps(rows, pieces, scale, issues):
    """Check cut-independent clearances. Photo ratios can flag a discrepancy, never resize stock."""
    require(isinstance(rows, list) and len(rows) <= 100, "Use at most 100 gap checks.")
    by_id = {p.id: p for p in pieces}
    checks = []
    names = set()
    for i, row in enumerate(rows, 1):
        _fields(row, {"id", "between", "size", "relative_to", "fraction"}, "gap")
        name = _name(row.get("id", f"gap-{i:02d}"), "gap ID")
        require(name not in names, f"Duplicate gap ID {name}.")
        names.add(name)
        pair = row.get("between")
        require(isinstance(pair, (list, tuple)) and len(pair) == 2 and isinstance(pair[0], str)
                and pair[0][-2:-1] in ("x", "y", "z"), "Give two faces for a gap.")
        axis = "xyz".index(pair[0][-2])
        start, stop = (_face(ref, by_id, axis, "gap") for ref in pair)
        label = f"Gap from {pair[0]} to {pair[1]}"
        actual = round(stop - start, 6)
        require(actual >= -EPS_MM, f"{label} is negative. Check the face order.")
        result = dict(id=name, between=list(pair), actual_mm=actual)
        if "size" in row:
            require("relative_to" not in row and "fraction" not in row,
                    "Use a measured gap size or a visual fraction, never both.")
            goal = _number(row["size"], {}, label) * scale
            require(0 <= goal <= 10000, "Use a nonnegative gap up to 10000 mm.")
            result.update(target_mm=round(goal, 6), estimated=False)
            if abs(goal - actual) > EPS_MM:
                issues.append(f"{label} must be {goal:g} mm. Found {actual:g} mm.")
        else:
            ref = _name(row.get("relative_to"), "proportion reference")
            require(ref in by_id, f"Unknown reference member {ref}.")
            span = by_id[ref].size[axis]
            ratio = _number(row.get("fraction"), {}, "reference fraction")
            require(0 <= ratio <= 1, "Use a reference fraction from 0 to 1.")
            result.update(estimated=True, reference=ref, target_fraction=ratio,
                          actual_fraction=round(actual / span, 6), target_mm=round(ratio * span, 6))
            # A two-percentage-point screen only triggers review, never a fit verdict.
            if abs(ratio - actual / span) > .02 + 1e-6:
                result["warning"] = (f"{label} is {actual/span:.1%} of {ref} on {'XYZ'[axis]}. "
                                     f"The view suggests {ratio:.1%}. Check perspective and fixed cuts.")
        checks.append(result)
    return checks


def _cuts(pieces, rows, scale, issues):
    def key(size):
        return tuple(sorted((round(n, 4) for n in size), reverse=True))

    actual = Counter(key(p.size) for p in pieces)
    if rows is not None:
        require(isinstance(rows, list) and 1 <= len(rows) <= MAX_PIECES, "Give a complete cut list.")
        expected, specified = Counter(), Counter()
        for row in rows:
            _fields(row, {"qty", "size", "material"}, "cut")
            # Evidence stays independent of geometry. Constant fractions are
            # fine, but revising a layout parameter cannot change a source cut.
            size = _vector(row.get("size"), {}, scale, "cut size")
            qty = _count(row.get("qty"), {}, "Cut quantity")
            expected[key(size)] += qty
            if "material" in row:
                specified[key(size), _name(row["material"], "cut material")] += qty
        present = Counter((key(p.size), p.material) for p in pieces)
        for (dims, mat), qty in (specified - present).items():
            issues.append(f"Cut list is missing {qty} {mat} blank(s) at {' × '.join(f'{v:g}' for v in dims)} mm.")
        for dims in sorted(actual.keys() | expected.keys()):
            if expected[dims] != actual[dims]:
                text = " × ".join(f"{d:g}" for d in dims)
                issues.append(f"Cut list expects {expected[dims]} of {text} mm. Found {actual[dims]}.")
    return [{"qty": qty, "size_mm": list(size)} for size, qty in sorted(actual.items(), reverse=True)]


def stock_rows(pieces):
    """Keep instance IDs for selection. Equal blanks can still need different machining."""
    groups = {}
    for p in pieces:
        dims = tuple(p.size[i] for i in p.axes)
        if p.stock == "board":
            dims = (dims[0], max(dims[1:]), min(dims[1:]))
        key = (p.role, p.material, p.stock, dims, p.grain)
        groups.setdefault(key, []).append(p.id)
    return [{"qty": len(ids), "role": role, "material": material, "stock": stock,
             "size_mm": list(dims), "grain": grain, "ids": ids}
            for (role, material, stock, dims, grain), ids in groups.items()]


def hardware_rows(hardware):
    groups = {}
    for item in hardware:
        groups.setdefault((item.kind, item.length_mm, item.diameter_mm, item.basis), []).append(item)
    return [{"qty": len(items), "role": kind, "length_mm": length, "ids": [h.id for h in items],
             "mounts": list(dict.fromkeys(h.piece for h in items if h.piece)),
             **({"mates": list(dict.fromkeys(h.mate for h in items)), "basis": basis,
                 "diameter_mm": diameter} if basis else {})}
            for (kind, length, diameter, basis), items in groups.items()]


@dataclass(frozen=True)
class Layout:
    pieces: tuple[Piece, ...]
    size_mm: tuple[float, ...]
    contacts: int
    cuts: list[dict]
    issues: list[str]
    fixed: tuple[Piece, ...]
    drawers: list[dict]
    pockets: list[dict]
    purchase: dict
    gaps: list[dict]
    joints: list[dict]
    connections: list[dict]
    requirements: dict
    levels: list[dict]
    missing_ends: list[dict]
    profiles: list[dict]

    @property
    def warnings(self):
        notes = [REVIEW_NOTE]
        notes.extend(row["warning"] for row in self.gaps if "warning" in row)
        if self.drawers:
            notes.append(DRAWER_NOTE)
        if self.pockets:
            notes.append(POCKET_NOTE)
        if self.missing_ends:
            notes.append(f"{len(self.missing_ends)} bearing ends have no named attachment. "
                         + connections.end_message(self.missing_ends[0]))
        if self.connections:
            if any(r["basis"] == "proposed" for r in self.connections):
                notes.append("Proposed connections need confirmation against the plan.")
            pending = sum(bool(r.get("quantity_unknown")) for r in self.connections)
            if pending:
                notes.append(f"{pending} connections need fastener counts. They are excluded from the purchase total.")
            if any(r["kind"] != "glue" and not r.get("length_mm") for r in self.connections):
                notes.append("Fastener length unspecified. Confirm engagement before purchasing or drilling.")
        if self.connections or self.pockets:
            groups = connections.joint_groups((p.id for p in self.fixed), (*self.connections, *self.pockets))
            remaining = [group[0] for group in groups if len(group) == 1]
            if remaining:
                notes.append(f"{len(remaining)} pieces have no specified connection, including {', '.join(remaining[:4])}.")
            sets = len(groups) - len(remaining)
            if sets > 1:
                notes.append(f"The joint schedule leaves {sets} separate subassemblies. Check how they connect.")
        return notes

    def report(self, *, include_parts=False):
        result = {
            "ok": not self.issues,
            "piece_count": len(self.pieces),
            "drawer_count": sum(row["count"] for row in self.drawers),
            "pocket_count": sum(row.get("count") or len(row["offsets_mm"]) for row in self.pockets),
            "size_mm": list(self.size_mm),
            "face_contacts": self.contacts,
            "cuts": self.cuts,
            "gaps": self.gaps,
            "levels": self.levels,
            "edge_profile_count": len(self.profiles),
            "missing_ends": self.missing_ends,
            "unconfirmed_joints": [r["id"] for r in self.connections if connections.needs_review(r)],
            "joints": self.connections,
            "fastener_count": sum(r["count"] for r in self.connections),
            "unquantified_connections": sum(bool(r.get("quantity_unknown")) for r in self.connections),
            **self.purchase,
            "issues": self.issues[:12],
            "review": " ".join(self.warnings),
        }
        if include_parts:
            result["parts"] = [
                dict(id=p.id, role=p.role, stock=p.stock, material=p.material,
                     min_mm=list(p.origin), max_mm=[round(v + d, 6) for v, d in zip(p.origin, p.size)],
                     size_mm=list(p.size), axes="".join("xyz"[i] for i in p.axes), grain=p.grain)
                for p in self.pieces
            ]
        return result

    def checked(self):
        if self.issues:
            raise ValueError(" ".join(self.issues[:3]))
        return self


def _resolve(program, material):
    _fields(program, {"units", "params", "stock", "parts", "cuts", "drawers", "pockets",
                      "board_lengths", "board_rules", "gaps", "levels", "joints", "edge_profiles"}, "wood_program")
    try:
        encoded = json.dumps(program, allow_nan=False, separators=(",", ":"))
    except (ValueError, TypeError):
        raise ValueError("Use JSON data with finite numbers for the wood program.") from None
    require(len(encoded) <= MAX_PROGRAM_BYTES, "Wood program exceeds 64 KiB.")
    require("cuts" not in program or isinstance(program["cuts"], list), "Give a complete cut list.")
    units = program.get("units")
    require(units in ("mm", "in"), "Declare wood_program units as mm or in.")
    scale = params.INCH_MM if units == "in" else 1.0
    _name(material, "default material")
    env = params.resolve_params(program.get("params", {}))
    stock = program.get("stock", {})
    require(isinstance(stock, dict) and len(stock) <= MAX_PIECES, "Give up to 100 stock sections.")
    stock = {_name(k, "stock name"): _vector(v, env, scale, "stock section", length=2)
             for k, v in stock.items()}
    rows = program.get("parts")
    require(isinstance(rows, list) and 1 <= len(rows) <= MAX_PIECES, "Give 1 to 100 wood_program parts.")
    pieces, groups = {}, {}
    for row in rows:
        for p in _part(row, env, scale, stock, material, pieces):
            require(p.id not in pieces, f"Duplicate piece ID {p.id}.")
            require(len(pieces) < MAX_PIECES, "Use at most 100 pieces after repeats.")
            pieces[p.id] = p
            groups.setdefault(row["id"], []).append(p)
    pieces = tuple(pieces.values())
    issues = []
    size = tuple(round(max(p.origin[k] + p.size[k] for p in pieces), 6) for k in range(3))
    for k, span in enumerate(size):
        if min(p.origin[k] for p in pieces) > EPS_MM:
            issues.append(f"Place the assembly minimum at {'XYZ'[k]} = 0.")
        if not 25 <= span <= 10000:
            issues.append(f"Overall {DIMENSIONS[k][:-3]} must be between 25 and 10000 mm.")
    contacts = _connections(pieces, issues)
    fixed = pieces
    drawers, moving = _drawer_stacks(program.get("drawers", []), env, scale, material, size, fixed, issues)
    joints = _joint_rows(program.get("joints", []), env, scale, groups, fixed)
    profiles = _profiles(program.get("edge_profiles", []), groups, fixed, env, scale)
    pockets, fitted = _joinery(program.get("pockets", []), env, scale, material, size, fixed, drawers, issues, joints,
                              profiles)
    pieces += moving
    cuts = _cuts(pieces, program.get("cuts"), scale, issues)
    purchase = stock_plan.read(program, scale=scale)
    stock_plan.check_pieces(purchase, pieces)
    gaps = _gaps(program.get("gaps", []), fixed, scale, issues)
    targets = requirements.level_targets(program.get("levels"), fixed, scale)
    levels = requirements.measure_levels(targets, fixed, issues)
    retained = requirements.from_program(program, scale, gaps, targets, joints, pockets, pieces)
    missing = connections.missing_ends(fixed, (*fitted, *pockets))
    # A direct joint schedule must cover both ends of a spanning member.
    # Pocket-only machining studies and bare geometry remain reviewable as
    # incomplete drafts and carry the same named missing-end diagnostics.
    if joints:
        issues.extend(connections.end_message(r) for r in missing if r["other_end_attached"])
    return Layout(pieces, size, contacts, cuts, issues, fixed, drawers, pockets, purchase, gaps, joints, fitted,
                  retained, levels, missing, profiles)


def resolve(program, material="wood"):
    """Expand a bounded program. Use .report() for feedback or .checked() before exporting."""
    try:
        return _resolve(program, material)
    except (ArithmeticError, RecursionError) as exc:
        raise ValueError("Use finite stock dimensions and short wood formulas.") from exc


def check(program, material="wood", *, include_parts=False, appearance=None, board_trim_mm=None):
    """Read-only agent tool. It never writes files, starts a renderer or calls a model."""
    try:
        layout = resolve(program, material)
        report = layout.report(include_parts=include_parts)
        if layout.purchase or board_trim_mm is not None:
            from ..cutting import default_options

            defaults = default_options("wood", program["units"])
            if board_trim_mm is None:
                board_trim_mm = defaults["trim_mm"]
            try:
                stock_plan.check_pieces(layout.purchase, layout.pieces, board_trim_mm=board_trim_mm)
            except ValueError as exc:
                report["ok"] = False
                report["issues"].append(str(exc))
            if type(board_trim_mm) in (int, float) and 0 <= board_trim_mm <= 100000:
                report["board_trim_mm"] = board_trim_mm
                report["default_kerf_mm"] = defaults["kerf_mm"]
                lengths = set(layout.purchase.get("board_lengths_mm", ()))
                for rule in layout.purchase.get("board_rules", []):
                    lengths.update(rule["lengths_mm"])
                report["board_capacity"] = [dict(raw_mm=v, usable_mm=max(0, round(v - 2 * board_trim_mm, 5)))
                                            for v in sorted(lengths)]
        if appearance is not None:
            from .appearance import check_targets, normalize_appearance, resolve_piece_finish

            app = normalize_appearance(appearance)
            check_targets(layout.pieces, app)
            if include_parts:
                for row, p in zip(report["parts"], layout.pieces):
                    row.update(resolve_piece_finish(p, app))
        return report
    except ValueError as exc:
        return {"ok": False, "issues": [str(exc)[:400]]}


class WoodProgram:
    """Local Python interface to the same program accepted by Studio."""

    def __init__(self, *, units, material="wood", params=None, appearance=None):
        self.material = material
        self.appearance = deepcopy(appearance) if appearance is not None else {}
        self.data = {"units": units, "params": dict(params or {}), "stock": {}, "parts": []}

    def stock(self, name, face, depth):
        require(name not in self.data["stock"], f"Stock {name} already exists.")
        self.data["stock"][name] = [face, depth]
        return self

    def board_lengths(self, *lengths, section=None):
        """Constrain purchases globally or for one actual section in program units."""
        if section is None:
            self.data["board_lengths"] = list(lengths)
        else:
            self.data.setdefault("board_rules", []).append(dict(section=list(section), lengths=list(lengths)))
        return self

    @staticmethod
    def face(ref, offset=0):
        """A live reference to a minimum (-) or maximum (+) face in program units."""
        return {"face": ref, "offset": offset}

    @staticmethod
    def between(start, stop, offset=0):
        """Span from the lower to the higher parallel face, plus an optional allowance."""
        return {"between": [start, stop], "offset": offset}

    @staticmethod
    def along(start, stop, fraction, offset=0):
        """Interpolate between two faces, then add a signed offset."""
        return {"along": [start, stop], "fraction": fraction, "offset": offset}

    def gap(self, start, stop, size=None, **options):
        if size is not None:
            options["size"] = size
        self.data.setdefault("gaps", []).append({"between": [start, stop], **options})
        return self

    def levels(self, role, count, **options):
        """Check distinct horizontal top planes and optional per_level and min_clearance."""
        self.data.setdefault("levels", []).append(dict(role=role, count=count, **options))
        return self

    def board(self, name, at, size=None, **options):
        if size is not None:
            options["size"] = list(size)
        for key in ("step", "end"):
            if key in options:
                options[key] = list(options[key])
        self.data["parts"].append({"id": name, "at": list(at), **options})
        return self

    def panel(self, name, at, size, **options):
        return self.board(name, at, size, kind="panel", **options)

    def drawer(self, name, at, size, **options):
        self.data.setdefault("drawers", []).append(
            {"id": name, "at": list(at), "size": list(size), **options})
        return self

    def pocket(self, name, piece, mate, *, face, edge, **options):
        """Describe a native pocket group with an explicit receiving part."""
        self.data.setdefault("pockets", []).append(dict(
            id=name, piece=piece, mate=mate, face=face, edge=edge, **options))
        return self

    def joint(self, name, piece, mate, *, kind, **options):
        """Connect the shared faces of two fixed parts or repeated groups."""
        self.data.setdefault("joints", []).append(dict(id=name, piece=piece, mate=mate, kind=kind, **options))
        return self

    def edge_profile(self, name, piece, *, kind, **options):
        """Route a named part or all copies of a fixed group in program units."""
        self.data.setdefault("edge_profiles", []).append(dict(id=name, piece=piece, kind=kind, **options))
        return self

    def material_finish(self, material, **options):
        """Set color, finish and/or sheen for a material in the portable document."""
        self.appearance.setdefault("materials", {})[material] = options
        return self

    def part_finish(self, piece, **options):
        """Override individual attributes on an expanded part ID."""
        self.appearance.setdefault("parts", {})[piece] = options
        return self

    def expect(self, qty, size, *, material=None):
        row = {"qty": qty, "size": list(size)}
        if material is not None:
            row["material"] = material
        self.data.setdefault("cuts", []).append(row)
        return self

    def check(self, *, include_parts=False, board_trim_mm=None):
        return check(self.data, self.material, include_parts=include_parts, appearance=self.appearance,
                     board_trim_mm=board_trim_mm)

    def spec(self, title=None):
        from ..intelligence.designer import normalize_spec

        return normalize_spec({"kind": "wood", "title": title, "material": self.material, "appearance": self.appearance,
                               "units": self.data["units"], "wood_program": deepcopy(self.data)})

    def document(self, title=None):
        """Portable .wood.json content, without reference images or project identity."""
        spec = self.spec(title)
        keys = ("kind", "title", "units", "material", "appearance", "wood_program")
        return {k: spec[k] for k in keys}

    def toml(self, name):
        from ..intelligence.designer import compile_for_wood

        return compile_for_wood(name, self.spec(), units=self.data["units"])

    def preview(self):
        from ..intelligence.designer import preview_spec

        return preview_spec(self.spec())

    def preview_project(self, name, *, write=None):
        """Stage real solids, requirements and cut plans without modifying the project."""
        from .workflow import run

        return run(name, self.document(), write=write)

    def save_project(self, name, preview_sha256):
        """Publish the checked master and outputs only if the preview still matches."""
        from .workflow import run

        require(isinstance(preview_sha256, str), "Supply the exact wood preview_sha256.")
        return run(name, self.document(), preview=preview_sha256)
