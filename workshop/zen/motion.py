"""Driven planar linkages in millimetres. Y is the pin axis, Z is up.

Joint locations and member centres are world coordinates in the zero pose.
A shared input drives the tree. Additional closure constraints model loops
without prescribing a second transform for an already driven body.
"""

import math
import re

import numpy as np
from ..parts.catalog import require

ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,47}$")
MAX_PARTS = 96
MAX_STEPS = 1001


def scalar(n, limit=30000):
    require(
        type(n) in (float, int) and abs(n) <= limit and math.isfinite(n),
        "Expected a finite dimension in range.",
    )
    return n


def vector(v):
    require(isinstance(v, list) and len(v) == 3, "Use three coordinates in mm.")
    return [scalar(x) for x in v]


def check(model):
    require(
        isinstance(model, dict)
        and set(model) <= {"parts", "joints", "constraints", "floor"},
        "Expected an assembly object.",
    )
    joints = model.get("joints")
    parts = model.get("parts")
    require(
        isinstance(joints, list)
        and 1 <= len(joints) <= 48
        and isinstance(parts, list)
        and 1 <= len(parts) <= MAX_PARTS,
        "Use 1–48 joints and 1–96 bodies.",
    )
    if "floor" in model:
        scalar(model["floor"])
    names = {"ground"}
    for j in joints:
        require(
            isinstance(j, dict)
            and ID.fullmatch(str(j.get("id", "")))
            and isinstance(j["id"], str)
            and j["id"] not in names,
            "Choose distinct joint IDs.",
        )
        require(j.get("parent", "ground") in names, "Parent must precede child.")
        keys = {
            "fixed": set(),
            "hinge": {"pivot", "degrees"},
            "slider": {"travel"},
            "parallel": {"pivot", "degrees", "follower"},
        }.get(j.get("type"))
        require(
            keys is not None and set(j) - {"id", "parent", "type"} == keys,
            "Check joint fields.",
        )
        for key in keys:
            if key == "degrees":
                scalar(j[key], 360)
            else:
                vector(j[key])
        names.add(j["id"])
    ids = set()
    for b in parts:
        require(
            isinstance(b, dict)
            and set(b)
            <= {
                "id",
                "joint",
                "center",
                "size",
                "color",
                "kind",
                "holes",
                "group",
                "role",
                "recess",
            },
            "Unexpected body fields.",
        )
        name = b.get("id")
        require(
            isinstance(name, str)
            and ID.fullmatch(name)
            and name not in ids
            and b.get("joint") in names,
            "Check body ID and joint.",
        )
        ids.add(name)
        require(min(vector(b.get("size"))) >= 0.1, "Body dimensions must be positive.")
        vector(b.get("center"))
        require(
            re.fullmatch(r"#[a-fA-F0-9]{6}", b.get("color", "#dfae70"))
            and b.get("kind", "box") in ("box", "wheel"),
            "Use hex colors and box or wheel bodies.",
        )
        require(
            b.get("role", "model") in ("model", "prop")
            and ID.fullmatch(b.get("group", name)),
            "Check group or role.",
        )
        if b.get("kind") == "wheel":
            require(
                b["size"][0] == b["size"][2] and not b.get("holes"),
                "Wheels need equal X/Z diameters and no holes.",
            )
        holes = b.get("holes", [])
        require(
            isinstance(holes, list) and len(holes) <= 8,
            "At most eight Y bores per body.",
        )
        for hole in holes:
            x, z, d = vector(hole)
            require(
                d > 0
                and abs(x) + d / 2 < b["size"][0] / 2
                and abs(z) + d / 2 < b["size"][2] / 2,
                "Bore outside part.",
            )
        if "recess" in b:
            sign, diam, depth = vector(b["recess"])
            require(
                sign in (-1, 1)
                and 0 < depth < b["size"][1]
                and holes
                and all(
                    d < diam
                    and abs(x) + diam / 2 < b["size"][0] / 2
                    and abs(z) + diam / 2 < b["size"][2] / 2
                    for x, z, d in holes
                ),
                "Check the counterbore.",
            )
    constraints = model.get("constraints", [])
    require(
        isinstance(constraints, list) and len(constraints) <= 64,
        "Use up to 64 closure checks.",
    )
    for c in constraints:
        require(
            isinstance(c, dict)
            and set(c) == {"a", "b", "point"}
            and c["a"] in names
            and c["b"] in names,
            "Check closure references.",
        )
        vector(c["point"])
    return model


def transform(tr, point):
    x, y, z, angle = tr
    c, s = np.cos(angle), np.sin(angle)
    return (
        x + c * point[0] - s * point[2],
        y + point[1],
        z + s * point[0] + c * point[2],
    )


def solve(model, u):
    zero = np.zeros_like(u, dtype=float)
    transforms = {"ground": (zero, zero, zero, zero)}
    for j in model["joints"]:
        parent = transforms[j.get("parent", "ground")]
        f = np.deg2rad(j.get("degrees", 0)) * u
        angle = parent[3] + f
        pivot = j.get("pivot", (0, 0, 0))
        ax, ay, az = transform(parent, pivot)
        if j["type"] == "parallel":
            p = j["follower"]
            dx, dy, dz = transform((zero, zero, zero, angle), np.subtract(p, pivot))
            ax += dx
            ay += dy
            az += dz
            pivot = p
            angle = parent[3]
        px, py, pz = transform((zero, zero, zero, angle), pivot)
        delta = j.get("travel", (0, 0, 0))
        dx, dy, dz = transform((zero, zero, zero, parent[3]), delta)
        transforms[j["id"]] = (
            ax - px + u * dx,
            ay - py + u * dy,
            az - pz + u * dz,
            angle,
        )
    return transforms


def shapes(model, tr):
    for b in model["parts"]:
        t = tr[b["joint"]]
        yield (*transform(t, b["center"]), t[3])


def frames(model, n=91):
    tr = solve(check(model), np.linspace(0, 1, n))
    return {name: np.array(t).T.round(9).tolist() for name, t in tr.items()}


def study(model, steps=181):
    require(type(steps) is int and 2 <= steps <= MAX_STEPS, "Choose 2–1001 samples.")
    u = np.linspace(0, 1, steps)
    tr = solve(check(model), u)
    poses = list(shapes(model, tr))
    parts = model["parts"]
    events = []
    tested = 0
    min_tool = None
    peak = 0.0
    failures = 0

    def record(mask, a, b, kind, values):
        nonlocal failures
        if not mask.any():
            return
        edges = np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)
        failures += len(edges)
        for i, j in edges[: max(0, 64 - len(events))]:
            events.append(
                dict(
                    a=a,
                    b=b,
                    kind=kind,
                    start=round(float(u[i]), 6),
                    end=round(float(u[j - 1]), 6),
                    peak_mm=round(float(np.max(values[i:j])), 5),
                )
            )

    for link in model.get("constraints", []):
        a, b = link["a"], link["b"]
        deviation = np.linalg.norm(
            np.subtract(
                transform(tr[a], link["point"]), transform(tr[b], link["point"])
            ),
            axis=0,
        )
        peak = max(peak, float(deviation.max()))
        record(deviation > 0.001, a, b, "open loop", deviation)
    for i, part in enumerate(parts):
        x, y, z, f = poses[i]
        r, h, t = np.array(part["size"]) / 2
        c, s = np.cos(f), np.sin(f)
        if "floor" in model:
            depth = (
                model["floor"] - z + abs(s) * r + abs(c) * t
                if part.get("kind") != "wheel"
                else model["floor"] - z + r
            )
            record(depth > 1e-6, part["id"], "floor", "floor", depth)
        for j in range(i):
            other = parts[j]
            X, Y, Z, F = poses[j]
            R, H, T = np.array(other["size"]) / 2
            dy = abs(y - Y) - h - H
            if np.all(dy >= -1e-6):
                continue
            tested += 1
            dx, dz = x - X, z - Z
            C, S = np.cos(F), np.sin(F)
            ca, sa = abs(c * C + s * S), abs(c * S - s * C)
            # Signed separating-axis margins. Wheel bounds are conservative.
            gap = np.maximum.reduce(
                [
                    dy,
                    abs(dx * c + dz * s) - r - R * ca - T * sa,
                    abs(dz * c - dx * s) - t - T * ca - R * sa,
                    abs(dx * C + dz * S) - R - r * ca - t * sa,
                    abs(dz * C - dx * S) - T - t * ca - r * sa,
                ]
            )
            record(gap < -1e-6, other["id"], part["id"], "interference", -gap)
            if (
                "prop" in (part.get("role"), other.get("role"))
                and part["joint"] != other["joint"]
            ):
                k = int(gap.argmin())
                if min_tool is None or gap[k] < min_tool["margin_mm"]:
                    min_tool = dict(
                        parts=[other["id"], part["id"]],
                        margin_mm=float(gap[k]),
                        position=round(float(u[k]), 6),
                    )
    return dict(
        passed=not failures,
        samples=steps,
        tests=tested,
        intervals=events,
        interval_count=failures,
        closure_error_mm=round(peak, 8),
        tool_margin=min_tool,
        limitation="Sampled rigid envelopes. Contact is allowed. Bores are treated as solid. Strength, dynamics and physical fit remain unverified.",
    )
