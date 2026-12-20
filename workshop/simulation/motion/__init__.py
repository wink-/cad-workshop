"""Drive one CAD door from rest. Compare an analytical solution with a revolute joint."""

import csv
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from scipy.integrate import quad

from ...architecture.types import fields, ident, number
from ...parts.catalog import require

KINDS = ("architecture", "building")
ENGINE = "Project Chrono"
DRIVER = Path(__file__).with_name("chrono_door.py")
INTERVALS = 200


def schedule(source, filename, key):
    with (source / filename).open(encoding="utf-8-sig", newline="") as stream:
        hits = [row for row in csv.DictReader(stream) if row["id"] == key]
    require(
        len(hits) == 1,
        f"Expected one {key} in {filename}. Choose a built, side-hinged door.",
    )
    return hits[0]


def door(source, key):
    """Recover the rectangular proxy, hinge axis and swing sign from two schedules."""
    opening = schedule(source, "openings.csv", key)
    if not (source / "elements.csv").is_file():
        require(opening["kind"] == "door", "Motion requires a side-hinged door")
        hinge, swing = opening["hinge"], opening["swing"]
        require(
            hinge in ("start", "end") and swing in ("left", "right"),
            "Missing hinge or swing direction",
        )
        wall_id = opening["wall"]
        with (source / "walls.csv").open(encoding="utf-8-sig", newline="") as stream:
            wall_hits = [row for row in csv.DictReader(stream) if row.get("wall") == wall_id]
        require(len(wall_hits) == 1, f"Expected host wall {wall_id} in walls.csv")
        wall = wall_hits[0]
        sx, sy = float(wall["start_x_mm"]), float(wall["start_y_mm"])
        ex, ey = float(wall["end_x_mm"]), float(wall["end_y_mm"])
        dx, dy = ex - sx, ey - sy
        length = math.hypot(dx, dy)
        require(length > 0, f"Host wall {wall_id} has zero length")
        ux, uy = dx / length, dy / length
        offset = float(opening["offset_mm"])
        width = float(opening["width_mm"])
        height = float(opening["height_mm"])
        wall_t = float(wall["thickness_mm"])
        thickness = min(44.0, max(20.0, wall_t * 0.5))
        require(
            all(math.isfinite(n) for n in (sx, sy, ex, ey, offset, width, height, thickness))
            and 0 < thickness < width
            and height > 0,
            "Invalid building door dimensions",
        )
        start = [sx + ux * offset, sy + uy * offset]
        end = [sx + ux * (offset + width), sy + uy * (offset + width)]
        sense = 1 if hinge == "start" else -1
        arm = [sense * ux, sense * uy]
        pivot = start if hinge == "start" else end
        return {
            "id": key,
            "level": "ground",
            "hinge": hinge,
            "swing": swing,
            "pivot_xy_mm": pivot,
            "closed_unit_xy": arm,
            "opening_sign": sense * (1 if swing == "left" else -1),
            "width_mm": width,
            "height_mm": height,
            "thickness_mm": thickness,
        }
    body = schedule(source, "elements.csv", key)
    require(
        opening["kind"] == body["role"] == "door" and body["level"] == opening["level"],
        "Motion requires a side-hinged door on one level",
    )
    hinge, swing = opening["hinge"], opening["swing"]
    require(
        hinge in ("start", "end") and swing in ("left", "right"),
        "Missing hinge or swing direction",
    )
    start, end = [[float(opening[f"{c}{i}_mm"]) for c in "xy"] for i in (1, 2)]
    low, high = [
        [float(body[f"{c}{side}_mm"]) for c in "xyz"] for side in ("min", "max")
    ]
    width, height = float(opening["width_mm"]), float(opening["height_mm"])
    spans = [b - a for a, b in zip(low, high, strict=True)]
    axis = 0 if start[1] == end[1] else 1
    thickness = spans[1 - axis]
    require(
        all(math.isfinite(n) for n in start + end + low + high)
        and 0 < thickness < width
        and height > 0
        and start[1 - axis] == end[1 - axis]
        and abs(abs(start[axis] - end[axis]) - width) < 0.001
        and abs(low[axis] - min(start[axis], end[axis])) < 0.001
        and abs(spans[axis] - width) < 0.001
        and abs(spans[2] - height) < 0.001
        and math.isclose(
            width * height * thickness * 1e-9,
            float(body["volume_m3"]),
            rel_tol=1e-7,
            abs_tol=5.1e-9,
        ),
        "Door opening dimensions disagree with the rectangular CAD solid",
    )
    sense = 1 if hinge == "start" else -1
    arm = [sense * (b - a) / width for a, b in zip(start, end, strict=True)]
    pivot = [(low[i] + high[i] - arm[i] * width) / 2 for i in range(2)]
    return {
        "id": key,
        "level": body["level"],
        "hinge": hinge,
        "swing": swing,
        "pivot_xy_mm": pivot,
        "closed_unit_xy": arm,
        "opening_sign": sense * (1 if swing == "left" else -1),
        "width_mm": width,
        "height_mm": height,
        "thickness_mm": thickness,
    }


def response(t, inertia, torque, drag):
    """Angle and angular velocity. Series retain precision near the zero-drag limit."""
    x = drag * t / inertia
    a = torque / inertia
    if x < 1e-4:
        return a * t * t * (0.5 - x / 6 + x * x / 24 - x**3 / 120), a * t * (
            1 - x / 2 + x * x / 6 - x**3 / 24
        )
    term = math.expm1(-x)
    return a * t * t * (x + term) / (x * x), -a * t * term / x


def reference(case, target):
    w = case["width_m"]
    d = case["thickness_m"]
    mass = case["density_kg_m3"] * w * d * case["height_m"]
    inertia = mass * (w * w / 3 + d * d / 12)
    torque = case["drive_torque_nm"]
    drag = case["drag_nm_s_per_rad"]

    def state(t):
        return response(t, inertia, torque, drag)

    # Positive drive gives a unique target crossing. Solve on a bounded horizon.
    require(
        state(300)[0] >= target, "Target takes over 300 s. Check mass, torque and drag."
    )
    lo, hi = 0.0, 300.0
    for _ in range(70):
        mid = (lo + hi) / 2
        if state(mid)[0] < target:
            lo = mid
        else:
            hi = mid
    duration = (lo + hi) / 2
    rate = duration * drag / inertia
    require(
        rate <= 2000,
        "Excessive damping for the integration budget. Verify the door dimensions and loads.",
    )
    case.update(duration_s=duration, steps=INTERVALS * max(50, math.ceil(rate)))
    samples = []
    for i in range(INTERVALS + 1):
        t = duration * i / INTERVALS
        angle, omega = state(t)
        samples.append((t, angle, omega))
    kinetic = inertia * samples[-1][2] ** 2 / 2
    # Integrate lost power independently of drive work and kinetic energy.
    points = (
        [t for t in (inertia / drag, 10 * inertia / drag) if t < duration]
        if drag
        else []
    )
    loss = quad(lambda t: drag * state(t)[1] ** 2, 0, duration, points=points)[0]
    require(
        abs(samples[-1][1] - target) < 1e-9, "Failed to reach the observation angle"
    )
    require(
        math.isclose(kinetic + loss, torque * target, rel_tol=1e-7, abs_tol=1e-10),
        "Motion work and energy disagree",
    )
    return samples, mass, inertia, kinetic, loss


def interpreter():
    configured = os.environ.get("CAD_PYCHRONO")
    found = (
        configured
        or shutil.which("pychrono-python")
        or shutil.which("python3")
        or shutil.which("python")
    )
    require(
        found
        and Path(found).is_absolute()
        and Path(found).is_file()
        and os.access(found, os.X_OK),
        "Set CAD_PYCHRONO to the absolute Python executable in a Project Chrono environment.",
    )
    return found


def solve(output, payload):
    python = interpreter()
    # Execute only the packaged driver. The private working directory contains
    # the numeric case, never the user's project code or a saved solver script.
    with TemporaryDirectory(dir=output) as tmp:
        (Path(tmp) / "chrono-input.json").write_text(payload, encoding="utf8")
        try:
            proc = subprocess.run(
                [python, "-I", "-B", str(DRIVER.resolve())],
                cwd=tmp,
                timeout=60,
                capture_output=True,
                check=True,
                env={**os.environ, "OMP_NUM_THREADS": "1"},
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(
                "Project Chrono failed or timed out. Check CAD_PYCHRONO and the official pychrono.core installation."
            ) from exc
    try:
        data = json.loads(proc.stdout)
    except (UnicodeError, ValueError) as exc:
        raise ValueError("Unreadable Project Chrono result") from exc
    require(
        isinstance(data, dict)
        and isinstance(data.get("version"), str)
        and re.fullmatch(r"[0-9]+(?:[.][0-9]+){1,3}", data["version"]),
        "Missing Project Chrono version",
    )
    return data["version"], data.get("samples")


def compare(ref, records, width):
    require(
        isinstance(records, list) and len(records) == len(ref),
        "Incomplete Project Chrono trajectory",
    )
    angle_error = speed_error = drift = 0.0
    for (time, angle, speed), row in zip(ref, records, strict=True):
        require(
            isinstance(row, list)
            and len(row) == 4
            and all(type(v) in (float, int) and math.isfinite(v) for v in row),
            "Invalid Project Chrono sample",
        )
        require(
            abs(row[0] - time) < 1e-7 and row[3] >= 0,
            "Incorrect Project Chrono time or hinge displacement",
        )
        angle_error = max(angle_error, abs(row[1] - angle))
        speed_error = max(speed_error, abs(row[2] - speed))
        drift = max(drift, row[3])
    require(
        angle_error <= ref[-1][1] * 0.001
        and speed_error <= ref[-1][2] * 0.005
        and drift <= width * 0.0001,
        "Project Chrono disagrees with the analytical motion or the hinge moved",
    )
    return {
        "Maximum angle error (deg)": math.degrees(angle_error),
        "Maximum speed error (rad/s)": speed_error,
        "Maximum hinge drift (mm)": drift * 1000,
        "Chrono final angle (deg)": math.degrees(records[-1][1]),
        "Chrono final speed (rad/s)": records[-1][2],
    }


def tip(leaf, angle):
    x, y = leaf["pivot_xy_mm"]
    a, b = leaf["closed_unit_xy"]
    th = leaf["opening_sign"] * angle
    c, s = math.cos(th), math.sin(th)
    return x + leaf["width_mm"] * (a * c - b * s), y + leaf["width_mm"] * (
        a * s + b * c
    )


def write_csv(path, leaf, case, inertia, samples, records):
    with path.open("w", encoding="utf8", newline="") as stream:
        csvout = csv.writer(stream, lineterminator="\n")
        fields = [
            "time_s",
            "opening_deg",
            "speed_rad_s",
            "acceleration_rad_s2",
            "edge_speed_m_s",
            "tip_x_mm",
            "tip_y_mm",
            "drive_work_j",
            "kinetic_j",
        ]
        if records:
            fields.extend(("chrono_deg", "chrono_rad_s", "hinge_drift_mm"))
        csvout.writerow(fields)
        for i, (t, angle, omega) in enumerate(samples):
            acceleration = (
                case["drive_torque_nm"] - case["drag_nm_s_per_rad"] * omega
            ) / inertia
            row = [
                t,
                math.degrees(angle),
                omega,
                acceleration,
                case["width_m"] * omega,
                *tip(leaf, angle),
                case["drive_torque_nm"] * angle,
                inertia * omega * omega / 2,
            ]
            if records:
                _, th, speed, drift = records[i]
                row.extend((math.degrees(th), speed, drift * 1000))
            csvout.writerow(f"{v:.12g}" for v in row)


def run(config, source, output, *, native=False):
    from .plot import render

    fields(config, "door_id density_kg_m3 drive_torque_nm drag_nm_s_per_rad target_deg")
    key = ident(config["door_id"])
    try:
        leaf = door(source, key)
    except (KeyError, TypeError, OSError, csv.Error) as exc:
        raise ValueError("Missing or invalid architectural door schedules") from exc
    target = math.radians(number(config["target_deg"], "target_deg", 1, 120))
    case = {
        "width_m": leaf["width_mm"] / 1000,
        "height_m": leaf["height_mm"] / 1000,
        "thickness_m": leaf["thickness_mm"] / 1000,
        "density_kg_m3": number(config["density_kg_m3"], "density_kg_m3", 10, 2500),
        "drive_torque_nm": number(
            config["drive_torque_nm"], "drive_torque_nm", 0.01, 500
        ),
        "drag_nm_s_per_rad": number(
            config["drag_nm_s_per_rad"], "drag_nm_s_per_rad", 0, 500
        ),
    }
    samples, mass, inertia, kinetic, loss = reference(case, target)
    payload = json.dumps(case, allow_nan=False, indent=2) + "\n"
    metrics = {
        "Time to target (s)": case["duration_s"],
        "Final opening (deg)": math.degrees(target),
        "Edge speed at target (m/s)": case["width_m"] * samples[-1][2],
        "Door mass (kg)": mass,
        "Hinge inertia (kg m²)": inertia,
        "Drive work (J)": target * case["drive_torque_nm"],
        "Final kinetic energy (J)": kinetic,
        "Viscous loss (J)": loss,
    }
    checks = {
        "Solid dimensions and opening agree": True,
        "Target reached": True,
        "Work and energy balance": True,
    }
    engine = "Analytical rigid-body rotation with viscous drag"
    records = None
    if native:
        version, records = solve(output, payload)
        metrics.update(compare(samples, records, case["width_m"]))
        checks["Revolute joint agrees with analytical trajectory"] = True
        engine = f"Project Chrono {version} / PyChrono"
    (output / "chrono-input.json").write_text(payload, encoding="utf8")
    shutil.copyfile(DRIVER, output / "chrono_door.py")
    write_csv(output / "motion.csv", leaf, case, inertia, samples, records)
    render(
        output / "plot.svg",
        leaf,
        case,
        samples,
        records,
        [tip(leaf, a) for _, a, _ in samples],
    )
    return {
        "engine": engine,
        "metrics": metrics,
        "checks": checks,
        "door": leaf,
        "assumptions": [
            f"{key} uses the full CAD door proxy as a uniform leaf at {case['density_kg_m3']:g} kg/m³.",
            f"From rest, {case['drive_torque_nm']:g} N m opens the leaf against {case['drag_nm_s_per_rad']:g} N m s/rad viscous drag.",
            "The ideal vertical hinge passes through the thickness midpoint at the selected jamb. Gravity creates no torque about it.",
        ],
        "limitations": [
            "Verify actual leaf mass, hinge position, closer resistance and opening dimensions. The CAD proxy includes no jamb gaps.",
            "The time and work are analytical values. The endpoint is an observation, without a stop, latch, collision or braking model.",
            "The tip path does not check clearances. Hinge loads, flexibility, wind and user safety require separate review.",
        ],
    }
