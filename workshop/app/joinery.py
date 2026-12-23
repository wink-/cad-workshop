"""Bounded joinery proposals for the existing preview / save-source workflow."""
import json
import re
import tomllib

from .. import core, wood
from ..wood.params import normalize
from ..parts.catalog import number, require
from .dimensions import HEADER


def context(rec):
    job = wood.parse(rec.data)
    scale = 25.4 if rec.data.get("units") == "in" else 1
    patterns = rec.data.get("pocket_holes", [])
    if len(job.pieces) > 64 or len(patterns) > 64:
        return None
    values = normalize(rec.data)
    return {
        "stock": [[p.id, *[round(v / scale, 6) for v in (*p.origin, *p.size)]] for p in job.pieces],
        "pockets": [[r["id"], r["piece"], r["face"], r["edge"],
                     r.get("count", len(r.get("offsets_in", r.get("offsets_mm", []))))]
                    for r in patterns],
        "existing_joints": [[r["id"], r["piece"], r["receiver"], r["face"], len(r["points_mm"]),
                             r["diameter_mm"]/scale, "counterbore_mm" in r]
                            for r in values.get("screw_joints", [])],
        "fittings": [[h.id, h.piece, h.kind, *[round(x/scale, 6) for x in h.at]]
                     for h in job.hardware if not h.is_mounting_fastener and
                     (h.kind.startswith("slide") or h.kind in ("handle", "handle-vertical", "pull"))],
        "mounted_pulls": list(job.pull_mounts),
        "pending_slides": [r["slide"] for r in values.get("pending_slides", [])],
    }


def propose(raw, plan):
    """Apply typed joinery data to the saved tables. Never splice in model source."""
    text = raw.decode("utf-8-sig")
    expected = tomllib.loads(text)
    require(expected.get("kind") == "wood" and expected.get("frame") == "explicit",
            "Choose an explicit wood assembly.")
    unit = expected.get("units", "mm")
    require(unit in ("in", "mm"), "Check project units.")
    require(isinstance(plan, dict) and plan.keys() <=
            {"pockets", "screws", "counterbores", "pulls", "pending_slides"},
            "Use supported joinery fields only.")
    pockets, screws = plan.get("pockets", {}), plan.get("screws", [])
    seats = plan.get("counterbores", {})
    pulls, pending = plan.get("pulls", []), plan.get("pending_slides", [])
    require(isinstance(pockets, dict) and isinstance(screws, list)
            and isinstance(seats, dict) and isinstance(pulls, list) and isinstance(pending, list)
            and 1 <= len(pockets)+len(screws)+len(seats)+len(pulls)+len(pending) <= 64,
            "Invalid joinery proposal.")
    rows = expected.get("pocket_holes", [])
    headers = [m for m in HEADER.finditer(text) if m[1] == "pocket_holes"]
    require(not pockets or len(headers) == len(rows), "Use separate pocket_holes tables.")
    changes = []
    for key, offsets in pockets.items():
        indices = [i for i, row in enumerate(rows) if row["id"] == key]
        require(len(indices) == 1 and isinstance(offsets, list) and 1 <= len(offsets) <= 12,
                "Choose a named pocket row and its offsets.")
        for v in offsets:
            number(v, "Pocket offset")
        i = indices[0]
        row = rows[i]
        start = headers[i].end()
        stop = re.search(r"(?m)^[ \t]*\[", text[start:])
        section = text[start:start+stop.start()] if stop else text[start:]
        field = f"offsets_{unit}"
        match = re.search(r"(?m)^[ \t]*(count|offsets_in|offsets_mm)[ \t]*=[ \t]*(?:\d+|\[[\d., \t]+\])(?=[ \t]*(?:#.*)?\r?$)", section)
        require(match and match[1] in row, "Edit formula or multiline pocket patterns manually.")
        del row[match[1]]
        row[field] = offsets
        changes.append((start+match.start(1), start+match.end(), f"{field} = {json.dumps(offsets)}"))
    joints = expected.get("screw_joints", [])
    locations = [m for m in HEADER.finditer(text) if m[1] == "screw_joints"]
    require(not seats or len(locations) == len(joints), "Use separate screw_joints tables.")
    recessed = 0
    for key, pair in seats.items():
        indices = [i for i, r in enumerate(joints) if r["id"] == key]
        require(len(indices) == 1 and isinstance(pair, list) and len(pair) == 2,
                "Choose an existing joint, recess diameter and depth.")
        for v in pair:
            number(v, "Counterbore dimension")
        i = indices[0]
        row = joints[i]
        require(not {"counterbore_in", "counterbore_mm"}.intersection(row),
                "This joint already has a counterbore.")
        row[f"counterbore_{unit}"] = pair
        pos = locations[i].end()
        changes.append((pos, pos, f"\ncounterbore_{unit} = {json.dumps(pair)}"))
        recessed += len(row.get("points_in", row.get("points_mm", [])))
    for a, b, value in sorted(changes, reverse=True):
        text = text[:a]+value+text[b:]
    for group, specs, keys in (
        ("pull_mounts", pulls, ("handle", "backing", "axis", f"spacing_{unit}",
                                f"diameter_{unit}", f"length_{unit}")),
        ("pending_slides", pending, ("slide", "support")),
    ):
        for spec in specs:
            require(isinstance(spec, list) and len(spec) == len(keys), "Invalid hardware proposal.")
            for name in spec[:2]:
                require(isinstance(name, str), "Specify an existing hardware or stock ID.")
                core.valid_name(name)
            if group == "pull_mounts":
                require(spec[2] in ("x", "z"), "Use X or Z for pull spacing.")
                for v in spec[3:]:
                    number(v, "Pull dimension")
            row = dict(zip(keys, spec))
            expected.setdefault(group, []).append(row)
            text += f"\n[[{group}]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in row.items())
    for spec in screws:
        require(isinstance(spec, list) and len(spec) in (7, 8), "Invalid screw joint row.")
        piece, receiver, face, diameter, gauge, length, points = spec[:7]
        for name in (piece, receiver):
            require(isinstance(name, str), "Specify a piece ID.")
            core.valid_name(name)
        require(face in ("x-", "x+", "y-", "y+", "z-", "z+"), "Specify a screw entry face.")
        require(isinstance(points, list) and 1 <= len(points) <= 32, "Specify joint locations.")
        pairs = points + spec[7:]
        for pair in pairs:
            require(isinstance(pair, list) and len(pair) == 2, "Expected two numbers.")
            for v in pair:
                number(v, "Joint dimension")
        joints = expected.setdefault("screw_joints", [])
        row = {"id": f"joint-{len(joints)+1:02d}", "piece": piece, "receiver": receiver,
               "face": face, f"diameter_{unit}": number(diameter, "Diameter"),
               "gauge": number(gauge, "Gauge"), f"length_{unit}": number(length, "Length"),
               f"points_{unit}": points}
        if len(spec) == 8:
            row[f"pilot_{unit}"] = spec[7]
        joints.append(row)
        text += "\n[[screw_joints]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in row.items())
    require(tomllib.loads(text) == expected, "Ambiguous joinery fields.")
    require(expected != tomllib.loads(raw.decode("utf-8-sig")), "Joinery is unchanged.")
    wood.parse(expected)
    counts = [(len(pockets), "pocket patterns updated"), (sum(len(s[6]) for s in screws), "straight screws added"),
              (recessed, "counterbores"), (4*len(pulls), "pull bores"), (len(pending), "slide patterns pending")]
    return {"original": raw.decode("utf-8-sig"), "text": text,
            "summary": " · ".join(f"{n} {label}" for n, label in counts if n)}
