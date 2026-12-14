"""Rebuild a prepared two-bay enclosure from restricted numeric parameters."""

import json
import re
from copy import deepcopy

import numpy as np

from .. import core, intent
from ..parts.catalog import number, require
from ..review.records import regular, sha
from . import edit_plan, mesh_assembly as mesh, scad_runtime

PROFILE = "edit-profile.json"
ROLES = ["coupon", "base", "base", "panel", "panel", "lid", "lid"]


def inputs(folder):
    src = regular(folder / "src", True)
    config = intent.decode(mesh._read(src / PROFILE, 200_000))
    require(
        isinstance(config, dict)
        and isinstance(config.get("master"), str)
        and re.fullmatch(r"[a-zA-Z0-9_-]{1,63}\.scad", config["master"]),
        "Invalid master name.",
    )
    core.valid_name(config["master"][:-5].lower())
    original = mesh._read(src / config["master"], 128 * 1024)
    manifest = mesh._read(src / "assembly.json", 65536)
    require(
        sha(original) == config["source_sha"]
        and sha(manifest) == config["manifest_sha"],
        "The original design changed. Recheck the edit profile.",
    )
    config["fingerprint"] = intent.digest(config)
    # Validate all filenames and transforms, including when an approved version
    # is active and the original manifest is used as the rebuild template.
    require(mesh._source(folder)["sha"] == sha(manifest), "Manifest changed.")
    data = intent.decode(manifest)
    require(
        [part["role"] for part in data["parts"]] == ROLES
        and isinstance(config["selectors"], list)
        and len(config["selectors"]) == 7
        and all(
            isinstance(s, str) and re.fullmatch("[a-z][a-z0-9_]{0,39}", s)
            for s in config["selectors"]
        )
        and len(set(config["selectors"])) == 7,
        "This editor requires seven distinct component selectors.",
    )
    require(
        isinstance(config["template"], str)
        and set(re.findall("@([a-z_]+)@", config["template"]))
        == set(config["defaults"]),
        "Invalid numeric template.",
    )
    edit_plan.check(config, config["defaults"])
    require(
        data["size_mm"][2] == config["defaults"]["height_mm"],
        "Profile height differs from the assembly.",
    )
    return config, data, original


def master(profile, values):
    edit_plan.check(profile, values)

    # The only substitutions are numeric literals. No prompts or model text.
    def literal(m):
        return str(values[m[1]])

    return re.sub("@([a-z_]+)@", literal, profile["template"]).encode()


def affected(before, after):
    changed = set()
    if before["height_mm"] - before["lid_mm"] != after["height_mm"] - after["lid_mm"]:
        changed.update((1, 2, 3, 4))
    for field, indices in (
        ("lid_mm", (5, 6)),
        ("vent_count", (6,)),
        ("vent_width_mm", (6,)),
        ("corner_mm", (1, 2, 5, 6)),
        ("grip_mm", (5, 6)),
        ("rear_switch", (2, 4)),
        ("gland_x_mm", (2,)),
    ):
        if before.get(field) != after.get(field):
            changed.update(indices)
    return sorted(changed)


def _placed(info, bodies):
    for p, body in zip(info["parts"], bodies, strict=True):
        if p["role"] != "coupon":
            pts = np.asarray(body["points"]) @ mesh._rotation(p) + p["offset"]
            yield pts[np.asarray(body["faces"])]


def _section(t, z):
    """Intersect horizontal planes away from mesh vertices, then apply even/odd fill."""
    from shapely import polygonize_full, get_parts, linestrings

    high = t[:, :, 2] > z
    idx = high.any(axis=1) & ~high.all(axis=1)
    if not idx.any():
        return None
    tri = t[idx]
    high = high[idx]
    mask = high != np.roll(high, -1, axis=1)
    a, b = tri[mask], np.roll(tri, -1, axis=1)[mask]
    # Interpolate both copies of a shared edge from the same end. Rounding
    # opposite traversals can split a closed ring at a half-way value.
    swap = a[:, 2] > b[:, 2]
    a[swap], b[swap] = b[swap], a[swap]
    points = (
        a[:, :2]
        + (b[:, :2] - a[:, :2]) * ((z - a[:, 2]) / (b[:, 2] - a[:, 2]))[:, None]
    )
    lines = linestrings(points.reshape(-1, 2, 2))
    rings, *errors = polygonize_full(lines)
    polys = get_parts(rings)
    require(
        len(polys) > 0 and all(g.is_empty for g in errors),
        "Could not inspect a closed cross section.",
    )
    # Polygonize emits interior rings as separate polygons. XOR the exteriors
    # to retain holes such as screw bores and open pockets.
    from shapely import Polygon
    import functools
    import operator

    return functools.reduce(operator.xor, (Polygon(p.exterior) for p in polys))


def _interference(info, bodies, values):
    # Deliberately offset from nominal surfaces. This is a sampled check.
    from itertools import combinations
    from shapely.errors import GEOSException

    tris = list(_placed(info, bodies))
    top = values["height_mm"] - values["lid_mm"]
    heights = sorted(
        set(
            [
                1.371,
                4.317,
                12.271,
                17.327,
                21.317,
                30.217,
                38.713,
                48.237,
                55.317,
                top - 6.817,
                top - 2.311,
                top - 1.273,
                top - 0.313,
                top + 1.511,
            ]
        )
    )
    worst = {}
    try:
        for z in heights:
            sections = [_section(t, z) for t in tris]
            for i, j in combinations(range(len(tris)), 2):
                a, b = sections[i], sections[j]
                if a is None or b is None or not a.intersects(b):
                    continue
                area = a.intersection(b).area
                if area > 0.01:
                    pair = f"{i + 1}/{j + 1}"
                    worst[pair] = max(worst.get(pair, 0), round(area, 4))
    except GEOSException:
        raise ValueError("Unable to check component intersections.") from None
    return worst, len(heights)


def _vents(config, values, body):
    # Sample the open slots and the solid webs using vertical rays through
    # the actual lid triangles, independent of the SCAD source dimensions.
    x, y = config["vent_origin"]
    pitch = config["vent_span_mm"] / (values["vent_count"] - 1)
    width = values["vent_width_mm"]
    tri = np.array(body["points"])[np.array(body["faces"]), :2]

    def blocked(x0):
        delta = np.roll(tri, -1, axis=1) - tri
        offset = np.array([x0, y]) - tri
        cross = delta[:, :, 0] * offset[:, :, 1] - delta[:, :, 1] * offset[:, :, 0]
        return bool(((cross > 1e-8).all(axis=1) | (cross < -1e-8).all(axis=1)).any())

    y = number(y, "Grille Y") + 0.01317
    for k in range(values["vent_count"]):
        left = number(x, "Grille X") + pitch * k
        require(
            all(not blocked(left + d) for d in (0.04, width / 2, width - 0.04))
            and blocked(left - 0.04)
            and blocked(left + width + 0.04),
            "The rebuilt slots do not match the planned vent openings.",
        )


def inspect(config, old, values, before, after, previous, bodies, *, restoring=False):
    web = edit_plan.check(config, values)
    height = values["height_mm"]
    base = height - values["lid_mm"]
    rise = base - (old["height_mm"] - old["lid_mm"])
    for i, (a, b) in enumerate(zip(before["parts"], after["parts"], strict=True)):
        expected = np.array(a["size_mm"], dtype=float)
        if i in (1, 2):
            expected[2] += rise
        elif i in (3, 4):
            expected[1] += rise
        elif i in (5, 6):
            expected[2] += values["lid_mm"] - old["lid_mm"]
            require(abs(b["offset"][2] - height) < 0.001, "Incorrect lid position.")
        require(
            np.allclose(b["size_mm"], expected, rtol=0, atol=0.002),
            f"Unexpected size of {b['label']}.",
        )
    require(
        before["parts"][0]["sha256"] == after["parts"][0]["sha256"],
        "The reference coupon changed.",
    )
    _vents(config, values, bodies[6])
    old_overlap, _ = _interference(before, previous, old)
    overlap, count = _interference(after, bodies, values)
    require(
        restoring
        or all(
            area <= old_overlap.get(pair, 0) + 0.02 for pair, area in overlap.items()
        ),
        "The preview increased a sampled component overlap. Try a different change.",
    )
    warnings = [
        "Physical fit, clearances between samples, electronics, fasteners, thermal performance and slicing still need review."
    ]
    if overlap:
        labels = [part["label"] for part in after["parts"] if part["role"] != "coupon"]
        for pair, area in overlap.items():
            a, b = (labels[int(i) - 1] for i in pair.split("/"))
            warnings.append(
                f"Sampled overlap between {a} and {b} reaches {area:g} mm². Verify fit."
            )
    if values.get("rear_switch"):
        warnings.append(
            "Confirm switch depth, accessibility, rear wiring and panel labeling before printing."
        )
    if values["lid_mm"] != config["defaults"]["lid_mm"]:
        warnings.append("Review screw length and engagement for the changed lid.")
    return dict(web_mm=web, sections=count, overlap=overlap, warnings=warnings)


def rebuild(current_folder, dest, config, data, old, values, before):
    source = master(config, values)
    manifest = deepcopy(data)
    height = values["height_mm"]
    manifest["size_mm"][2] = height
    changed = affected(old, values)
    require(changed, "Change a supported parameter.")
    selectors = config["selectors"]
    compiled = scad_runtime.compile_parts(source, [selectors[i] for i in changed])
    src = dest / "src"
    src.mkdir(parents=True)
    (src / config["master"]).write_bytes(source)
    for i, p in enumerate(manifest["parts"]):
        if p["role"] == "lid":
            p["offset"][2] = height
        if i in changed:
            buf = compiled[selectors[i]]
        else:
            buf = mesh._read(
                regular(current_folder / "src", True) / p["file"], 8_000_000
            )
            require(sha(buf) == before["parts"][i]["sha256"], "An input changed.")
        p["sha256"] = sha(buf)
        (src / p["file"]).write_bytes(buf)
    (src / "assembly.json").write_text(
        json.dumps(manifest, indent=2, allow_nan=False), encoding="utf8"
    )
    mesh.build(dest)
    after = mesh.validate(dest)
    bodies = mesh.mesh(dest)
    checks = inspect(
        config, old, values, before, after, mesh.mesh(current_folder), bodies
    )
    return after, bodies, checks
