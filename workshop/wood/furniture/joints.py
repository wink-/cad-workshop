"""Straight screws through one part into a named, touching second part."""
from ... import core
from ...parts.catalog import number, require
from .. import solids
from ..types import Hardware, Op


def apply(job, rows):
    require(isinstance(rows, list) and len(rows) <= 64, "Expected up to 64 screw_joints.")
    if not rows:
        return
    pieces = {p.id: p for p in job.pieces}
    ids = set()
    paths = []
    required = {"id", "piece", "receiver", "face", "points_mm", "diameter_mm", "length_mm", "gauge"}
    for row in rows:
        require(isinstance(row, dict) and required <= row.keys() <= required | {"unit_cost", "pilot_mm"},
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
        require(thickness < length < thickness + receiver.size[axis],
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
            # Screen the nominal path using the clearance diameter as a conservative envelope.
            lo = [v-radius for v in at]
            hi = [v+radius for v in at]
            reach = max(length, thickness+pilot[1]) if pilot else length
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
            job.operations.append(op)
            if pilot:
                uv2 = tuple(at[j]-receiver.origin[j] for j in other)
                job.operations.append(Op(f"{uid}-pilot", receiver.id, face, uv2,
                                         (pilot[0],), pilot[1], "pilot"))
            job.hardware.append(Hardware(f"{uid}-fastener", f"wood-screw-no-{gauge}", part.id,
                                         tuple(at), price, length))
