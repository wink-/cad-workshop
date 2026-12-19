"""Evaluate raw measurements and actual rendered frames separately from the workers."""

import json
import math
import struct
from statistics import median

import cv2
import numpy as np

from .. import intent, vet
from ..parts.catalog import require
from ..review.records import regular, sha
from . import campaign, fixtures, release, station

IDENTITY = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
METRICS = (
    "startup",
    "preview",
    "first_render",
    "warm_render",
    "iteration",
    "restore",
    "inspect",
    "rss_mib",
    "wall",
)


def image(data, *, size=None):
    expected_size = list(station.SIZE if size is None else size)
    require(
        data[:16] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"
        and len(data) > 32
        and list(struct.unpack(">II", data[16:24])) == expected_size,
        "Wrong PNG dimensions or signature.",
    )
    frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    require(frame is not None, "Unreadable image.")
    return frame


def compare_frames(a, b):
    # Standard local luminance SSIM, Gaussian kernel with sigma 1.5.
    def gray(frame):
        return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float64)

    def blur(x):
        return cv2.GaussianBlur(x, (11, 11), 1.5)

    u, v = gray(a), gray(b)
    x, y = blur(u), blur(v)
    var = blur(u * u) - x * x + blur(v * v) - y * y
    cov = blur(u * v) - x * y
    similarity = ((2 * x * y + 6.5025) * (2 * cov + 58.5225)) / (
        (x * x + y * y + 6.5025) * (var + 58.5225)
    )
    ssim = float(np.mean(similarity[5:-5, 5:-5]))
    mae = float(cv2.absdiff(a, b).mean())
    return {
        "ssim": round(ssim, 6),
        "mae": round(mae, 4),
        "ok": ssim >= campaign.protocol()["min_ssim"]
        and mae <= campaign.protocol()["max_mae"],
    }


def finite(v):
    return type(v) in (float, int) and math.isfinite(v)


def geometry(expected, scene):
    got = scene["objects"]
    lost = sorted(set(expected) - set(got))
    extra = sorted(set(got) - set(expected))
    failures = []
    error = 0
    for k in sorted(expected.keys() & got.keys()):
        before, after = expected[k], got[k]
        bounds = after["bounds"]
        require(
            len(bounds) == 6 and all(finite(v) for v in bounds),
            "Invalid component bounds.",
        )
        delta = max(abs(a - b) for a, b in zip(before["bounds"], bounds, strict=True))
        error = max(error, delta)
        if (
            delta > campaign.protocol()["max_bounds_error_mm"]
            or any(
                before[field] != after[field]
                for field in ("material", "faces", "vertices")
            )
            or after.get("transform", IDENTITY) != IDENTITY
        ):
            failures.append(k)
    return {
        "missing": lost,
        "extra": extra,
        "changed": failures,
        "count": len(got),
        "max_error_mm": round(error, 8),
        "ok": not (lost or extra or failures) and scene["units"] == "METRIC",
    }


def device_ok(receipt, device, *, samples=None):
    expected_samples = station.SAMPLES if samples is None else samples
    for view in ("first", "warm"):
        result = receipt[view]
        if result.get("device") != device or result.get("samples") != expected_samples:
            return False
        if device != "CPU":
            sample = receipt.get("telemetry", {}).get(view + "_render", {})
            if not (
                sample.get("samples", 0) > 0
                and finite(sample.get("busy_pct"))
                and sample["busy_pct"] > 0
                and finite(sample.get("used_mib"))
                and sample["used_mib"] > 0
            ):
                return False
            if any("fallback" in str(w).lower() for w in result.get("warnings", [])):
                return False
    return True


def evaluate(receipt, arm, device, expected, frames, seconds, *, stock_log=None, samples=None):
    require(receipt["engine"] == arm, "Mixed renderer receipts.")
    if arm == "baku":
        require(
            receipt["cli"].startswith("ba " + release.VERSION + " ")
            and receipt["version"] == "5.3.0",
            "Unrecognized Baku runtime.",
        )
    ms = receipt["ms"]
    require(
        all(finite(t) and 0 <= t <= 240000 for t in ms.values())
        and finite(seconds)
        and seconds > 0
        and finite(receipt["peak_rss_kib"])
        and receipt["peak_rss_kib"] > 0,
        "Invalid measurement.",
    )
    geometry_result = geometry(expected, receipt["scene"])
    checks = {
        "geometry": geometry_result["ok"],
        "backend": device_ok(receipt, device, samples=samples),
        "recovery": receipt["edit"] == "Detail"
        and receipt["changed"] == "Hero"
        and receipt["recovered"] == "Detail",
        "saved_camera": receipt["scene"]["camera"] == "Detail",
        "nonblank": all(
            cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).std() >= campaign.protocol()["min_std"]
            for im in frames.values()
        ),
        "view_change": cv2.absdiff(frames["first"], frames["warm"]).mean() > 2,
    }
    if stock_log is not None:
        from .stock import device_proof

        require(arm == "blender", "Stock diagnostics require Blender.")
        checks["backend"] = device_proof(receipt, device, stock_log, samples=samples)
        checks["recovery"] &= receipt["rejected"] is True
    metrics = {
        k: ms[k]
        for k in ("startup", "first_render", "warm_render", "restore", "inspect")
    }
    metrics.update(
        preview=ms["startup"] + ms["open"] + ms["first_render"],
        iteration=ms["edit"] + ms["save"] + ms["warm_render"],
        rss_mib=receipt["peak_rss_kib"] / 1024,
        wall=seconds * 1000,
    )
    return {
        "checks": {k: bool(v) for k, v in checks.items()},
        "ok": all(checks.values()),
        "geometry": geometry_result,
        "metrics": metrics,
        "version": receipt["version"],
    }


def load(folder, filename, digest, max_bytes=2_000_000):
    path = regular(folder / filename)
    require(path.stat().st_size <= max_bytes, "Oversize lab artifact.")
    raw = path.read_bytes()
    require(sha(raw) == digest, "Changed evidence in " + filename)
    return raw


def load_fixture(folder, name, mesh_digest, source_digest=None, *, expected_count=None):
    if source_digest is not None:
        load(folder, "source.blend", source_digest, 80_000_000)
    mesh = json.loads(load(folder, "live.json", mesh_digest, 16_000_000))
    require(mesh["revision"] == name and mesh["units"] == "mm", "Wrong scene or units.")
    expected = fixtures.target(mesh)
    if expected_count is not None:
        require(len(expected) == expected_count, "Unexpected component count.")
    return mesh, expected


def check_control_probe(root, digest):
    from . import hardware

    probe = intent.decode(load(regular(root / "control", True), "probe.json", digest))
    require(
        all(hardware.passed(probe["tests"].get(k)) for k in ("CPU", "HIP")),
        "Missing stock CPU/HIP control.",
    )
    return probe


def evaluate_trial(root, row, expected, scene, device):
    folder = regular(root / row["key"], True)
    arm = row["key"].split("-")[-1]
    files = row["files"]
    require(
        "process.json" in files
        and set(files) <= {"process.json", "receipt.json", "first.png", "warm.png"},
        "Invalid evidence list.",
    )
    raw = {name: load(folder, name, digest) for name, digest in files.items()}
    process = intent.decode(raw["process.json"])
    require(process["source_sha256"] == scene["source"], "Different Blender input.")
    if process["exit"] != 0:
        return {"ok": False, "failure": "Worker failed. Inspect process.json."}, {}
    receipt = intent.decode(raw["receipt.json"])
    require(receipt["status"] == "complete", "Incomplete trial.")
    frames = {v: image(raw[v + ".png"]) for v in ("first", "warm")}
    return evaluate(receipt, arm, device, expected, frames, process["wall_s"]), frames


def aggregate(pairs, engines=station.ENGINES):
    valid = [p for p in pairs if p["ok"]]
    values = {}
    if not valid:
        return values
    for metric in METRICS:
        x, y = ([p[engine]["metrics"][metric] for p in valid] for engine in engines)
        require(min(x) > 0, "Missing baseline time or memory.")
        values[metric] = {
            engines[0]: round(median(x), 3),
            engines[1]: round(median(y), 3),
            "paired_change_pct": round(
                median((b / a - 1) * 100 for a, b in zip(x, y)), 2
            ),
        }
    return values


def card(data):
    return {
        "name": "Baku",
        "schema": 1,
        "track": "render",
        "version": release.VERSION,
        "artifact_sha256": release.DIGEST,
        "protocol": intent.digest(data["protocol"]),
        "fixture_sha256": intent.digest(
            {k: v["source"] for k, v in data["scenes"].items()}
        ),
        "issued": data["created"][:10],
        "source": release.URL + "/tag/v" + release.VERSION,
        "license": "GPL-3.0-or-later",
        "scope": "External renderer only. Linux x86-64 with " + data["device"] + ".",
        "rollback": "Close the disposable process, discard its runtime and retain stock Blender.",
        "evidence": "Signed release, generated synthetic scenes and per-process receipts. Review remaining operator attestations separately.",
        "review": dict.fromkeys(vet.QUESTIONS),
    }


def assess(root, review=None):
    data = intent.read(regular(root, True) / "campaign.json")
    require(
        data["protocol"] == campaign.protocol()
        and data["artifact_sha256"] == release.DIGEST
        and data["candidate"] == release.VERSION,
        "Unsupported campaign or changed pin.",
    )
    n = data["repeats"]
    require(
        type(n) is int
        and 2 <= n <= 8
        and data["device"] in station.DEVICES
        and set(data["scenes"]) == set(fixtures.CASES),
        "Unexpected campaign plan.",
    )
    if data["device"] != "CPU":
        require(bool(data["gpu"]), "No GPU station information.")
    rows = data["trials"]
    plan = [
        f"{name}/{j + 1}-{a}"
        for j in range(n)
        for i, name in enumerate(fixtures.CASES)
        for a in campaign.order(i, j)
    ]
    require(
        [r["key"] for r in rows] == plan[: len(rows)],
        "Trial order, identity or repetition changed.",
    )
    expected = {}
    for name in fixtures.CASES:
        folder = regular(root / name, True)
        scene = data["scenes"][name]
        _, expected[name] = load_fixture(
            folder, name, scene["mesh"], scene["source"], expected_count=scene["objects"]
        )
    default = card(data)
    selected = default if review is None else review
    require(
        all(
            selected.get(k) == v
            for k, v in default.items()
            if k not in ("review", "rollback", "evidence")
        ),
        "Wrong candidate or trial kit.",
    )
    blocked, pending, expires = vet.policy(selected, tracks=("render",))
    pairs = []
    for idx in range(0, len(rows), 2):
        name = plan[idx].split("/")[0]
        pair = {
            "case": name,
            "round": idx // (2 * len(fixtures.CASES)) + 1,
            "images": {},
        }
        frames = {}
        for row in rows[idx : idx + 2]:
            arm = row["key"].split("-")[-1]
            pair[arm], frames[arm] = evaluate_trial(
                root, row, expected[name], data["scenes"][name], data["device"]
            )
        if all(frames.get(a) for a in station.ENGINES):
            for view in ("first", "warm"):
                pair["images"][view] = compare_frames(
                    frames["blender"][view], frames["baku"][view]
                )
        pair["ok"] = all(pair.get(a, {}).get("ok") for a in station.ENGINES) and all(
            x["ok"] for x in pair["images"].values()
        )
        if not pair["ok"]:
            blocked.append(f"Inspect {name} round {pair['round']}.")
        pairs.append(pair)
    if len(plan) != len(rows):
        blocked.append("Incomplete paired run.")
    for engine in station.ENGINES:
        if (
            len({p[engine]["version"] for p in pairs if "version" in p.get(engine, {})})
            > 1
        ):
            blocked.append("Mixed engine versions.")
    summary = aggregate(pairs)
    concerns = [
        k
        for k in ("preview", "iteration", "rss_mib")
        if summary
        and summary[k]["paired_change_pct"] > campaign.protocol()["slowdown_review_pct"]
    ]
    if concerns:
        pending.append("Review increases above 10% in " + ", ".join(concerns) + ".")
    return {
        "status": "blocked"
        if blocked
        else "pending"
        if pending
        else "ready_for_review",
        "recommendation": "Keep stock Blender. Resolve failed checks."
        if blocked
        else "Keep stock Blender as default. Pilot Baku for agent editing only."
        if pending
        else "Submit the isolated renderer for independent maintainer review.",
        "blocked": blocked,
        "pending": pending,
        "review_by": expires,
        "candidate": selected,
        "manifest_sha256": intent.digest(data),
        "device": data["device"],
        "gpu": data["gpu"],
        "requested_pairs": len(plan) // 2,
        "passed_pairs": sum(p["ok"] for p in pairs),
        "summary": summary,
        "by_case": {
            k: aggregate([p for p in pairs if p["case"] == k]) for k in fixtures.CASES
        },
        "pairs": pairs,
    }
