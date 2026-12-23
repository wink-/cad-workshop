"""Bounded joinery proposals for the existing preview / save-source workflow."""
import json
import re
import tomllib

from .. import core, wood
from ..parts.catalog import number, require
from .dimensions import HEADER


def context(rec):
    job = wood.parse(rec.data)
    scale = 25.4 if rec.data.get("units") == "in" else 1
    patterns = rec.data.get("pocket_holes", [])
    if len(job.pieces) > 64 or len(patterns) > 64:
        return None
    return {
        "stock": [[p.id, *[round(v / scale, 6) for v in (*p.origin, *p.size)]] for p in job.pieces],
        "pockets": [[r["id"], r["piece"], r["face"], r["edge"],
                     r.get("count", len(r.get("offsets_in", r.get("offsets_mm", []))))]
                    for r in patterns],
        "existing_joints": [[r["piece"], r["receiver"]] for r in rec.data.get("screw_joints", [])],
    }


def propose(raw, plan):
    """Replace only literal count/offset lines. Never execute or concatenate model source."""
    text = raw.decode("utf-8-sig")
    expected = tomllib.loads(text)
    require(expected.get("kind") == "wood" and expected.get("frame") == "explicit",
            "Choose an explicit wood assembly.")
    unit = expected.get("units", "mm")
    require(unit in ("in", "mm"), "Check project units.")
    require(isinstance(plan, dict) and plan.keys() <= {"pockets", "screws"},
            "Use pocket offsets and straight screw joints only.")
    pockets, screws = plan.get("pockets", {}), plan.get("screws", [])
    require(isinstance(pockets, dict) and isinstance(screws, list)
            and 1 <= len(pockets)+len(screws) <= 64, "Invalid joinery proposal.")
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
    for a, b, value in sorted(changes, reverse=True):
        text = text[:a]+value+text[b:]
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
    return {"original": raw.decode("utf-8-sig"), "text": text,
            "summary": f"{len(pockets)} pocket patterns updated · {sum(len(s[6]) for s in screws)} straight screws added"}
