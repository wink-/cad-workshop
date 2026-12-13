"""Paired CPU vs accelerator trials. No candidate kit or project input."""

import hashlib
import json
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from .. import apps, core, intent
from ..parts.catalog import require
from ..review.records import regular, sha
from . import campaign, fixtures, inventory, score, stock


def executable():
    path = apps.locate("blender")
    require(path, "Install stock Blender with cad apps render --install.")
    return Path(path).resolve()


def binary_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def driver_digests():
    return {
        name: sha((core.ROOT / "integrations" / name).read_bytes())
        for name in ("live.py", "lab_worker.py", "lab_blender.py")
    }


def plan(device, repeats):
    require(
        device in stock.BACKENDS[1:] and type(repeats) is int and 2 <= repeats <= 8,
        "Choose a supported accelerator and 2 to 8 repeats.",
    )
    for j in range(repeats):
        for i, name in enumerate(fixtures.CASES):
            for arm in campaign.order(i, j):
                yield name, j + 1, "CPU" if arm == "blender" else device


def destination(root):
    root = root.resolve()
    require(
        not root.is_relative_to(core.ROOT.resolve()),
        "Keep device evidence outside this checkout.",
    )
    require(not root.exists(), "Choose an unused output directory.")
    return root


def output(root):
    root = destination(root)
    root.mkdir(parents=True)
    return root


def scene(exe, root, name):
    folder = root / name
    expected = fixtures.target(fixtures.generate(name, folder))
    stock.prepare(exe, folder, expected)
    return {
        "objects": len(expected),
        "source": sha((folder / "source.blend").read_bytes()),
        "mesh": sha((folder / "live.json").read_bytes()),
    }


def run(root, device, repeats):
    exe = executable()
    order = list(plan(device, repeats))
    root = output(root)
    data = {
        "suite": "stock-cycles-1",
        "protocol": campaign.protocol(),
        "device": device,
        "repeats": repeats,
        "created": datetime.now(UTC).isoformat(),
        "inventory": inventory.discover(),
        "os_release": platform.version(),
        "blender_sha256": binary_digest(exe),
        "drivers": driver_digests(),
        "scenes": {},
        "trials": [],
    }
    manifest = root / "campaign.json"
    campaign.write(manifest, data)
    for name in fixtures.CASES:
        print("Preparing", name, file=sys.stderr, flush=True)
        data["scenes"][name] = scene(exe, root, name)
        campaign.write(manifest, data)
    for name, number, backend in order:
        key = f"{name}/{number}-{backend}"
        require(
            binary_digest(exe) == data["blender_sha256"],
            "Blender changed during campaign.",
        )
        state = stock.trial(exe, root / name, root / key, backend)
        data["trials"].append({"key": key, "files": stock.digests(root / key)})
        campaign.write(manifest, data)
        print(key, state["exit"], state["wall_s"], file=sys.stderr, flush=True)


def aggregate(pairs, arms):
    summary = score.aggregate(pairs, arms)
    valid = [pair for pair in pairs if pair["ok"]]
    if valid:
        for metric in ("system_used_mib", "busy_pct", "used_mib"):
            summary[metric] = {}
            for arm in arms:
                values = [pair[arm]["metrics"][metric] for pair in valid]
                summary[metric][arm] = (
                    round(median(values), 3)
                    if all(score.finite(v) for v in values)
                    else None
                )
    return summary


def assess(root):
    data = intent.read(regular(root, True) / "campaign.json")
    require(
        data["suite"] == "stock-cycles-1" and data["protocol"] == campaign.protocol(),
        "Unsupported stock Blender campaign.",
    )
    device = data["device"]
    arms = ("CPU", device)
    order = list(plan(device, data["repeats"]))
    rows = data["trials"]
    keys = [f"{name}/{n}-{arm}" for name, n, arm in order]
    require(
        [r["key"] for r in rows] == keys[: len(rows)], "Unexpected device trial order."
    )
    expected = {}
    for name in fixtures.CASES:
        folder = regular(root / name, True)
        entry = data["scenes"][name]
        score.load(folder, "source.blend", entry["source"], 80_000_000)
        mesh = json.loads(score.load(folder, "live.json", entry["mesh"], 16_000_000))
        require(
            mesh["revision"] == name and mesh["units"] == "mm", "Wrong scene or units."
        )
        expected[name] = fixtures.target(mesh)
        require(len(expected[name]) == entry["objects"], "Unexpected component count.")
    pairs = []
    versions = set()
    for i in range(0, len(rows), 2):
        name, number, _ = order[i]
        pair = {"case": name, "round": number, "images": {}}
        frames = {}
        for offset, row in enumerate(rows[i : i + 2]):
            arm = order[i + offset][2]
            pair[arm], frames[arm] = stock.evaluate(
                regular(root / row["key"], True),
                expected[name],
                arm,
                data["scenes"][name]["source"],
                row["files"],
                system=data["inventory"]["os"],
            )
            if "version" in pair[arm]:
                versions.add(pair[arm]["version"])
        if all(frames.get(arm) for arm in arms):
            pair["images"] = {
                view: score.compare_frames(frames["CPU"][view], frames[device][view])
                for view in stock.VIEWS
            }
        pair["ok"] = all(pair.get(a, {}).get("ok") for a in arms) and all(
            v["ok"] for v in pair["images"].values()
        )
        pairs.append(pair)
    require(len(versions) <= 1, "Mixed stock Blender versions.")
    passed = sum(pair["ok"] for pair in pairs)
    return {
        "status": "passed" if passed == len(order) // 2 else "blocked",
        "passed_pairs": passed,
        "requested_pairs": len(order) // 2,
        "device": device,
        "version": next(iter(versions), None),
        "manifest_sha256": intent.digest(data),
        "summary": aggregate(pairs, arms),
        "by_case": {
            case: aggregate([p for p in pairs if p["case"] == case], arms)
            for case in fixtures.CASES
        },
        "pairs": pairs,
    }
