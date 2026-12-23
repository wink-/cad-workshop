"""Read-only Studio metadata from the checked wood master, never from client geometry."""
from collections import Counter

from . import dimensions
from ..parts.catalog import require
from ..wood import parse, solids


def selected_context(info, rec, piece):
    """Narrow both provider prompts and accepted changes to one selected source row."""
    require(isinstance(piece, str) and rec.kind == "wood", "Select a wood piece.")
    values = dimensions.stock_values(rec.files["design.toml"], rec.data)
    fields = {k: v for k, v in values.items() if k.split(".")[1] == piece}
    require(fields, "No direct dimensions for this part. Use the design parameters.")
    return {**info, "parameters": fields}


def _scenarios(job):
    # Cart motion already has a dedicated kinematic solver and collision display.
    if job.cart_motion:
        return
    stock = {p.id: p for p in job.pieces}
    # Recognize generated doors from real cup positions, and pin shelves from
    # the matching front and rear drilling schedules on both cabinet sides.
    doors = {}
    for p in job.pieces:
        cups = [o.uv[0] for o in job.operations if o.piece == p.id and
                o.kind == "hinge-cup" and o.face == "y+"]
        if p.role != "door" or len(cups) < 2 or max(cups)-min(cups) > .001:
            continue
        right = cups[0] > p.size[0]/2
        x, y, z = p.origin
        doors.setdefault(p.id.rsplit("-door-", 1)[0], []).append(p.id)
        yield dict(kind="door", label="Open · " + p.id, members=[p.id], axis=[0, 0, 1],
                   pivot=[x + (p.size[0] if right else 0), y, z], degrees=90 if right else -90)
    for p in job.pieces:
        if p.role != "shelf" or "-shelf-" not in p.id:
            continue
        case, n = p.id.rsplit("-shelf-", 1)
        holes = {o.id: stock[o.piece].origin[2] + o.uv[1] for o in job.operations
                 if o.kind == "pin-hole" and o.face in ("x+", "x-")}
        levels = []
        for pos in ("low", "mid", "high"):
            heights = {holes.get(f"{case}-{side}-shelf-{n}-{end}-{pos}")
                       for side in ("left", "right") for end in ("front", "rear")}
            if None in heights or len(heights) != 1:
                break
            levels.append(heights.pop())
        if len(levels) == 3 and abs(levels[0]+levels[2]-2*levels[1]) < 1e-5:
            yield dict(kind="shelf", label="Set · " + p.id, members=[p.id], stops=True,
                       after=doors.get(case, []), offset=[0, 0, levels[2]-levels[1]])
    for wing in job.wings:
        pivot, axis, degrees = solids._wing_transform(wing, stock[wing.piece])
        yield dict(label="Fold · " + wing.id, pivot=pivot, axis=axis, degrees=degrees,
                   members=[k for k in (wing.piece, wing.cleat) if k], kind="wing")
    for top in job.flip_tops:
        axis = (1, 0, 0) if top.axis == "x" else (0, 1, 0)
        yield dict(label="Flip · " + top.id, pivot=top.pivot, axis=axis, degrees=top.sweep_deg,
                   members=list(top.pieces), keepouts=list(top.keepouts), kind="flip")

    # Both supported drawer layouts identify parts by a common stem and roles.
    # Only show travel for a complete box behind (or in front of) its own face.
    # Box depth provides a scale for exploration, never a rated slide extension.
    for face in job.pieces:
        if face.role != "drawer-front" or not face.id.endswith(("-front", "-face")):
            continue
        stem = face.id.rsplit("-", 1)[0]
        box = [p for p in job.pieces if p.id.startswith(stem + "-") and
               p.role in {"drawer-box", "drawer-bottom", "drawer-side", "drawer-end"}]
        if len(box) < 5 or not {stem + "-left", stem + "-right"} <= {p.id for p in box}:
            continue
        lo = min(p.origin[1] for p in box)
        hi = max(p.origin[1] + p.size[1] for p in box)
        if face.origin[1] + face.size[1] <= lo + 1e-5:
            sign = -1
        elif face.origin[1] >= hi - 1e-5:
            sign = 1
        else:
            continue
        members = [face.id, *(p.id for p in box)]
        yield dict(label="Open · " + stem, kind="drawer", members=members,
                   offset=[0, sign * (hi - lo), 0])


def model_info(job, mesh):
    operations = Counter(o.piece for o in job.operations)
    stations = Counter(h.piece for h in job.hardware)
    pieces = {p.id: dict(material=p.material, role=p.role, origin=p.origin, size=p.size,
                         grain=p.grain, stock=p.stock, operations=operations[p.id],
                         stations=stations[p.id]) for p in job.pieces}
    ids = {m.get("id") for m in mesh}
    fittings = {h.id: h for h in job.hardware}
    scenarios = []
    for s in _scenarios(job):
        moving = set(s["members"])
        if not moving <= ids:
            continue
        for m in mesh:
            key = m.get("id", "")
            if m.get("role") == "hardware":
                h = fittings.get(m.get("cartHardware", {}).get("id", key))
                if h and h.piece in moving and (s["kind"] == "flip" or
                        s["kind"] == "drawer" and not h.kind.startswith("slide") or
                        s["kind"] == "door" and ("hinge" not in h.kind or m.get("hingeCup"))):
                    s["members"].append(key)
            if m.get("role") in ("keepout", "prop") and any(
                    key == kid or key.startswith(kid + "-") for kid in s.get("keepouts", ())):
                s["members"].append(key)
        scenarios.append(s)
    questions = []
    if any(p.role == "door" for p in job.pieces):
        swings = [s for s in scenarios if s["kind"] == "door"]
        side = ("right" if swings[0]["degrees"] > 0 else "left") if len(swings) == 1 else None
        prefix = f"Hinges on the {side}, viewed from the front. " if side else ""
        questions.append(prefix + "Verify hinge travel, cup setback and adjacent clearance with the actual fittings.")
    if any(p.role == "shelf" for p in job.pieces):
        questions.append("What load will the shelf carry, and where? Check span, stock properties, supports and long-term sag. No load rating calculated.")
    if any(p.role == "drawer-front" for p in job.pieces):
        questions.append("What clearance and extension do your slides require? Dry-fit the box before cutting the final front.")
    return dict(pieces=pieces, scenarios=scenarios, questions=questions)


def describe(rec, mesh):
    return dict(**model_info(parse(rec.data), mesh),
                fields=dimensions.stock_values(rec.files["design.toml"], rec.data))
