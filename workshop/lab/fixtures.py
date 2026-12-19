"""Build only fixed, public examples through the existing CAD and live-view pipelines."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, intent
from ..parts.catalog import require
from ..review import model, records

CASES = ("enclosure", "workbench", "shed", "garage")


def source(name):
    require(name in CASES, "Unknown lab scene.")
    if name == "shed":
        from ..buildings.starter import starter

        return starter(name, "in").encode()
    family = {"enclosure": "custom", "garage": "architecture", "workbench": "wood"}[name]
    return records.regular(core.ROOT / "examples" / family / (name + ".toml")).read_bytes()


def generate(name, dest, *, source_sha256=None):
    raw = source(name)
    if source_sha256 is not None:
        require(records.sha(raw) == source_sha256, "Public fixture changed.")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.mkdir()
        (path / "design.toml").write_bytes(raw)
        core.workflow(records.kind_of(path)).build(path)
        rec = records.read(path)
        intent.checked(rec)
        model.publish_live(path, False, name == "shed")
        handoff = json.loads((path / "out/live.json").read_bytes())
        # Publish only the display geometry and material metadata. No native master.
        for obj in handoff["objects"]:
            del obj["brep"]
        handoff.pop("report")
        handoff["revision"] = name
        dest.mkdir()
        (dest / "live.json").write_text(
            json.dumps(handoff, separators=(",", ":")), encoding="utf8"
        )
        return handoff


def target(scene):
    result = {}
    for obj in scene["objects"]:
        axes = list(zip(*obj["points"]))
        result[obj["id"]] = {
            "vertices": len(obj["points"]),
            "faces": len(obj["faces"]),
            "bounds": [fn(a) for fn in (min, max) for a in axes],
            "material": material(scene["revision"], obj),
        }
    require(
        len(result) == len(scene["objects"]) > 0,
        "Duplicate or missing CAD identifiers.",
    )
    return result


def material(name, obj):
    if obj.get("material"):
        return obj["material"]
    if name == "enclosure":
        return "lagoon"
    if name == "shed":
        return "cedar"
    role = obj["role"].lower()
    if "top" in role:
        return "walnut"
    if any(k in role for k in ("door", "drawer", "front")):
        return "lagoon"
    return "oak"


# This optional portable fixture pack contains only the four public examples.
# Never accept an arbitrary project file or a user-provided replacement pin.
REFERENCE = "5ef55265e91e433a2345f03b750fc1e7352157099ad4915fe30793f8e4d1e471"


def frozen(source, dest):
    records.regular(source, True)
    hashes = {}
    for name in CASES:
        hashes[name] = []
        sub = records.regular(source / name, True)
        (dest / name).mkdir()
        for filename in ("source.blend", "live.json"):
            file = records.regular(sub / filename)
            require(0 < file.stat().st_size < 10_000_000, "Oversize reference file.")
            raw = file.read_bytes()
            hashes[name].append(records.sha(raw))
            (dest / name / filename).write_bytes(raw)
    require(
        intent.digest(hashes) == REFERENCE,
        "Unrecognized frozen fixtures. Do not substitute custom Blender files.",
    )
