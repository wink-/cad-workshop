"""Fixed public workbench sequence. No project or user-provided media inputs."""

import re
import shutil
import subprocess

import cv2

from .. import intent
from ..parts.catalog import require
from ..review.records import regular, sha
from . import hardware, score, stock

PROTOCOL = "workbench-motion-hip-1"
SIZE = [1280, 720]
SAMPLES = 24
FPS = 24
FRAMES = range(1, 145)
VIEWS = tuple(f"frame_{n:04d}" for n in FRAMES)
POSES = {"first": 1, "warm": 82}
VIDEO = "workbench.mp4"
LIMIT = 64_000_000


def validate(data):
    require(data["frames"] == len(FRAMES) and data["fps"] == FPS
            and data["controls"] == ["Door left", "Door right", "Drawer 01", "Drawer 02"]
            and data["moving_parts"] == 14
            and 0 <= data["max_corner_error_mm"] <= 0.01,
            "Unexpected workbench motion.")


def encoder():
    exe = shutil.which("ffmpeg")
    require(exe, "The animation pilot requires local FFmpeg with libx264.")
    return exe


def encode(root, exe):
    # Input frame numbers and paths are generated exclusively by the lab.
    args = [exe, "-nostdin", "-n", "-loglevel", "error", "-framerate", str(FPS),
            "-start_number", "1", "-i", "hip/frame_%04d.png", "-frames:v", str(len(FRAMES)),
            "-an", "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", VIDEO]
    with (root / "encode.log").open("xb") as log:
        proc = subprocess.run(args, cwd=root, stdout=log, stderr=subprocess.STDOUT, timeout=180)
    require(proc.returncode == 0, "Encoding failed. See local encode.log.")
    return sha(regular(root / VIDEO).read_bytes())


def proof(receipt, log):
    order = re.findall(r"(?m)^STEP (frame_\d+)_render\r?$", log)
    require(receipt["status"] == "complete" and receipt["engine"] == "blender"
            and tuple(order) == VIEWS
            and all(receipt.get(key, {}).get("frame") == number
                    for number, key in zip(FRAMES, VIEWS, strict=True))
            and stock.device_proof(receipt, "HIP", log, samples=SAMPLES, views=VIEWS)
            and stock.telemetry_ok(receipt["telemetry"], views=VIEWS),
            "Missing or inconsistent per-frame HIP evidence.")


def check_video(root, hip, hashes, digest):
    raw = score.load(root, VIDEO, digest, LIMIT)
    require(raw[4:8] == b"ftyp", "Expected an MP4 container.")
    capture = cv2.VideoCapture(str(root / VIDEO), cv2.CAP_FFMPEG)
    poses = {}
    worst = worst_tile = 0
    try:
        require(capture.isOpened() and capture.get(cv2.CAP_PROP_FPS) == FPS,
                "Video decoder failed or incorrect frame rate.")
        for number, key in zip(FRAMES, VIEWS, strict=True):
            name = key + ".png"
            frame = score.image(score.load(hip, name, hashes[name], 8_000_000), size=SIZE)
            ok, decoded = capture.read()
            require(ok and frame.shape == decoded.shape, "Missing or wrong-sized video frame.")
            diff = cv2.absdiff(decoded, frame)
            error = float(diff.mean())
            # A static backdrop can mask a missing door or drawer in a whole-image mean.
            height, width = frame.shape[:2]
            tiles = diff.reshape(18, height // 18, 32, width // 32, 3)
            tile = float(tiles.mean(axis=(1, 3, 4)).max())
            require(error <= 8 and tile <= 8, f"Video frame {number} differs from the HIP render.")
            worst = max(worst, error)
            worst_tile = max(worst_tile, tile)
            if number in POSES.values():
                poses[number] = frame
        require(not capture.read()[0], "Extra frames in video.")
    finally:
        capture.release()
    closed, opened = (poses[n] for n in POSES.values())
    require(score.compare_frames(closed, frame)["ok"], "Last frame did not close.")
    # The two moving assemblies occupy opposite sides of this fixed camera.
    split = SIZE[0] // 2
    diff = cv2.absdiff(closed, opened)
    require(min(diff[:, :split].mean(), diff[:, split:].mean()) > 1,
            "No visible drawer or door motion.")
    return {key: poses[number] for key, number in POSES.items()}, {
        "max_video_mae": round(worst, 4), "max_tile_mae": round(worst_tile, 4),
    }


def evaluate(root, info, details):
    hip = regular(root / "hip", True)
    hashes = info["stock"]
    control = regular(root / "control", True)
    tests = intent.decode(score.load(control, "probe.json", info["probe"]))["tests"]
    require(all(hardware.passed(tests.get(k)) for k in ("CPU", "HIP")), "Failed control.")
    state = intent.decode(score.load(hip, "process.json", hashes["process.json"]))
    require(state["exit"] == 0 and state["source_sha256"] == info["blend"],
            "Wrong sequence input or incomplete process.")
    receipt = intent.decode(score.load(hip, "receipt.json", hashes["receipt.json"]))
    require(receipt["version"] == details["version"], "Changed Blender build.")
    log = score.load(hip, "cycles.log", hashes["cycles.log"], LIMIT).decode("utf8")
    proof(receipt, log)
    frames, errors = check_video(root, hip, hashes, info["video"])
    metrics = [receipt["telemetry"][v + "_render"] for v in VIEWS]
    result = {
        "version": receipt["version"],
        "checks": {"hip_frames": len(VIEWS), "activity_frames": len(metrics),
                   "decoded_frames": len(VIEWS), "closed_loop": True},
        "metrics": {"wall_s": state["wall_s"], **errors,
                    "peak_rss_kib": receipt["peak_rss_kib"]},
        "telemetry": {"source": "windows-pdh-pid",
                      "min_peak_busy_pct": min(row["busy_pct"] for row in metrics),
                      "max_used_mib": max(row["used_mib"] for row in metrics)},
        "video_sha256": info["video"],
    }
    return result, frames
