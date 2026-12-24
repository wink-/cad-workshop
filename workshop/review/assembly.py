"""Explicit rigid placements in mm. Broad-phase boxes and exact solid intersection."""

import csv
import tomllib
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from .. import core
from ..parts.catalog import hardware, number, require
from ..plans.model import fields
from .delta import step_solid, volume
from .records import finding, regular, sha

CONTACT_MM = 0.001
VOLUME_MM3 = 0.000001


def catalog():
    result = {}
    with (core.ROOT / "library/components.csv").open(encoding="utf8", newline="") as f:
        for row in csv.DictReader(f):
            key = row.pop("id")
            core.valid_name(key)
            for k in ("bore_mm", "outside_mm", "height_mm"):
                row[k] = number(float(row[k]), k)
            require(
                key not in result and row["bore_mm"] < row["outside_mm"],
                "Bad component catalog",
            )
            result[key] = row
    for k, v in hardware().items():
        result["screw:" + k] = {
            "family": "screw",
            "shank_mm": v.shank_mm,
            "head_mm": v.head_od_mm,
            "height_mm": v.head_height_mm,
            "reference": "hardware.csv · specify length_mm",
        }
    return result


@dataclass
class Item:
    name: str
    body: object
    source: str
    driver: object = None
    finish: dict | None = None


def vector(v):
    require(isinstance(v, list) and len(v) == 3, "Expected an XYZ triple")
    return tuple(number(n, "coordinate", -1e6, 1e6) for n in v)


def make(rec, row, parts, verified, findings):
    from build123d import Pos, Rot, Solid

    fields(
        row,
        "id source at_mm",
        "rotation_deg length_mm driver_mm driver_reach_mm stack_mm min_engagement_mm depth_mm",
        label="item",
    )
    name, key = row["id"], row["source"]
    require(
        isinstance(name, str) and isinstance(key, str), "Expected item ID and source"
    )
    core.valid_name(name)
    placement = Pos(*vector(row["at_mm"])) * Rot(
        *vector(row.get("rotation_deg", [0, 0, 0]))
    )
    driver = None
    screw = key.startswith("screw:")
    if not screw:
        fields(row, "id source at_mm", "rotation_deg", label="non-screw item")
    if key == "model":
        body = step_solid(rec.files["model.step"])
    elif Path(key).suffix.lower() in {".step", ".stp"}:
        core.valid_name(Path(key).stem)
        require(
            Path(key).name == key and "/" not in key and "\\" not in key,
            "Use a plain STEP filename",
        )
        src = regular(rec.folder / "src", True)
        blob = regular(src / key).read_bytes()
        verified[key] = sha(blob)
        body = step_solid(blob)
    else:
        require(key in parts, "Unknown component. Run cad components.")
        spec = parts[key]
        h = spec["height_mm"]
        if screw:
            length = number(row.get("length_mm"), "length_mm")
            # The origin is the underside of the head, threaded envelope towards -Z.
            shank = Pos(0, 0, -length) * Solid.make_cylinder(
                spec["shank_mm"] / 2, length
            )
            body = Solid.make_cylinder(spec["head_mm"] / 2, h).fuse(shank)
            if {"driver_mm", "driver_reach_mm"} & row.keys():
                reach = number(row.get("driver_reach_mm"), "driver_reach_mm")
                driver = (
                    placement
                    * Pos(0, 0, h)
                    * Solid.make_cylinder(
                        number(row.get("driver_mm"), "driver_mm") / 2, reach
                    )
                )
            else:
                findings.append(
                    finding(
                        "DRIVER_UNCHECKED",
                        name,
                        "No tool dimensions",
                        "Supply driver_mm and driver_reach_mm.",
                        "info",
                    )
                )
            stack = {"stack_mm", "min_engagement_mm", "depth_mm"}
            if stack & row.keys():
                engagement = length - number(row.get("stack_mm"), "stack_mm", 0)
                minimum = number(row.get("min_engagement_mm"), "min_engagement_mm")
                depth = number(row.get("depth_mm"), "depth_mm")
                require(
                    minimum < depth, "Minimum engagement must allow bottom clearance"
                )
                if engagement < minimum or engagement >= depth:
                    findings.append(
                        finding(
                            "SHORT_THREAD" if engagement < minimum else "BOTTOMING",
                            name,
                            {
                                "engagement_mm": engagement,
                                "minimum_mm": minimum,
                                "depth_mm": depth,
                            },
                            "Check usable thread depth, stack and under-head length.",
                            "error",
                        )
                    )
            else:
                findings.append(
                    finding(
                        "THREAD_UNCHECKED",
                        name,
                        "No measured stack",
                        "Supply stack_mm, min_engagement_mm and depth_mm for a blind hole.",
                        "info",
                    )
                )
        else:
            body = Solid.make_cylinder(spec["outside_mm"] / 2, h).cut(
                Solid.make_cylinder(spec["bore_mm"] / 2, h)
            )
    body = placement * body
    require(body.is_valid and len(body.solids()) == 1, "Invalid component solid")
    return Item(name, body, key, driver)


def groups(graph):
    pending = set(graph)
    found = []
    while pending:
        todo = [min(pending)]
        part = set()
        while todo:
            name = todo.pop()
            if name in part:
                continue
            part.add(name)
            todo.extend(graph[name] - part)
        pending -= part
        found.append(sorted(part))
    return found


def overlap(a, b):
    x, y = a.bounding_box(), b.bounding_box()
    if any(min(i, j) <= max(u, v) for i, j, u, v in zip(x.max, y.max, x.min, y.min)):
        return 0.0
    return volume(a.intersect(b))


def check(rec):
    require(
        rec.kind in ("part", "custom", "profile"),
        "Assembly review requires a part or custom project",
    )
    require(
        (rec.folder / "src" / "assembly.toml").is_file(),
        "Create src/assembly.toml first. See examples/assembly/assembly.toml.",
    )
    src = regular(rec.folder / "src", True)
    spec = regular(src / "assembly.toml")
    raw = spec.read_bytes()
    data = tomllib.loads(raw.decode("utf-8-sig"))
    fields(data, "items", "gaps", label="assembly")
    rows = data["items"]
    require(
        isinstance(rows, list) and 2 <= len(rows) <= 64,
        "Expected 2 to 64 assembly items",
    )
    require(
        any(isinstance(r, dict) and r.get("source") == "model" for r in rows),
        "Include the project model",
    )
    files = {"assembly.toml": sha(raw)}
    parts = catalog()
    findings = []
    items = [make(rec, row, parts, files, findings) for row in rows]
    graph = {i.name: set() for i in items}
    require(len(graph) == len(items), "Item IDs must be unique")
    limits = {}
    require(isinstance(data.get("gaps", []), list), "Expected gaps array")
    for row in data.get("gaps", []):
        fields(row, "a b min_mm")
        require(
            all(isinstance(row[k], str) for k in ("a", "b")), "Use item IDs for gaps"
        )
        pair = frozenset([row["a"], row["b"]])
        require(
            len(pair) == 2 and pair <= graph.keys() and pair not in limits,
            "Invalid gap pair",
        )
        limits[pair] = number(row["min_mm"], "min_mm", 0)
    measurements = []
    for a, b in combinations(items, 2):
        key = frozenset([a.name, b.name])
        label = f"{a.name} / {b.name}"
        common = overlap(a.body, b.body)
        gap = 0 if common > VOLUME_MM3 else a.body.distance_to(b.body)
        pair = {
            "a": a.name,
            "b": b.name,
            "overlap_mm3": round(common, 8),
            "gap_mm": round(gap, 6),
            "min_mm": limits.get(key),
        }
        measurements.append(pair)
        if common > VOLUME_MM3:
            findings.append(
                finding(
                    "CLASH", label, pair, "Review placement and intended fits.", "error"
                )
            )
        elif gap + 1e-7 < limits.get(key, 0):
            findings.append(
                finding(
                    "GAP",
                    label,
                    pair,
                    "Increase separation or revise the specified clearance.",
                    "error",
                )
            )
        if gap <= CONTACT_MM:
            graph[a.name].add(b.name)
            graph[b.name].add(a.name)
        for screw, other in ((a, b), (b, a)):
            if (
                screw.driver is not None
                and overlap(screw.driver, other.body) > VOLUME_MM3
            ):
                findings.append(
                    finding(
                        "DRIVER_BLOCKED",
                        screw.name,
                        other.name,
                        "Check tool envelope and approach direction.",
                        "error",
                    )
                )
    connected = groups(graph)
    if len(connected) > 1:
        findings.append(
            finding(
                "DISCONNECTED",
                "assembly",
                connected,
                "Confirm intentional gaps and supports.",
            )
        )
    return items, dict(
        **rec.identity(),
        source_files=files,
        pairs=measurements,
        contact_groups=connected,
        findings=findings,
        ok=not any(f["severity"] == "error" for f in findings),
        assumptions={
            "contact_mm": CONTACT_MM,
            "overlap_threshold_mm3": VOLUME_MM3,
            "model": "Nominal rigid envelopes only. Contacts can include interference.",
            "unresolved": "Thread form, tolerances, torque, load, material and physical fit require review.",
        },
    )
