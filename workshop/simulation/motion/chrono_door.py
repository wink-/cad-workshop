"""Standalone Project Chrono study. Run in the folder containing chrono-input.json."""

import json
import math
import re
import sys
from pathlib import Path


def version():
    # Conda builds do not consistently export a version in the SWIG module.
    root = Path(sys.prefix)
    for prefix in (root, root / "Library"):
        header = prefix / "include" / "chrono" / "ChVersion.h"
        if header.is_file():
            match = re.search(
                r'#define\s+CHRONO_VERSION\s+"([0-9.]+)"',
                header.read_text(encoding="utf8"),
            )
            if match:
                return match[1]
    for path in (root / "conda-meta").glob("pychrono-*.json"):
        pkg = json.loads(path.read_text(encoding="utf8"))
        if pkg.get("name") == "pychrono":
            return pkg["version"]
    raise ValueError("Cannot determine the official Project Chrono version")


def integrate(case):
    import pychrono.core as ch

    # Local coordinates in SI. The leaf extends along +X from the vertical pin.
    # Positive Z rotation corresponds to opening in the selected swing direction.
    w, h, d = case["width_m"], case["height_m"], case["thickness_m"]
    mass = w * h * d * case["density_kg_m3"]
    system = ch.ChSystemNSC()
    system.SetGravitationalAcceleration(ch.ChVector3d(0, 0, 0))
    frame = ch.ChBody()
    frame.SetFixed(True)
    system.Add(frame)
    leaf = ch.ChBody()
    leaf.SetMass(mass)
    leaf.SetInertiaXX(
        ch.ChVector3d(
            mass * (h * h + d * d) / 12,
            mass * (w * w + h * h) / 12,
            mass * (w * w + d * d) / 12,
        )
    )
    leaf.SetPos(ch.ChVector3d(w / 2, 0, 0))
    system.Add(leaf)
    pin = ch.ChLinkRevolute()
    pin.Initialize(frame, leaf, ch.ChFramed(ch.ChVector3d(0, 0, 0)))
    system.Add(pin)
    idx = leaf.AddAccumulator() if hasattr(leaf, "AddAccumulator") else None
    steps = case["steps"]
    if type(steps) is not int or not 200 <= steps <= 400000 or steps % 200:
        raise ValueError("Invalid integration count")
    dt = case["duration_s"] / steps
    samples = []
    for i in range(steps + 1):
        speed = leaf.GetAngVelParent().z
        if i % (steps // 200) == 0:
            q = leaf.GetRot()
            angle = 2 * math.atan2(q.e3, q.e0)
            p = leaf.GetPos()
            drift = math.hypot(
                p.x - w / 2 * math.cos(angle), p.y - w / 2 * math.sin(angle), p.z
            )
            samples.append([system.GetChTime(), angle, speed, drift])
        if i == steps:
            break
        torque = ch.ChVector3d(
            0, 0, case["drive_torque_nm"] - case["drag_nm_s_per_rad"] * speed
        )
        if idx is not None:
            leaf.EmptyAccumulator(idx)
            leaf.AccumulateTorque(idx, torque, False)
        else:
            leaf.EmptyAccumulators()
            leaf.AccumulateTorque(torque, False)
        system.DoStepDynamics(dt)
    return {"version": version(), "samples": samples}


if __name__ == "__main__":
    parameters = json.loads(Path("chrono-input.json").read_text(encoding="utf8"))
    print(json.dumps(integrate(parameters), allow_nan=False, separators=(",", ":")))
