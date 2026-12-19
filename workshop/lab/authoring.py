"""Compile the public CAD fixtures to data for the fixed, offline Psychoscript."""

import math
import re

import numpy as np

from ..parts.catalog import require
from . import fixtures

PINS = {
    "enclosure": "132c07679ec2e286ce39e3a3f93c4b40eda449da29b3b4468c5ec6b077ac78cb",
    "workbench": "674b1104b24b1b9dd07a3c1f6af84f2fa684b88b91607945e3558791f1515c0b",
    "shed": "916ea0f7b754599d34a5178e2bd821a73ec97fb83cfd519baad222d5c9a2a183",
    "garage": "6fac81bfbbb16697760f41453a6ef9821409aae6966bfc75a458c8626c8264a8",
}

# Unitless view directions, Hero followed by Detail. Framing uses projected CAD vertices.
VIEWS = {
    "enclosure": ((0.64, -1, 0.93), (-0.34, -1, 0.51)),
    "workbench": ((0.49, -1, 0.40), (-0.62, -1, 0.45)),
    "shed": ((0.66, -1, 0.54), (-0.48, -1, 0.93)),
    "garage": ((-0.78, -1, 0.44), (1.12, -1, 0.63)),
}
COLORS = {
    "oak": [0.61, 0.35, 0.155], "walnut": [0.21, 0.074, 0.028],
    "cedar": [0.59, 0.265, 0.095], "timber": [0.47, 0.21, 0.08],
    "lagoon": [0.015, 0.17, 0.19], "concrete": [0.34, 0.35, 0.36],
    "glazing": [0.026, 0.114, 0.16], "door-set": [0.035, 0.15, 0.17],
    "roofing": [0.055, 0.102, 0.139], "cladding": [0.38, 0.175, 0.076],
    "exterior-wall": [0.77, 0.70, 0.56], "interior-wall": [0.81, 0.78, 0.72],
    "floor-assembly": [0.48, 0.39, 0.30], "guard-panel": [0.085, 0.14, 0.18],
}
WOOD = {"oak", "walnut", "cedar", "timber"}
LIGHTS = (
    ("Key", (-0.66, -0.76, 1.13), 40, 0.93, [1, 0.87, 0.73]),
    ("Fill", (0.95, -0.79, 0.61), 20, 0.82, [0.74, 0.87, 1]),
    ("Rim", (0.32, 0.85, 0.86), 37, 0.77, [1, 0.94, 0.84]),
)


def camera(points, center, size, direction, margin):
    eye = np.asarray(direction) / np.linalg.norm(direction)
    right = np.cross([0, 0, 1], eye)
    right /= np.linalg.norm(right)
    up = np.cross(eye, right)
    xy = (points - center) @ np.array([right, up]).T
    low, high = xy.min(axis=0), xy.max(axis=0)
    dx, dy = high - low
    cx, cy = (high + low) / 2
    target = center + cx * right + cy * up
    return dict(position=(target + 2.5 * size * eye).tolist(), target=target.tolist(),
                width=float(margin * max(dx, dy * 16 / 9)))


def controls(objects):
    """The workbench motion preset. Keys are frames and metres or radians."""
    result = []
    for num, keys in (
        ("02", [[7, 0], [31, -0.35], [35, -0.35], [55, -0.18], [118, -0.18], [138, 0]]),
        ("01", [[29, 0], [55, -0.43], [104, -0.43], [130, 0]]),
    ):
        parts = [k for k in objects if k.startswith(f"bay-01-drawer-{num}-")]
        require(len(parts) == 6, "Incomplete drawer assembly.")
        x, _, z, x2, _, z2 = objects[f"bay-01-drawer-{num}-face"]["bounds"]
        result.append(dict(name="Drawer " + num, parts=parts, channel="location", axis=1,
                           pivot=[(x + x2) / 2000, 0, (z + z2) / 2000], keys=keys))
    for side, sign, start, end in (("left", -1, 46, 96), ("right", 1, 54, 88)):
        leaf = "bay-04-door-" + side
        x, y, z, x2, _, z2 = objects[leaf]["bounds"]
        pivot = [(x if sign < 0 else x2) / 1000, y / 1000, (z + z2) / 2000]
        angle = sign * math.radians(88)
        result.append(dict(name="Door " + side, parts=[leaf], channel="rotation_euler", axis=2,
                           pivot=pivot, keys=[[start, 0], [start + 24, angle],
                                              [end, angle], [end + 27, 0]]))
    return result


def plan(scene, animation=False):
    """Allow only data fields used by the renderer. No script, file or project parameters."""
    name = scene["revision"]
    require(name in PINS and scene["units"] == "mm" and 0 < len(scene["objects"]) <= 256,
            "Unexpected public fixture.")
    require(not animation or name == "workbench", "Only the workbench defines motion.")
    blocks = []
    for part in scene["objects"]:
        require(re.fullmatch(r"[A-Za-z0-9_.-]{1,63}", part["id"])
                and part["id"] not in ("Hero", "Detail", "Backdrop", "Key", "Fill", "Rim"),
                "Invalid component ID.")
        block = np.asarray(part["points"], dtype=float)
        require(block.ndim == 2 and block.shape[1] == 3 and len(block) >= 3
                and np.isfinite(block).all() and np.abs(block).max() <= 100_000,
                "Invalid CAD vertices.")
        require(part["faces"] and all(len(face) == 3 and len(set(face)) == 3 and
                all(type(i) is int and 0 <= i < len(block) for i in face)
                for face in part["faces"]), "Invalid triangle indices.")
        blocks.append(block)
    expected = fixtures.target(scene)
    assignments = {k: ob["material"] for k, ob in expected.items()}
    materials = {}
    for key in sorted(set(assignments.values())):
        require(re.fullmatch(r"[a-z0-9-]{1,63}", key) and key != "ground", "Invalid finish.")
        materials[key] = dict(rgb=COLORS.get(key, [0.34, 0.39, 0.42]), grain=key in WOOD,
                              roughness={"glazing": 0.15, "lagoon": 0.29}.get(key, 0.46))
    points = np.concatenate(blocks) / 1000
    low, high = points.min(axis=0), points.max(axis=0)
    size = float(max(high - low))
    require(size > 0, "Empty fixture.")
    center = (low + high) / 2
    lights = {k: dict(position=(center + np.asarray(offset) * size).tolist(),
                      target=center.tolist(), watts=w * size**2, size=width * size, rgb=rgb)
              for k, offset, w, width, rgb in LIGHTS}
    hero, detail = VIEWS[name]
    cameras = {"Hero": camera(points, center, size, hero, 1.16),
               "Detail": camera(points, center, size, detail, 1.08)}
    if name == "workbench":
        cameras["Detail"] = dict(position=[-2.8, -5.4, 2.9], target=[0.88, 0.27, 0.5], width=2.85)
    if animation:
        cameras["Hero"] = dict(position=[3.55, -6.1, 3.5], target=[1.83, 0.21, 0.46], width=4.33)
    return dict(schema=1, units="m", fixture=name, count=len(expected), scale=size,
                floor=[float(center[0]), float(center[1]), float(low[2] - size * 0.00003)],
                cameras=cameras, lights=lights, materials=materials, assignments=assignments,
                controls=controls(expected) if animation else [])
