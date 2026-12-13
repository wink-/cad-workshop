"""Paired cold process trials. Both arms receive identical frozen Blender inputs."""

import json
import platform
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

from .. import core
from ..parts.catalog import require
from ..review.records import sha
from . import fixtures, release, station


def order(i, j):
    return station.ENGINES if (i + j) % 2 == 0 else station.ENGINES[::-1]


def protocol():
    return {
        "suite": "workshop-render-18.1",
        "scenes": list(fixtures.CASES),
        "size": station.SIZE,
        "samples": station.SAMPLES,
        "threads": 4,
        "seed": 18,
        "backend": "CYCLES",
        "max_bounds_error_mm": 0.01,
        "min_ssim": 0.95,
        "max_mae": 8,
        "min_std": 8,
        "views": ["first", "warm"],
        "slowdown_review_pct": 10,
    }


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf8")


def run(kit, root, device, repeats, blender=None, frozen=None):
    require(
        platform.system() == "Linux" and platform.machine() == "x86_64",
        "Benchmarks require Linux x86-64.",
    )
    require(
        device in station.DEVICES and 2 <= repeats <= 8,
        "Choose a supported device and 2 to 8 repeats.",
    )
    require(
        not root.exists() and not root.is_symlink(), "Choose a new trial directory."
    )
    require(
        all(shutil.which(cmd) for cmd in ["bwrap", "openssl", "tar", "zstd"]),
        "Install bubblewrap, OpenSSL 3, tar and zstd.",
    )
    require(
        blender or Path("/usr/bin/blender").is_file(),
        "Install Blender or supply a dedicated --blender-dir.",
    )
    data = {
        "protocol": protocol(),
        "device": device,
        "gpu": station.gpu_info(device),
        "repeats": repeats,
        "created": datetime.now(UTC).isoformat(),
        "candidate": release.VERSION,
        "artifact_sha256": release.DIGEST,
        "scenes": {},
        "trials": [],
    }
    data["drivers"] = {
        file: sha((core.ROOT / "integrations" / file).read_bytes())
        for file in ("live.py", "lab_worker.py", "lab_blender.py")
    }
    failed = False
    with release.distribution(kit) as dist:
        root.mkdir(parents=True)
        write(root / "campaign.json", data)
        if frozen is not None:
            fixtures.frozen(frozen, root)
        for name in fixtures.CASES:
            print("Preparing", name, file=sys.stderr, flush=True)
            folder = root / name
            if frozen is None:
                scene = fixtures.generate(name, folder)
                expected = fixtures.target(scene)
                prep = station.prepare(folder, expected, device, blender)
            else:
                expected = fixtures.target(
                    json.loads((folder / "live.json").read_bytes())
                )
                prep = {"wall_s": None}
            data["scenes"][name] = {
                "objects": len(expected),
                "source": sha((folder / "source.blend").read_bytes()),
                "mesh": sha((folder / "live.json").read_bytes()),
                "prepare_s": prep["wall_s"],
            }
            write(root / "campaign.json", data)
        for j in range(repeats):
            for i, name in enumerate(fixtures.CASES):
                folder = root / name
                for arm in order(i, j):
                    key = f"{name}/{j + 1}-{arm}"
                    dest = root / key
                    result = station.trial(folder, dest, arm, device, dist, blender)
                    row = {
                        "key": key,
                        "files": {
                            p.name: sha(p.read_bytes()) for p in sorted(dest.iterdir())
                        },
                    }
                    data["trials"].append(row)
                    write(root / "campaign.json", data)
                    print(
                        key,
                        result["exit"],
                        result.get("wall_s", "timeout"),
                        file=sys.stderr,
                        flush=True,
                    )
                    if result["exit"]:
                        failed = True
                        print(
                            "Check", key + "/process.json", file=sys.stderr, flush=True
                        )
                        if device != "CPU":
                            break
                if device != "CPU" and failed:
                    break
            if device != "CPU" and failed:
                break
    return not failed
