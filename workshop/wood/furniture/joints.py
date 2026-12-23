"""Checked straight screw joints, pull mounts and unresolved slide patterns."""
from ... import core
from ...parts.catalog import number, require
from .. import solids
from ..types import Hardware, Op


def apply(job, rows):
    require(isinstance(rows, list) and len(rows) <= 64, "Expected up to 64 screw_joints.")
    if not rows:
        return []
    pieces = {p.id: p for p in job.pieces}
    ids = set()
    paths = []
    required = {"id", "piece", "receiver", "face", "points_mm", "diameter_mm", "length_mm", "gauge"}
    for row in rows:
        require(isinstance(row, dict) and required <= row.keys() <= required | {"unit_cost", "pilot_mm", "counterbore_mm"},
                "Missing or unknown screw joint fields.")
        for key in ("id", "piece", "receiver"):
            require(isinstance(row[key], str), "Invalid screw joint ID.")
            core.valid_name(row[key])
        name = row["id"]
        require(name not in ids, f"Duplicate screw joint {name}.")
        ids.add(name)
        part, receiver = pieces.get(row["piece"]), pieces.get(row["receiver"])
        require(part and receiver and part is not receiver, f"Check both pieces of {name}.")
        face = row["face"]
        require(face in ("x-", "x+", "y-", "y+", "z-", "z+"), "Invalid screw entry face.")
        axis = "xyz".index(face[0])
        thickness = part.size[axis]
        diameter = number(row["diameter_mm"], "Clearance bore diameter", 0.5, 30)
        length = number(row["length_mm"], "Screw length", 1, 500)
        price = number(row.get("unit_cost", 0), "Screw unit cost", 0, 1000)
        gauge = row["gauge"]
        require(type(gauge) is int and 1 <= gauge <= 24, "Specify a screw gauge from 1 to 24.")
        seat = 0
        recess = row.get("counterbore_mm")
        if recess is not None:
            require(isinstance(recess, list) and len(recess) == 2,
                    "Specify counterbore diameter and depth.")
            require(number(recess[0], "Counterbore diameter") > diameter
                    and number(recess[1], "Counterbore depth") < thickness,
                    "The counterbore must be wider than the clearance and shallower than the stock.")
            seat = recess[1]
        require(thickness < length + seat < thickness + receiver.size[axis],
                f"{name} must enter the receiver and stop inside it.")
        pilot = row.get("pilot_mm", [])
        require(isinstance(pilot, list) and len(pilot) in (0, 2), "Use pilot diameter and depth.")
        if pilot:
            require(number(pilot[0], "Pilot diameter") < diameter
                    and number(pilot[1], "Pilot depth") < receiver.size[axis],
                    "Check pilot against clearance and receiving stock.")
        points = row["points_mm"]
        require(isinstance(points, list) and 1 <= len(points) <= 32 and len(paths)+len(points) <= 256,
                "Check screw count per joint and total number of screws.")
        for i, uv in enumerate(points, 1):
            require(isinstance(uv, list) and len(uv) == 2, "Specify local U,V screw coordinates.")
            uv = tuple(number(v, "Screw coordinate") for v in uv)
            uid = f"{name}-{i:02d}"
            op = Op(uid, part.id, face, uv, (diameter,), thickness, "screw-clearance")
            _, other, sign, at, _ = solids.local(part, op)
            contact = receiver.origin[axis] + (receiver.size[axis] if sign < 0 else 0)
            require(abs(at[axis] + sign * thickness - contact) < 1e-5,
                    f"{uid} needs a flush receiving face on {receiver.id}.")
            radius = diameter / 2
            require(all(radius < at[j]-receiver.origin[j] < receiver.size[j]-radius for j in other),
                    f"{uid} misses the receiving stock on {receiver.id}.")
            # The nominal screw length starts at the recessed seat. Use the
            # largest bore as a conservative envelope for the interference check.
            envelope = recess[0] / 2 if recess else radius
            require(all(envelope < at[j]-part.origin[j] < part.size[j]-envelope for j in other),
                    f"{uid} breaks through the edge of {part.id}.")
            lo = [v-envelope for v in at]
            hi = [v+envelope for v in at]
            reach = max(length + seat, thickness+pilot[1]) if pilot else length + seat
            lo[axis], hi[axis] = sorted((at[axis], at[axis]+reach*sign))
            for cut in job.operations:
                if cut.piece not in (part.id, receiver.id):
                    continue
                stock = pieces[cut.piece]
                a, b = solids._op_box(stock, cut)
                require(any(hi[j] <= stock.origin[j]+a[j] or lo[j] >= stock.origin[j]+b[j]
                            for j in range(3)), f"{uid} intersects machining {cut.id}.")
            for a, b in paths:
                require(any(hi[j] <= a[j] or lo[j] >= b[j] for j in range(3)),
                        f"{uid} intersects another screw path.")
            paths.append((lo, hi))
            if recess:
                job.operations.append(Op(f"{uid}-recess", part.id, face, uv,
                                         (recess[0],), seat, "counterbore"))
                at[axis] += sign * seat
            job.operations.append(op)
            if pilot:
                uv2 = tuple(at[j]-receiver.origin[j] for j in other)
                job.operations.append(Op(f"{uid}-pilot", receiver.id, face, uv2,
                                         (pilot[0],), pilot[1], "pilot"))
            job.hardware.append(Hardware(f"{uid}-fastener", f"wood-screw-no-{gauge}", part.id,
                                         tuple(at), price, length))
    return paths


def fittings(job, pulls, pending, screw_paths):
    """Register pull bores from an existing front-face station. Never infer slide slots."""
    require(all(isinstance(rows, list) and len(rows) <= 64 for rows in (pulls, pending)),
            "Expected up to 64 pull mounts and 64 unresolved slides.")
    if not pulls and not pending:
        return
    hardware = {h.id: h for h in job.hardware}
    stock = {p.id: p for p in job.pieces}
    seen = set()
    for row in pending:
        require(isinstance(row, dict) and row.keys() == {"slide", "support"}
                and all(isinstance(s, str) for s in row.values()), "Invalid pending slide.")
        slide = hardware.get(row["slide"])
        require(slide and slide.kind.startswith("slide") and not slide.is_mounting_fastener
                and slide.id not in seen and row["support"] in stock and slide.piece != row["support"],
                "Identify the slide and its fixed support.")
        seen.add(slide.id)
    for row in pulls:
        fields = {"handle", "backing", "axis", "spacing_mm", "diameter_mm", "length_mm"}
        require(isinstance(row, dict) and row.keys() == fields
                and all(isinstance(row[k], str) for k in ("handle", "backing", "axis")),
                "Identify the pull, backing, spacing axis, centers, bore diameter and bolt length.")
        h = hardware.get(row["handle"])
        require(h and h.kind in ("handle", "pull", "handle-vertical") and h.id not in seen,
                "Choose a unique existing bar pull.")
        seen.add(h.id)
        front, back = stock[h.piece], stock.get(row["backing"])
        axis = row["axis"]
        require(axis in ("x", "z") and back and back is not front,
                "Choose a horizontal or vertical pull and a separate backing piece.")
        span = front.size[1] + back.size[1]
        require(abs(h.at[1] - front.origin[1]) < 1e-5
                and abs(front.origin[1] + front.size[1] - back.origin[1]) < 1e-5,
                "The pull must be on the front Y- face with flush backing.")
        spacing = number(row["spacing_mm"], "Pull center spacing")
        diameter = number(row["diameter_mm"], "Pull bore diameter", 0.5, 30)
        length = number(row["length_mm"], "Pull bolt length", 1, 500)
        require(spacing > diameter and length > span,
                "Check pull spacing and bolt reach through both layers.")
        job.pull_mounts[h.id] = (axis, spacing)
        for i, side in enumerate((-1, 1), 1):
            at = list(h.at)
            at["xyz".index(axis)] += side * spacing / 2
            uid = f"{h.id}-bolt-{i}"
            # A joint may enter the backing sideways without a scheduled pilot.
            # Its tip is then absent from the operation list.
            radius = diameter / 2
            for a, b in screw_paths:
                require(at[1] + span <= a[1] or at[1] >= b[1] or
                        any(at[j] + radius <= a[j] or at[j] - radius >= b[j] for j in (0, 2)),
                        f"Pull bore {uid} intersects a screw path.")
            for piece, layer in ((front, "front"), (back, "backing")):
                uv = tuple(at[j]-piece.origin[j] for j in (0, 2))
                op = Op(f"{uid}-{layer}", piece.id, "y-", uv, (diameter,), piece.size[1], "pull-clearance")
                solids.local(piece, op)
                lo, hi = solids._op_box(piece, op)
                require(all(lo[j] > 0 and hi[j] < piece.size[j] for j in (0, 2)),
                        f"Pull bore breaks through {piece.id} edge.")
                for cut in job.operations:
                    if cut.piece != piece.id:
                        continue
                    a, b = solids._op_box(piece, cut)
                    require(any(hi[j] <= a[j] or lo[j] >= b[j] for j in (0, 2)),
                            f"Pull bore intersects {cut.id}.")
                job.operations.append(op)
            at[1] += span
            job.hardware.append(Hardware(uid, "handle-bolt", back.id, tuple(at), 0, length))
