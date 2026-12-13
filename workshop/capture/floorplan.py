"""Recover an editable, closed orthogonal wall network from a calibrated raster.

Pixel coordinates refer to pixel edges, with the upper-left corner at (0, 0).
All inference stays in that coordinate frame until the final conversion to mm.
"""

import json
import math
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import numpy as np
from shapely.ops import polygonize, unary_union

from .. import core
from ..plans.annotations import annotations
from ..plans.model import PAPERS, check, number, parse
from ..plans.sheet import frame
from .image import gray_image


def sample(path):
    """Write a 600 × 400 px, three-room synthetic plan inside a blank margin."""
    image = np.full((480, 680), 255, np.uint8)
    image[40:440, 40:640] = 0
    image[50:430, 50:630] = 255
    image[50:430, 390:400] = 0
    image[232:240, 400:630] = 0
    image[430:440, 105:180] = 255
    image[295:365, 390:400] = 255
    image[118:188, 390:400] = 255
    image[40:50, 155:280] = 255
    image[44:46, 155:280] = 0  # A lighter glazing mark across a possible opening.
    ok, encoded = cv2.imencode(".png", image)
    check(ok, "Could not encode example scan")
    with Path(path).open("xb") as stream:
        stream.write(encoded.tobytes())


def _ink(path, invert, threshold):
    check(
        threshold is None or type(threshold) in (int, float) and 0 <= threshold <= 255,
        "Use a grayscale threshold from 0 to 255",
    )
    gray = gray_image(path, invert)
    check(min(gray.shape) >= 32, "Use a higher-resolution plan scan")
    mode = cv2.THRESH_BINARY if invert else cv2.THRESH_BINARY_INV
    if threshold is None:
        mode |= cv2.THRESH_OTSU
    cutoff, ink = cv2.threshold(gray, threshold or 0, 1, mode)
    check(
        ink.any() and ink.mean() < 0.60,
        "Expected dark walls on a light background. Check --invert, threshold and crop.",
    )
    transitions = np.count_nonzero(ink[1:] != ink[:-1]) + np.count_nonzero(
        ink[:, 1:] != ink[:, :-1]
    )
    check(
        transitions < 1_000_000,
        "Too much texture. Crop and simplify the plan background.",
    )
    return ink, int(cutoff)


@dataclass(frozen=True)
class _Run:
    # Increasing image coordinates. For a vertical run lo and hi are Y values.
    vertical: bool
    center: float
    lo: float
    hi: float
    thickness: float

    @property
    def span(self):
        return self.hi - self.lo

    @property
    def ends(self):
        if self.vertical:
            return (self.center, self.hi), (self.center, self.lo)
        return (self.lo, self.center), (self.hi, self.center)


def _strokes(mask, vertical):
    """Open along the wall direction to suppress thin perpendicular intersections."""
    ink = mask.T if vertical else mask
    # Close isolated pinholes along the stroke, but retain the original pixels
    # for the support check and opening measurements below.
    ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((1, 3), np.uint8))
    shorter = min(ink.shape)
    strokes = []
    # A wider second pass can separate heavy walls that fused in the first pass.
    for fraction in (0.055, 0.14):
        length = max(9, round(shorter * fraction)) | 1
        opened = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, length), np.uint8))
        contours, _ = cv2.findContours(
            opened, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            if w < length or h >= length or w < 1.6 * h:
                continue
            # Reject small spurs and characters attached to an otherwise solid band.
            patch = opened[y : y + h, x : x + w]
            full = np.flatnonzero(patch.sum(axis=1) >= 0.55 * w)
            if not len(full):
                continue
            top, bottom = int(full[0]), int(full[-1] + 1)
            if bottom - top > 1.4 * len(full):
                continue
            run = _Run(vertical, y + (top + bottom) / 2, x, x + w, bottom - top)
            if not any(
                abs(r.center - run.center) <= max(1, run.thickness * 0.25)
                and min(r.hi, run.hi) - max(r.lo, run.lo) > 0.8 * min(r.span, run.span)
                for r in strokes
            ):
                strokes.append(run)
            check(
                len(strokes) < 512,
                "Too many line fragments. Crop to a single unannotated floor plan.",
            )
    return strokes


def _cross(a, b):
    """An intersection supported by both strokes, allowing for square wall ends."""
    return (
        a.vertical != b.vertical
        and a.lo - b.thickness / 2 - 1 <= b.center <= a.hi + b.thickness / 2 + 1
        and b.lo - a.thickness / 2 - 1 <= a.center <= b.hi + a.thickness / 2 + 1
    )


def _merge(runs):
    """Bridge bounded gaps only when there is ink on both sides of the gap."""
    result = []
    for r in sorted(runs, key=lambda s: (s.vertical, s.lo, s.center)):
        for i, a in enumerate(result):
            if (
                r.vertical != a.vertical
                or abs(r.center - a.center) > 0.3 * min(r.thickness, a.thickness) + 0.5
            ):
                continue
            gap = r.lo - a.hi
            if gap > 0.75 * (a.span + r.span):
                continue
            # Two genuine corners at an inset should stay two independent walls.
            if gap > max(a.thickness, r.thickness):
                left = any(
                    _cross(a, b) and abs(a.hi - b.center) <= b.thickness / 2 + 1
                    for b in runs
                )
                right = any(
                    _cross(r, b) and abs(r.lo - b.center) <= b.thickness / 2 + 1
                    for b in runs
                )
                if left and right:
                    continue
            ref = a if a.span >= r.span else r
            result[i] = replace(ref, lo=a.lo, hi=max(a.hi, r.hi))
            break
        else:
            result.append(r)
    return result


def _explained(ink, viable, network):
    """Do not calibrate a small closed fragment as if it were the whole plan."""

    def regions(runs):
        out = np.zeros_like(ink)
        for run in runs:
            rows = out.T if run.vertical else out
            top, bottom = (
                round(run.center - run.thickness / 2),
                round(run.center + run.thickness / 2),
            )
            rows[top:bottom, math.floor(run.lo) : math.ceil(run.hi)] = 1
        return out

    observed = regions(viable) & ink
    return np.count_nonzero(observed & regions(network)) / max(
        1, np.count_nonzero(observed)
    )


def _network(ink):
    strokes = _strokes(ink, False) + _strokes(ink, True)
    check(
        len(strokes) >= 4,
        "No closed wall network. Use a clear, upright orthogonal scan.",
    )
    # The area-weighted median estimates dominant stroke weight, without relying
    # on foreground color or a nominal building-wall thickness.
    ranked = sorted(strokes, key=lambda r: r.thickness)
    weights = np.cumsum([r.span * r.thickness for r in ranked])
    dominant = ranked[np.searchsorted(weights, weights[-1] / 2)].thickness
    viable = [r for r in strokes if r.thickness >= dominant * 0.28]
    merged = _merge(viable)
    check(
        len(merged) <= 180,
        "Too many potential walls. Crop the scan and remove annotations.",
    )
    links = {r: {s for s in merged if _cross(r, s)} for r in merged}
    # Remove dangling fragments to a fixed point. A supported T-junction can
    # terminate in the middle of its host. Do not turn an open outline into a box.
    while True:
        dead = {
            r for r, crosses in links.items() if len({s.center for s in crosses}) < 2
        }
        if not dead:
            break
        links = {r: crosses - dead for r, crosses in links.items() if r not in dead}
    check(
        links,
        "Cannot close the visible wall runs. Straighten the scan and include all corners.",
    )
    unseen = set(links)
    groups = []
    while unseen:
        todo = [unseen.pop()]
        group = set(todo)
        while todo:
            found = links[todo.pop()] & unseen
            group.update(found)
            unseen -= found
            todo.extend(found)
        groups.append(group)
    groups.sort(key=lambda group: -sum(r.span * r.thickness for r in group))
    if len(groups) > 1:
        weights = [sum(r.span * r.thickness for r in g) for g in groups]
        check(
            weights[1] < 0.5 * weights[0],
            "Multiple substantial closed outlines. Crop to one floor plan.",
        )
    network = []
    tails = 0
    for run in groups[0]:
        cuts = [s.center for s in links[run]]
        lo, hi = min(cuts), max(cuts)
        if max(lo - run.lo, run.hi - hi) > 1.5 * run.thickness + 1:
            tails += 1
        network.append(replace(run, lo=lo, hi=hi))
    check(len(network) <= 100, "Over 100 traced walls. Crop to a cleaner single plan.")
    coverage = _explained(ink, viable, network)
    check(
        coverage >= 0.65,
        "The closed trace misses substantial wall strokes. Straighten and crop to one complete plan.",
    )
    network.sort(
        key=lambda r: (r.vertical, r.center if r.vertical else -r.center, r.lo)
    )
    telemetry = {
        "retained_ink_fraction": round(coverage, 4),
        "discarded_runs": len(strokes) - len(viable) + len(merged) - len(network),
        "trimmed_runs": tails,
        "discarded_clusters": len(groups) - 1,
    }
    return network, telemetry


def _calibrate(runs, width_mm, mm_per_px, wall_mm):
    """Treat every wall as a centered band with square caps, as the model does."""

    def extent(thickness):
        points = [(x, y, thickness(r) / 2) for r in runs for x, y in r.ends]
        return [
            min(x - t for x, y, t in points),
            min(y - t for x, y, t in points),
            max(x + t for x, y, t in points),
            max(y + t for x, y, t in points),
        ]

    if wall_mm is None:
        bounds = extent(lambda r: r.thickness)
        scale = mm_per_px or width_mm / (bounds[2] - bounds[0])
    else:
        if width_mm is not None:
            check(
                width_mm > wall_mm, "The outside width must exceed the wall thickness"
            )
            a, _, b, _ = extent(lambda r: 0)
            scale = (width_mm - wall_mm) / (b - a)
        else:
            scale = mm_per_px
        bounds = extent(lambda r: wall_mm / scale)
    check(
        math.isfinite(scale) and scale > 0 and all(math.isfinite(v) for v in bounds),
        "Invalid scale or wall thickness for this image",
    )
    return float(scale), bounds


def _gaps(mask, run, key, scale):
    """Measure weak spans across the original stroke, including thin glazing marks."""
    image = mask.T if run.vertical else mask
    low, high = (
        round(run.center - run.thickness / 2),
        round(run.center + run.thickness / 2),
    )
    start, end = math.floor(run.lo), math.ceil(run.hi)
    support = image[low:high, start:end].mean(axis=0) >= 0.55
    check(
        support.mean() >= 0.50,
        f"Weak evidence along {key}. Crop or straighten the scan.",
    )
    changes = np.flatnonzero(np.diff(np.r_[False, ~support, False]))
    result = []
    for a, b in changes.reshape(-1, 2):
        lo, hi = max(run.lo, start + int(a)), min(run.hi, start + int(b))
        if hi - lo < max(2, 0.35 * run.thickness):
            continue
        gap = replace(run, lo=lo, hi=hi)
        first, last = gap.ends
        offset = (run.hi - hi if run.vertical else lo - run.lo) * scale
        result.append(
            {
                "wall": key,
                "offset_mm": round(offset, 4),
                "width_mm": round((hi - lo) * scale, 4),
                "start_px": list(first),
                "end_px": list(last),
            }
        )
    return sorted(result, key=lambda r: r["offset_mm"]), round(float(support.mean()), 4)


def _sheet(data):
    plan = parse(data)
    # Check topology independently of wall thickness. A large override can
    # swallow a narrow room while leaving an apparently valid outer footprint.
    axes = unary_union([w.axis for w in plan.walls.values()])
    check(
        sum(1 for _ in polygonize(axes)) == len(plan.rooms),
        "Wall thickness changed the room count. Check --wall-mm, the crop and close parallel strokes.",
    )
    # Keep the source readily editable, including placeholder label anchors.
    data["rooms"] = [
        {"name": r.name, "at": [round(v, 6) for v in r.at]} for r in plan.rooms
    ]
    x, y, u, v = plan.bounds
    for paper in ("a3", "a2", "arch-d"):
        width, height = PAPERS[paper]
        minimum = max((u - x) / (width - 93), (v - y) / (height - 52))
        for denominator in (
            1,
            2,
            5,
            10,
            15,
            20,
            25,
            30,
            40,
            50,
            60,
            75,
            100,
            125,
            150,
            200,
            250,
            300,
            400,
            500,
            750,
            1000,
        ):
            if denominator < minimum:
                continue
            trial = replace(plan, paper=paper, scale=denominator)
            try:
                frame(trial, annotations(trial))
            except ValueError:
                continue
            data.update(paper=paper, scale=denominator)
            return
    raise ValueError(
        "Cannot fit the traced plan and room labels. Check for stray strokes or scale errors."
    )


def _encode(data, gaps):
    lines = [
        "# Traced concept. Reconcile every wall and opening with site measurements."
    ]
    for key, value in data.items():
        if isinstance(value, list):
            continue
        lines.append(f"{key} = {json.dumps(value)}")
    lines += ["", "# Directed wall centerlines in mm. +X east, +Y north."]
    for key in ("walls", "rooms"):
        lines.append(f"{key} = [")
        for row in data[key]:
            fields = ", ".join(f"{k} = {json.dumps(v)}" for k, v in row.items())
            lines.append("  { " + fields + " },")
        lines.append("]")
    lines += [
        "",
        "# Review these weak spans. Confirm type, width, height and handing before cutting openings.",
    ]
    for gap in gaps:
        lines.append(
            f"# {gap['wall']}  offset {gap['offset_mm']} mm  width {gap['width_mm']} mm"
        )
    lines += ["doors = []", "windows = []", "dimensions = []"]
    return "\n".join(lines) + "\n"


def trace(
    path,
    *,
    name,
    width_mm=None,
    mm_per_px=None,
    invert=False,
    threshold=None,
    wall_mm=None,
):
    """Return plan TOML and trace metadata. Does not modify the input or project."""
    check(
        isinstance(name, str) and type(invert) is bool,
        "Use a project name and a boolean invert flag",
    )
    core.valid_name(name)
    check(
        (width_mm is None) != (mm_per_px is None),
        "Supply exactly one of --width-mm or --mm-per-px",
    )
    for value in (width_mm, mm_per_px, wall_mm):
        if value is not None:
            number(value)
    mask, cutoff = _ink(path, invert, threshold)
    runs, telemetry = _network(mask)
    scale, bounds = _calibrate(runs, width_mm, mm_per_px, wall_mm)
    left, top, right, bottom = bounds

    def model(point):
        x, y = point
        return [round((x - left) * scale, 6), round((bottom - y) * scale, 6)]

    data = {
        "name": name,
        "kind": "plan",
        "title": "Traced plan - verify openings",
        "revision": "01",
        "units": "mm",
        "paper": "a3",
        "scale": 50,
        "walls": [],
    }
    counters = {"H": 0, "V": 0}
    gaps = []
    support = {}
    for run in runs:
        axis = "V" if run.vertical else "H"
        counters[axis] += 1
        key = axis + str(counters[axis])
        a, b = run.ends
        thick = wall_mm if wall_mm is not None else round(run.thickness * scale, 6)
        data["walls"].append(
            {"id": key, "start": model(a), "end": model(b), "thickness": thick}
        )
        missing, support[key] = _gaps(mask, run, key, scale)
        gaps.extend(missing)
    _sheet(data)
    text = _encode(data, gaps)
    plan = parse(tomllib.loads(text))
    frame(plan, annotations(plan))
    notes = [
        "Concept trace. Check the overlay, outside dimensions, wall faces and room labels against the source and site.",
        "Only joined horizontal and vertical strokes were modeled. Text, symbols, diagonal lines and freestanding details may be omitted.",
        "All walls remain continuous. Review every possible opening, height, sill, hinge and swing before adding doors or windows.",
        "Wall thickness is a uniform override."
        if wall_mm is not None
        else "Wall thicknesses come from visible stroke widths. Verify actual thicknesses.",
    ]
    if gaps:
        notes.append(
            f"{len(gaps)} weak spans were bridged. Check the gap list for possible openings or scanning defects."
        )
    if telemetry["discarded_runs"] or telemetry["trimmed_runs"]:
        notes.append(
            f"Discarded {telemetry['discarded_runs']} disconnected or thin runs and trimmed {telemetry['trimmed_runs']} long tails. Inspect the overlay."
        )
    if telemetry["retained_ink_fraction"] < 0.9:
        notes.append(
            "Some long strokes lie outside the traced network. Confirm the complete calibrated width."
        )
    return text, {
        "mm_per_px": scale,
        "origin_px": [left, bottom],
        "size_px": list(mask.shape[::-1]),
        "bounds_px": bounds,
        "span_px": [right - left, bottom - top],
        "size_mm": [round((right - left) * scale, 6), round((bottom - top) * scale, 6)],
        "threshold": cutoff,
        "invert": invert,
        "wall_mm": wall_mm,
        "wall_count": len(runs),
        "room_count": len(plan.rooms),
        "support_by_wall": support,
        "gaps": gaps,
        "notes": notes,
        **telemetry,
    }
