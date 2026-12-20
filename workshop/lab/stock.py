"""Trusted stock Blender only. Candidate execution lives in separate workers."""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import psutil

from integrations import lab_worker

from .. import core, intent
from ..parts.catalog import require
from ..review.records import file_sha, regular, sha
from . import station, telemetry

DRIVER = core.ROOT / "integrations" / "lab_blender.py"
BACKENDS = ("CPU", "HIP", "CUDA", "OPTIX", "METAL", "ONEAPI")
VIEWS = ("first", "warm")


def driver_digests(names=("live.py", "lab_worker.py", "lab_blender.py")):
    return {
        name: file_sha(regular(core.ROOT / "integrations" / name))
        for name in names
    }


def command(exe, mode, sandbox=False, script=None):
    flags = {
        "devices": [],
        "prepare": [],
        "trial": ["--debug-cycles", "--log", "cycles.*", "--log-level", "debug"],
        "vulkan": ["--gpu-backend", "vulkan"],
    }
    driver = (
        str(script)
        if script is not None
        else ("/driver/lab_blender.py" if sandbox else str(DRIVER))
    )
    return [
        str(exe),
        "-b",
        "-t",
        "4",
        "--factory-startup",
        "--disable-autoexec",
        *flags[mode],
        "--python-exit-code",
        "1",
        "--python",
        driver,
        "--",
        mode if sandbox else "stock-" + mode,
    ]


def environment(root):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("BLENDER_", "PYTHON", "VIRTUAL_ENV", "CAD_", "BAKU_"))
    }
    env["BLENDER_USER_RESOURCES"] = str(root / "profile")
    return env


def invoke(exe, root, mode, job):
    from . import campaign

    campaign.write(root / "job.json", job)
    result = subprocess.run(
        command(exe, mode),
        cwd=root,
        env=environment(root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=180,
    )
    require(result.returncode == 0, f"Stock Blender {mode} failed.")
    if mode != "prepare":
        for line in result.stdout.splitlines():
            if line.startswith(b"LAB-REPLY "):
                return json.loads(line[10:])
        raise ValueError("Missing Blender reply.")


def prepare(exe, folder, expected, *, size=None, samples=None, denoise=False, camera_side="-y"):
    job = {
        "size": list(size) if size else station.SIZE,
        "samples": samples if samples is not None else station.SAMPLES,
        "materials": {k: v["material"] for k, v in expected.items()},
    }
    if denoise:
        job["denoise"] = True
    if camera_side != "-y":
        job["camera_side"] = camera_side
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copyfile(regular(folder / "live.json"), root / "live.json")
        invoke(exe, root, "prepare", job)
        shutil.copyfile(regular(root / "source.blend"), folder / "source.blend")


class Bridge(lab_worker.Blender):
    """Capture only diagnostic lines, keeping RPC replies separate from the log."""

    def __init__(self, process, log):
        self.p = process
        self.log = log
        self.version = self.receive()

    def receive(self):
        for line in self.p.stdout:
            if line.startswith("LAB-REPLY "):
                return json.loads(line[10:])
            self.log.write(line)
        raise ValueError("Stock Blender stopped without replying.")


def memory(pid, done, data):
    try:
        child = psutil.Process(pid)
        while not done.is_set():
            mem = child.memory_info()
            rss = getattr(mem, "peak_wset", mem.rss)
            data["peak_rss_kib"] = max(data["peak_rss_kib"], rss // 1024)
            used = psutil.virtual_memory()
            data["system_used_mib"] = max(
                data["system_used_mib"], (used.total - used.available) // 2**20
            )
            done.wait(0.05)
    except psutil.Error:
        pass


def trial(exe, folder, dest, device, *, sandbox=False, blender=None, frames=(), denoise=None):
    require(device in BACKENDS, "Unknown Cycles backend.")
    require(not frames or (device == "HIP" and not sandbox), "Invalid sequence backend.")
    views = tuple(f"frame_{n:04d}" for n in frames) if frames else VIEWS
    dest.mkdir()
    receipt = dict(
        engine="blender", status="failed", ms={}, peak_rss_kib=0, system_used_mib=0
    )
    spans = {}
    state = {"exit": 1}
    with (
        TemporaryDirectory() as tmp,
        (dest / "cycles.log").open("w", encoding="utf8") as log,
    ):
        root = Path(tmp)
        src = root / "in"
        src.mkdir()
        out = root / "out" if sandbox else src
        out.mkdir(exist_ok=True)
        source = src / "source.blend"
        shutil.copyfile(regular(folder / "source.blend"), source)
        state["source_sha256"] = sha(source.read_bytes())
        from . import campaign

        job = {"device": device}
        if denoise is not None:
            require(type(denoise) is bool and device == "HIP" and not sandbox,
                    "Invalid lab denoising control.")
            job["denoise"] = denoise
        campaign.write(src / "job.json", job)
        args = (
            station.box(src, out, device, "studio", blender=blender)
            if sandbox
            else command(exe, "trial")
        )
        if frames:
            args[args.index("-t") + 1] = "12"
        start = time.perf_counter_ns()

        def measure(name, fn, /, *args, **kwargs):
            log.write(f"STEP {name}\n")
            before = start if name == "startup" else time.perf_counter_ns()
            try:
                return fn(*args, **kwargs)
            finally:
                end = time.perf_counter_ns()
                spans[name] = (before, end)
                receipt["ms"][name] = round((end - before) / 1e6, 3)

        try:
            with (
                subprocess.Popen(
                    args,
                    cwd=src,
                    env=environment(root),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf8",
                    errors="replace",
                    bufsize=1,
                ) as proc,
                telemetry.Monitor(proc.pid) as monitor,
            ):
                done = threading.Event()
                watch = threading.Thread(
                    target=memory, args=(proc.pid, done, receipt), daemon=True
                )
                timeout = threading.Timer(240 + 30 * len(frames), proc.kill)
                watch.start()
                timeout.start()
                try:
                    app = measure("startup", Bridge, proc, log)
                    if frames:
                        receipt["version"] = app.version
                        measure("open", app.call, "open")
                        for name, number in zip(views, frames, strict=True):
                            path = dest.resolve() / (name + ".png")
                            receipt[name] = measure(name + "_render", app.call, "render",
                                                    path=str(path), frame=number)
                            require(receipt[name]["frame"] == number, "Incorrect frame.")
                            regular(path)
                            log.flush()
                        measure("shutdown", app.close)
                    else:
                        lab_worker.sequence(
                            app,
                            receipt,
                            measure,
                            "blender",
                            "/work" if sandbox else str(out),
                            inject_failure=True,
                        )
                finally:
                    timeout.cancel()
                    if proc.poll() is None:
                        proc.kill()
                    done.set()
                    watch.join()
            receipt["telemetry"] = {
                v + "_render": monitor.summary(*spans[v + "_render"]) for v in views
            }
            if not frames:
                for view in VIEWS:
                    file = regular(out / (view + ".png"))
                    shutil.copyfile(file, dest / file.name)
            receipt["status"] = "complete"
            state["exit"] = 0
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            state["error"] = str(exc)[:300]
        finally:
            state["wall_s"] = round((time.perf_counter_ns() - start) / 1e9, 4)
            (dest / "receipt.json").write_text(
                json.dumps(receipt, separators=(",", ":"), allow_nan=False),
                encoding="utf8",
            )
            from . import campaign

            campaign.write(dest / "process.json", state)
    return state


def device_proof(receipt, device, log, *, samples=None, views=VIEWS):
    """Cycles' per-render path tracing report identifies who traced the samples.
    Merely finding a device, loading kernels or seeing GPU activity is insufficient.
    """
    expected_samples = station.SAMPLES if samples is None else samples
    log = log.replace("\r\n", "\n")
    if device not in BACKENDS or re.search(
        r"fall(?:ing)?[ -]?back|fell back|switching to CPU|out of memory", log, re.I
    ):
        return False
    blocks = re.split(r"(?m)^STEP ", log)
    previous = None
    for view in views:
        step = view + "_render"
        sections = [s for s in blocks if s.startswith(step + "\n")]
        result = receipt[view]
        if (
            len(sections) != 1
            or result["device"] != device
            or result["samples"] != expected_samples
        ):
            return False
        section = sections[0]
        reports = re.findall(r"(?m)^\s*\|\s*Path tracing on: (.+)$", section)
        if len(reports) != 1 or not re.search(
            rf"\|\s*Rendered {expected_samples} samples in ", section
        ):
            return False
        if previous and previous != reports[0]:
            return False
        previous = reports[0]
        if device == "CPU":
            if not reports[0].endswith("[CPU]") or result["selected"]:
                return False
        else:
            names = result["selected"]
            if len(names) != 1 or not reports[0].startswith(names[0] + " ("):
                return False
            if device == "OPTIX":
                if not (
                    re.search(r"\[OPTIX_[^]]+\]$", reports[0], re.I)
                    or re.search(r"\(OptiX\)\s+\[CUDA_[^]]+_OptiX\]$", reports[0], re.I)
                ):
                    return False
            elif device == "CUDA":
                if not re.search(r"\[CUDA_[^]]+\]$", reports[0], re.I) or re.search(
                    r"_OptiX\]$", reports[0], re.I
                ):
                    return False
            elif not re.search(rf"\[{device}_[^]]+\]$", reports[0], re.I):
                return False
    return True


def telemetry_ok(telemetry, *, views=VIEWS):
    """Require independent process activity for Windows discrete GPU trials."""
    from . import score

    for view in views:
        row = telemetry.get(view + "_render", {})
        if not (
            row.get("source") == "windows-pdh-pid"
            and type(row.get("samples")) is int
            and row["samples"] > 0
            and score.finite(row.get("busy_pct"))
            and 0 < row["busy_pct"] <= 100
            and score.finite(row.get("used_mib"))
            and row["used_mib"] > 0
        ):
            return False
    return True


def evaluate(
    folder,
    expected,
    device,
    source,
    hashes,
    *,
    system=None,
    size=None,
    samples=None,
):
    require(
        set(hashes)
        <= {"receipt.json", "process.json", "cycles.log", "first.png", "warm.png"},
        "Unexpected stock trial files.",
    )
    from . import score

    limit = 24_000_000 if size is not None else 8_000_000
    files = {k: score.load(folder, k, v, limit) for k, v in hashes.items()}
    state = intent.decode(files["process.json"])
    require(state["source_sha256"] == source, "Different Blender input.")
    if state["exit"]:
        return {"ok": False, "failure": "Worker failed. Inspect process.json."}, {}
    receipt = intent.decode(files["receipt.json"])
    require(receipt["status"] == "complete", "Incomplete render.")
    frames = {k: score.image(files[k + ".png"], size=size) for k in VIEWS}
    result = score.evaluate(
        receipt,
        "blender",
        device,
        expected,
        frames,
        state["wall_s"],
        stock_log=files["cycles.log"].decode("utf8"),
        samples=samples,
    )
    result["telemetry"] = receipt["telemetry"]
    if system == "Windows" and device in ("HIP", "OPTIX", "CUDA"):
        result["checks"]["activity"] = telemetry_ok(receipt["telemetry"])
        result["ok"] = all(result["checks"].values())
    result["metrics"]["system_used_mib"] = receipt["system_used_mib"]
    for field in ("busy_pct", "used_mib"):
        values = [row[field] for row in receipt["telemetry"].values()]
        result["metrics"][field] = (
            max(values) if all(score.finite(v) for v in values) else None
        )
    return result, frames


def digests(folder):
    return {p.name: file_sha(regular(p)) for p in sorted(folder.iterdir())}
