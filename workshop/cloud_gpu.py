"""Opt-in, verifiable Google AI Ultra cloud GPU workflows (Colab & Cloud Batch).

Native Windows compatible (no WSL required). Local design masters remain
authoritative; nothing is submitted without an explicit user command, and
every returned render is verified against SHA-256 digests, geometry bounds,
Cycles path-tracing logs, and GPU telemetry before publishing to out/.
"""

import hashlib
import io
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from . import cloud_watchdog, core, intent, simulation
from .benchmark import write
from .parts.catalog import require
from .review import records
from .lab import score, station, stock

PROVIDERS = ("colab", "gcp-batch")
CYCLES_DEVICES = ("OPTIX", "CUDA")
AUTH_MODES = ("oauth2", "adc")
DEFAULT_BLENDER_VERSION = "5.2.3"
RESULT_SCHEMA = "cad-cloud-studio-result-v1"
BUNDLE_SCHEMA = "cad-cloud-studio-bundle-v1"
SIM_RESULT_SCHEMA = "cad-cloud-sim-result-v1"
SIM_BUNDLE_SCHEMA = "cad-cloud-sim-bundle-v1"
CAD_WORKSHOP_PINNED_REVISION = "32c538afa3888504d83ed8853a73cd9992e806a3"
MAX_ARCHIVE_BYTES = 120 * 1024 * 1024
_COLAB_LOCK_RE = re.compile(
    r"WinError 5|sessions\.json\.lock|lock database|Access is denied",
    re.I,
)
_COLAB_RETRY_DELAYS = (0.4, 0.8, 1.6)
EXPECTED_RESULT_FILES = frozenset(
    {
        "manifest.json",
        "gpu.json",
        "source.blend",
        "first.png",
        "warm.png",
        "cycles.log",
        "receipt.json",
        "process.json",
    }
)

GPU_TIERS = {
    "T4": {
        "colab_gpu": "T4",
        "colab_high_mem": True,
        "vram_gib": 16,
        "gcp_machine_type": "n1-standard-4",
        "gcp_accelerator_type": "nvidia-tesla-t4",
        "gcp_accelerator_count": 1,
        "recommended_cycles_device": "OPTIX",
        "summary": "Entry Turing GPU (16 GiB VRAM). Lowest compute-unit burn for test previews.",
    },
    "L4": {
        "colab_gpu": "L4",
        "colab_high_mem": False,
        "vram_gib": 24,
        "gcp_machine_type": "g2-standard-4",
        "gcp_accelerator_type": "nvidia-l4",
        "gcp_accelerator_count": 1,
        "recommended_cycles_device": "OPTIX",
        "summary": "Balanced Ada Lovelace GPU (24 GiB VRAM). Strong price/performance for Cycles OptiX.",
    },
    "G4": {
        "colab_gpu": "G4",
        "colab_high_mem": False,
        "vram_gib": 48,
        "gcp_machine_type": "g2-standard-8",
        "gcp_accelerator_type": "nvidia-l4",
        "gcp_accelerator_count": 1,
        "recommended_cycles_device": "OPTIX",
        "summary": "High-VRAM Colab tier (48 GiB) for large assemblies or AI 3D reconstruction.",
    },
    "A100": {
        "colab_gpu": "A100",
        "colab_high_mem": True,
        "vram_gib": 40,
        "gcp_machine_type": "a2-highgpu-1g",
        "gcp_accelerator_type": "nvidia-tesla-a100",
        "gcp_accelerator_count": 1,
        "recommended_cycles_device": "OPTIX",
        "summary": "Ampere data-center GPU (40 GiB VRAM). Fast high-sample / 4K Cycles renders.",
    },
    "H100": {
        "colab_gpu": "H100",
        "colab_high_mem": False,
        "vram_gib": 80,
        "gcp_machine_type": "a3-highgpu-1g",
        "gcp_accelerator_type": "nvidia-h100-80gb",
        "gcp_accelerator_count": 1,
        "recommended_cycles_device": "OPTIX",
        "summary": "Hopper flagship GPU (80 GiB VRAM). Highest compute-unit burn; reserve for heavy scenes.",
    },
}

SIM_COMPUTE_PROFILES = {
    "CPU": {
        "colab_gpu": None,
        "gcp_machine_type": "c3-standard-8",
        "gcp_accelerator_type": None,
        "note": "Recommended for Gmsh, CalculiX, OpenFOAM, Elmer, and EnergyPlus (CPU-bound solvers).",
    },
    **{
        tier: {
            "colab_gpu": spec["colab_gpu"],
            "gcp_machine_type": spec["gcp_machine_type"],
            "gcp_accelerator_type": spec["gcp_accelerator_type"],
            "note": (
                "Provides GPU runtime for custom/AI workloads; stock Gmsh/CalculiX/OpenFOAM/"
                "Elmer/EnergyPlus solvers remain CPU-bound unless built with a GPU solver."
            ),
        }
        for tier, spec in GPU_TIERS.items()
    },
}

WORKLOAD_ROUTING = {
    "studio_render": {
        "impact": "gpu_high_impact",
        "summary": "Blender Cycles OPTIX/CUDA path tracing offloaded to Colab or Cloud Batch GPUs (10x-50x vs 4-core CPU).",
    },
    "capture_ai_mesh": {
        "impact": "gpu_high_impact",
        "summary": "Photogrammetry, Gaussian splatting, and AI 3D reconstruction feeding references/capture/.",
    },
    "core_brep_cad": {
        "impact": "cpu_only",
        "summary": "build123d / OpenCASCADE / FreeCAD B-Rep geometry stays local (CPU-only kernels).",
    },
    "native_simulation": {
        "impact": "cpu_primary",
        "summary": "Stock Gmsh, CalculiX, OpenFOAM, Elmer, and EnergyPlus run primarily on multi-core CPU.",
    },
}


REMOTE_STUDIO_RUNNER = r'''#!/usr/bin/env python3
"""Self-contained CAD Workshop remote GPU studio runner (Linux x86-64 NVIDIA)."""

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from zipfile import ZipFile

RESULT_SCHEMA = "cad-cloud-studio-result-v1"
VIEWS = ("first", "warm")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def safe_unpack(archive_path, dest_dir):
    dest_root = dest_dir.resolve()
    with ZipFile(archive_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if not name or name.startswith("/") or "\\" in name or ":" in name:
                raise ValueError(f"Unsafe archive member: {name}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Symlink archive member rejected: {name}")
            target = (dest_root / name).resolve()
            if not target.is_relative_to(dest_root) or target == dest_root:
                raise ValueError(f"Path traversal rejected: {name}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info))


def query_gpu():
    proc = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        capture_output=True,
        check=True,
        timeout=15,
    )
    rows = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if not rows:
        raise RuntimeError("No NVIDIA GPU detected by nvidia-smi.")
    model, vram, driver = [part.strip() for part in rows[0].split(",", 2)]
    return {"gpu": model, "vram_mib": int(vram), "driver": driver}


def ensure_blender(version, expected_sha=None):
    override = os.environ.get("BLENDER_BIN")
    if override and Path(override).is_file():
        return Path(override)
    opt_bin = Path("/opt/blender/blender")
    if opt_bin.is_file():
        return opt_bin
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError(f"Invalid Blender version: {version}")
    major_minor = ".".join(version.split(".")[:2])
    cache_dir = Path(os.environ.get("CAD_BLENDER_CACHE", "/content/.cad-blender"))
    cache_dir.mkdir(parents=True, exist_ok=True)
    stem = f"blender-{version}-linux-x64"
    exe = cache_dir / stem / "blender"
    if exe.is_file():
        return exe
    base_url = f"https://download.blender.org/release/Blender{major_minor}"
    tar_name = f"{stem}.tar.xz"
    sha_name = f"blender-{version}.sha256"
    with tempfile.TemporaryDirectory(dir=cache_dir) as dl_tmp:
        dl = Path(dl_tmp)
        tar_path = dl / tar_name
        sha_path = dl / sha_name
        urllib.request.urlretrieve(f"{base_url}/{sha_name}", sha_path)
        urllib.request.urlretrieve(f"{base_url}/{tar_name}", tar_path)
        official_sha = None
        for line in sha_path.read_text(encoding="utf8").splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1].lstrip("*") == tar_name:
                official_sha = parts[0].lower()
                break
        if not official_sha:
            raise RuntimeError(f"Missing {tar_name} entry in {sha_name}.")
        digest = hashlib.file_digest(tar_path.open("rb"), "sha256").hexdigest().lower()
        if digest != official_sha:
            raise RuntimeError(f"Blender SHA-256 mismatch: {digest} != {official_sha}")
        if expected_sha and digest != expected_sha.lower():
            raise RuntimeError("Blender digest differs from bundle pin.")
        with tarfile.open(tar_path, "r:xz") as tf:
            tf.extractall(cache_dir, filter="data")
    if not exe.is_file():
        raise RuntimeError(f"Blender binary missing after extraction: {exe}")
    return exe


def clean_env(profile_dir):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("BLENDER_", "PYTHON", "VIRTUAL_ENV", "CAD_", "BAKU_"))
    }
    env["BLENDER_USER_RESOURCES"] = str(profile_dir)
    return env


def sample_memory(pid, done, receipt):
    while not done.is_set():
        try:
            status_text = Path(f"/proc/{pid}/status").read_text(encoding="utf8")
            match = re.search(r"VmRSS:\s+(\d+)", status_text)
            if match:
                receipt["peak_rss_kib"] = max(receipt["peak_rss_kib"], int(match[1]))
            meminfo = Path("/proc/meminfo").read_text(encoding="utf8")
            total = re.search(r"MemTotal:\s+(\d+)", meminfo)
            avail = re.search(r"MemAvailable:\s+(\d+)", meminfo)
            if total and avail:
                used_mib = max(0, (int(total[1]) - int(avail[1])) // 1024)
                receipt["system_used_mib"] = max(receipt["system_used_mib"], used_mib)
        except OSError:
            pass
        done.wait(0.05)


def _hb_emitter():
    lock = threading.Lock()
    state = {"stage": "init", "gpu_busy_pct": None, "vram_mib": None}

    def emit(stage=None):
        with lock:
            if stage is not None:
                state["stage"] = stage
            payload = {
                "stage": state["stage"],
                "ts": round(time.time(), 3),
                "gpu_busy_pct": state["gpu_busy_pct"],
                "vram_mib": state["vram_mib"],
            }
        print(
            "CAD-HEARTBEAT " + json.dumps(payload, separators=(",", ":")),
            flush=True,
        )

    def update_gpu(busy, used):
        with lock:
            state["gpu_busy_pct"] = busy
            state["vram_mib"] = used

    def loop(done_event):
        while not done_event.wait(15.0):
            emit()

    return emit, update_gpu, loop


def _record_gpu_sample(step, receipt, gpu_lock, update_gpu=None):
    proc = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=utilization.gpu,memory.used",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        first_line = proc.stdout.strip().splitlines()[0]
        busy, used = [int(x.strip()) for x in first_line.split(",", 1)]
        if update_gpu is not None:
            update_gpu(busy, used)
        with gpu_lock:
            row = receipt.setdefault("telemetry", {}).setdefault(
                step,
                {"source": "nvidia-smi", "busy_pct": 0, "used_mib": 0, "samples": 0},
            )
            row["busy_pct"] = max(busy, row["busy_pct"])
            row["used_mib"] = max(used, row["used_mib"])
            row["samples"] += 1


def sample_gpu(done, receipt, gpu_lock, update_gpu=None):
    while not done.is_set():
        step = receipt.get("_step")
        if step in ("first_render", "warm_render"):
            _record_gpu_sample(step, receipt, gpu_lock, update_gpu=update_gpu)
        done.wait(0.05)


class Bridge:
    def __init__(self, proc, log_handle):
        self.p = proc
        self.log = log_handle
        self.version = self.receive()

    def receive(self):
        for line in self.p.stdout:
            if line.startswith("LAB-REPLY "):
                return json.loads(line[10:])
            self.log.write(line)
        raise ValueError("Stock Blender stopped without replying.")

    def call(self, op, **kwargs):
        self.p.stdin.write(json.dumps(dict(op=op, **kwargs)) + "\n")
        self.p.stdin.flush()
        return self.receive()

    def close(self):
        self.p.stdin.close()
        self.p.stdout.read()
        if self.p.wait() != 0:
            raise ValueError("Blender did not shut down cleanly")


def main():
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("Remote cloud GPU runner requires Linux x86-64.")
    job_zip = Path(os.environ.get("CAD_JOB_ZIP", "/content/cad_job.zip"))
    result_zip = Path(os.environ.get("CAD_RESULT_ZIP", "/content/cad_result.zip"))
    gcs_in = os.environ.get("GCS_INPUT_URI")
    gcs_out = os.environ.get("GCS_OUTPUT_URI")
    if gcs_in and not job_zip.exists():
        subprocess.run(["gcloud", "storage", "cp", gcs_in, str(job_zip)], check=True)

    gpu_info = query_gpu()
    emit_hb, update_hb_gpu, hb_loop = _hb_emitter()
    hb_done = threading.Event()
    hb_thread = threading.Thread(target=hb_loop, args=(hb_done,), daemon=True)
    hb_thread.start()
    try:
        emit_hb("init")
        with tempfile.TemporaryDirectory(prefix="cad-cloud-") as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            emit_hb("unpack")
            safe_unpack(job_zip, work)
            bundle = json.loads((work / "bundle_manifest.json").read_text(encoding="utf8"))
            for fname, digest in bundle["files"].items():
                actual = sha256_bytes((work / fname).read_bytes())
                if actual != digest:
                    raise RuntimeError(f"Bundle integrity check failed for {fname}.")

            job = json.loads((work / "job.json").read_text(encoding="utf8"))
            emit_hb("ensure_blender")
            blender_exe = ensure_blender(job["blender_version"], job.get("blender_sha256"))
            profile_dir = Path(tmp) / "profile"
            profile_dir.mkdir()
            env = clean_env(profile_dir)

            emit_hb("stock_prepare")
            subprocess.run(
                [
                    str(blender_exe),
                    "-b",
                    "-t",
                    "4",
                    "--factory-startup",
                    "--disable-autoexec",
                    "--python-exit-code",
                    "1",
                    "--python",
                    str(work / "lab_blender.py"),
                    "--",
                    "stock-prepare",
                ],
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                check=True,
                timeout=300,
            )
            source_sha = sha256_bytes((work / "source.blend").read_bytes())

            sys.path.insert(0, str(work))
            import lab_worker

            receipt = {
                "engine": "blender",
                "status": "failed",
                "ms": {},
                "peak_rss_kib": 1,
                "system_used_mib": 1,
                "telemetry": {},
            }
            gpu_lock = threading.Lock()
            state = {"exit": 1, "source_sha256": source_sha}
            start = time.perf_counter_ns()
            log_path = work / "cycles.log"

            def measure(name, fn, /, *args, **kwargs):
                log_handle.write(f"STEP {name}\n")
                receipt["_step"] = name
                emit_hb(name)
                before = start if name == "startup" else time.perf_counter_ns()
                try:
                    return fn(*args, **kwargs)
                finally:
                    if name in ("first_render", "warm_render"):
                        _record_gpu_sample(name, receipt, gpu_lock, update_gpu=update_hb_gpu)
                    end = time.perf_counter_ns()
                    receipt["ms"][name] = round((end - before) / 1e6, 3)
                    receipt["_step"] = None

            with log_path.open("w", encoding="utf8") as log_handle:
                done = threading.Event()
                with subprocess.Popen(
                    [
                        str(blender_exe),
                        "-b",
                        "-t",
                        "4",
                        "--factory-startup",
                        "--disable-autoexec",
                        "--debug-cycles",
                        "--log",
                        "cycles.*",
                        "--log-level",
                        "debug",
                        "--python-exit-code",
                        "1",
                        "--python",
                        str(work / "lab_blender.py"),
                        "--",
                        "stock-trial",
                    ],
                    cwd=work,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf8",
                    errors="replace",
                    bufsize=1,
                ) as proc:
                    mem_t = threading.Thread(
                        target=sample_memory, args=(proc.pid, done, receipt), daemon=True
                    )
                    gpu_t = threading.Thread(
                        target=sample_gpu,
                        args=(done, receipt, gpu_lock, update_hb_gpu),
                        daemon=True,
                    )
                    remote_limit = int(os.environ.get("CAD_REMOTE_TIMEOUT_S", "3600"))
                    timeout_t = threading.Timer(remote_limit, proc.kill)
                    mem_t.start()
                    gpu_t.start()
                    timeout_t.start()
                    try:
                        app = measure("startup", Bridge, proc, log_handle)
                        lab_worker.sequence(
                            app, receipt, measure, "blender", str(work), inject_failure=True
                        )
                        receipt["status"] = "complete"
                        state["exit"] = 0
                    finally:
                        timeout_t.cancel()
                        if proc.poll() is None:
                            proc.kill()
                        done.set()
                        mem_t.join()
                        gpu_t.join()

            emit_hb("package")
            receipt.pop("_step", None)
            state["wall_s"] = round((time.perf_counter_ns() - start) / 1e9, 4)
            (work / "receipt.json").write_text(
                json.dumps(receipt, separators=(",", ":"), allow_nan=False), encoding="utf8"
            )
            (work / "process.json").write_text(
                json.dumps(state, separators=(",", ":"), allow_nan=False), encoding="utf8"
            )
            (work / "gpu.json").write_text(json.dumps(gpu_info, indent=2), encoding="utf8")

            out_names = (
                "gpu.json",
                "source.blend",
                "first.png",
                "warm.png",
                "cycles.log",
                "receipt.json",
                "process.json",
            )
            file_hashes = {
                name: sha256_bytes((work / name).read_bytes()) for name in out_names
            }
            manifest = {
                "schema": RESULT_SCHEMA,
                "live_sha256": bundle["live_sha256"],
                "source_sha256": source_sha,
                "device": job["device"],
                "size": job["size"],
                "samples": job["samples"],
                "blender_version": job["blender_version"],
                "files": file_hashes,
            }
            (work / "manifest.json").write_text(
                json.dumps(manifest, indent=2, allow_nan=False), encoding="utf8"
            )
            result_zip.parent.mkdir(parents=True, exist_ok=True)
            with ZipFile(result_zip, "w") as out_zf:
                for name in ("manifest.json", *out_names):
                    out_zf.write(work / name, arcname=name)

        if gcs_out:
            emit_hb("upload_gcs")
            subprocess.run(["gcloud", "storage", "cp", str(result_zip), gcs_out], check=True)
        emit_hb("complete")
    finally:
        hb_done.set()
        hb_thread.join(timeout=2)
    print(json.dumps({"ok": True, "gpu": gpu_info, "result_zip": str(result_zip)}))


if __name__ == "__main__":
    main()
'''


REMOTE_SIM_RUNNER = r'''#!/usr/bin/env python3
"""Self-contained CAD Workshop remote engineering simulation runner."""

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from zipfile import ZipFile

SIM_RESULT_SCHEMA = "cad-cloud-sim-result-v1"
REPO_URL = "https://github.com/wink-/cad-workshop.git"
REVISION = "32c538afa3888504d83ed8853a73cd9992e806a3"


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def safe_unpack(archive_path, dest_dir):
    dest_root = dest_dir.resolve()
    with ZipFile(archive_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if (
                not name
                or name.startswith("/")
                or "\\" in name
                or ":" in name
                or ".." in Path(name).parts
            ):
                raise ValueError(f"Unsafe archive member: {name}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Symlink archive member rejected: {name}")
            target = (dest_root / name).resolve()
            if not target.is_relative_to(dest_root) or target == dest_root:
                raise ValueError(f"Path traversal rejected: {name}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info))


def _hb_emitter():
    lock = threading.Lock()
    state = {"stage": "init"}

    def emit(stage=None):
        with lock:
            if stage is not None:
                state["stage"] = stage
            payload = {
                "stage": state["stage"],
                "ts": round(time.time(), 3),
            }
        print(
            "CAD-HEARTBEAT " + json.dumps(payload, separators=(",", ":")),
            flush=True,
        )

    def loop(done_event):
        while not done_event.wait(15.0):
            emit()

    return emit, loop


def _ensure_workshop():
    override = os.environ.get("CAD_WORKSHOP_DIR")
    if override:
        workshop_dir = Path(override).resolve()
        if not workshop_dir.is_dir():
            raise RuntimeError(f"CAD_WORKSHOP_DIR does not exist: {workshop_dir}")
        return workshop_dir

    workshop_dir = Path("/content/.cad-sim-workshop")
    head_ok = False
    if (workshop_dir / ".git").is_dir():
        probe = subprocess.run(
            ["git", "-C", str(workshop_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        head_ok = probe.returncode == 0 and probe.stdout.strip() == REVISION

    if not head_ok:
        if not (workshop_dir / ".git").is_dir():
            if workshop_dir.exists():
                shutil.rmtree(workshop_dir)
            workshop_dir.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["git", "clone", "--no-checkout", REPO_URL, str(workshop_dir)],
                check=True,
                timeout=300,
            )
        else:
            subprocess.run(
                ["git", "-C", str(workshop_dir), "fetch", "--depth", "1", "origin", REVISION],
                check=False,
                timeout=300,
            )
        subprocess.run(
            ["git", "-C", str(workshop_dir), "checkout", "--force", "--detach", REVISION],
            check=True,
            timeout=120,
        )
        verify = subprocess.run(
            ["git", "-C", str(workshop_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        if verify.stdout.strip() != REVISION:
            raise RuntimeError(f"Pinned CAD Workshop revision mismatch: {verify.stdout.strip()}")

    venv_py = workshop_dir / ".cad" / "venv" / "bin" / "python"
    if not venv_py.is_file() and (workshop_dir / "setup" / "install.sh").is_file():
        subprocess.run(["bash", "setup/install.sh"], cwd=workshop_dir, check=True, timeout=600)
    return workshop_dir


def _cad_executable(workshop_dir):
    if platform.system() == "Windows" and (workshop_dir / "cad.cmd").is_file():
        return [str(workshop_dir / "cad.cmd")]
    cad_bin = workshop_dir / "cad"
    if cad_bin.is_file() and not os.access(cad_bin, os.X_OK):
        try:
            os.chmod(cad_bin, cad_bin.stat().st_mode | 0o111)
        except OSError:
            pass
    return [str(cad_bin)]


def main():
    bundle_zip = Path(os.environ.get("CAD_SIM_BUNDLE", "/content/sim_bundle.zip")).resolve()
    result_zip = Path(os.environ.get("CAD_SIM_RESULT_ZIP", "/content/cad_sim_result.zip")).resolve()
    gcs_in = os.environ.get("GCS_INPUT_URI")
    gcs_out = os.environ.get("GCS_OUTPUT_URI")
    if gcs_in and not bundle_zip.exists():
        bundle_zip.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["gcloud", "storage", "cp", gcs_in, str(bundle_zip)], check=True)

    emit_hb, hb_loop = _hb_emitter()
    hb_done = threading.Event()
    hb_thread = threading.Thread(target=hb_loop, args=(hb_done,), daemon=True)
    hb_thread.start()
    try:
        emit_hb("init")
        with tempfile.TemporaryDirectory(prefix="cad-sim-") as tmp:
            tmp_root = Path(tmp)
            work = tmp_root / "work"
            work.mkdir()
            emit_hb("unpack")
            safe_unpack(bundle_zip, work)
            bundle = json.loads((work / "bundle_manifest.json").read_text(encoding="utf8"))
            files_map = bundle.get("files") or {}
            study = bundle["study"]
            native = bool(bundle.get("native", False))
            if not re.fullmatch(r"[a-z0-9_]+", str(study)):
                raise ValueError(f"Invalid simulation study: {study}")
            for req_name in ("design.toml", f"{study}.toml"):
                if req_name not in files_map:
                    raise RuntimeError(f"Bundle manifest missing {req_name}.")
            for fname, digest in files_map.items():
                actual = sha256_bytes((work / fname).read_bytes())
                if actual != digest:
                    raise RuntimeError(f"Bundle integrity check failed for {fname}.")

            design_raw = (work / "design.toml").read_bytes()
            study_raw = (work / f"{study}.toml").read_bytes()
            design_sha256 = sha256_bytes(design_raw)
            study_sha256 = sha256_bytes(study_raw)

            emit_hb("setup_workshop")
            workshop_dir = _ensure_workshop()
            is_real_workshop = (workshop_dir / "workshop" / "__main__.py").is_file()
            ws = tmp_root / "workspace"
            for sub in (".cad", "projects", "profiles", "profiles/local", "out"):
                (ws / sub).mkdir(parents=True, exist_ok=True)
            (ws / ".cad" / "personal.json").write_text(
                json.dumps({"schema": 1, "kind": "cad-workshop-personal"}) + "\n",
                encoding="utf8",
            )

            proj_root = ws if is_real_workshop else workshop_dir
            proj_dir = proj_root / "projects" / "cloud_job"
            created_proj_in_workshop = (not is_real_workshop) and not proj_dir.exists()
            (proj_dir / "src").mkdir(parents=True, exist_ok=True)

            design_text = design_raw.decode("utf-8-sig")
            patched_design, replaced = re.subn(
                r'(?m)^(\s*name\s*=\s*)(["\']).*?\2',
                r'\1"cloud_job"',
                design_text,
                count=1,
            )
            if replaced == 0:
                patched_design = 'name = "cloud_job"\n' + design_text
            (proj_dir / "design.toml").write_text(patched_design, encoding="utf8", newline="\n")
            (proj_dir / "src" / f"{study}.toml").write_bytes(study_raw)

            selector = workshop_dir / ".cad" / "workspace.json"
            prev_selector = selector.read_bytes() if is_real_workshop and selector.exists() else None
            selector_existed = is_real_workshop and selector.exists()
            try:
                if is_real_workshop:
                    selector.parent.mkdir(parents=True, exist_ok=True)
                    selector.write_text(
                        json.dumps({"schema": 1, "path": str(ws.resolve())}) + "\n",
                        encoding="utf8",
                    )

                cad_cmd = _cad_executable(workshop_dir)
                remote_limit = int(os.environ.get("CAD_REMOTE_TIMEOUT_S", "3600"))
                emit_hb("build_project")
                subprocess.run(
                    [*cad_cmd, "build", "cloud_job", "--json"],
                    cwd=workshop_dir,
                    stdin=subprocess.DEVNULL,
                    check=True,
                    timeout=min(remote_limit, 900),
                )

                emit_hb("simulate")
                sim_cmd = [*cad_cmd, "simulate", "cloud_job", "--study", study]
                if native:
                    sim_cmd.append("--native")
                sim_cmd.append("--json")
                subprocess.run(
                    sim_cmd,
                    cwd=workshop_dir,
                    stdin=subprocess.DEVNULL,
                    check=True,
                    timeout=remote_limit,
                )
            finally:
                if is_real_workshop:
                    if selector_existed and prev_selector is not None:
                        selector.write_bytes(prev_selector)
                    elif selector.exists():
                        selector.unlink()

            emit_hb("package")
            out_root = proj_dir / "out"
            sim_dirs = sorted(
                (p for p in out_root.glob(f"sim-{study}-*Z") if p.is_dir()),
                key=lambda p: p.name,
            )
            if not sim_dirs:
                raise RuntimeError(f"No simulation output directory matching sim-{study}-*Z found.")
            sim_dir = sim_dirs[-1]

            file_hashes = {}
            out_files = []
            for p in sorted(sim_dir.rglob("*")):
                if p.is_file() and not p.is_symlink():
                    rel = p.relative_to(sim_dir).as_posix()
                    file_hashes[rel] = sha256_bytes(p.read_bytes())
                    out_files.append((rel, p))

            if "results.json" not in file_hashes:
                raise RuntimeError("Simulation output is missing results.json.")

            sim_manifest = {
                "schema": SIM_RESULT_SCHEMA,
                "study": study,
                "native": native,
                "design_sha256": design_sha256,
                "study_sha256": study_sha256,
                "files": file_hashes,
            }
            result_zip.parent.mkdir(parents=True, exist_ok=True)
            with ZipFile(result_zip, "w") as out_zf:
                out_zf.writestr(
                    "sim_manifest.json",
                    json.dumps(sim_manifest, indent=2, allow_nan=False) + "\n",
                )
                for rel, path in out_files:
                    out_zf.write(path, arcname=rel)

            if created_proj_in_workshop:
                shutil.rmtree(proj_dir, ignore_errors=True)

        if gcs_out:
            emit_hb("upload_gcs")
            subprocess.run(["gcloud", "storage", "cp", str(result_zip), gcs_out], check=True)
        emit_hb("complete")
    finally:
        hb_done.set()
        hb_thread.join(timeout=2)
    print(json.dumps({"ok": True, "result_zip": str(result_zip)}))


if __name__ == "__main__":
    main()
'''


def parse_size(text):
    """Parse WxH render dimensions into [width, height]."""
    if isinstance(text, (list, tuple)) and len(text) == 2:
        w, h = text
    else:
        require(isinstance(text, str), "Size must be formatted as WxH, e.g. 1280x800.")
        match = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", text)
        require(match is not None, "Size must be formatted as WxH, e.g. 1280x800.")
        w, h = int(match[1]), int(match[2])
    require(
        type(w) is int
        and type(h) is int
        and 256 <= w <= 3840
        and 256 <= h <= 2160
        and w % 2 == 0
        and h % 2 == 0,
        "Size must be even dimensions within 256x256..3840x2160.",
    )
    return [w, h]


def validate_samples(value):
    """Require an integer Cycles sample count in [8, 1024]."""
    require(
        type(value) is int and 8 <= value <= 1024,
        "Samples must be an integer between 8 and 1024.",
    )
    return value


def validate_output_dir(path):
    """Reject UNC paths, symlinks/junctions, and existing output folders."""
    require(
        not path.drive.startswith("\\\\")
        and not any(p.is_symlink() or p.is_junction() for p in (path, *path.parents))
        and not path.exists(),
        "Choose a new unlinked output directory.",
    )
    return path


def locate_tool(env_var, binary):
    """Locate an optional CLI binary by env var or PATH without running it."""
    override = os.environ.get(env_var)
    if override:
        candidate = Path(override)
        if candidate.is_file():
            return candidate, "env"
    found = shutil.which(binary)
    if found:
        return Path(found), "path"
    return None, None


def status():
    """Return offline local readiness for Google AI Ultra cloud GPU workflows."""
    colab_exe, colab_src = locate_tool("CAD_COLAB_CLI", "colab")
    gcloud_exe, gcloud_src = locate_tool("CAD_GCLOUD_CLI", "gcloud")
    uv_exe, uv_src = locate_tool("CAD_UV_CLI", "uv")
    return {
        "platform": platform.system(),
        "wsl_required": False,
        "tools": {
            "colab": {"available": colab_exe is not None, "source": colab_src},
            "gcloud": {"available": gcloud_exe is not None, "source": gcloud_src},
            "uv": {"available": uv_exe is not None, "source": uv_src},
        },
        "providers": {
            "colab": {
                "ready_for_direct_exec": colab_exe is not None,
                "ready_for_staged_notebook": True,
                "install_hint": "uv tool install google-colab-cli",
                "note": "Uses Google AI Ultra Colab compute units natively without WSL; --stage-only works without CLI.",
            },
            "gcp-batch": {
                "ready_for_staged_kit": True,
                "gcloud_detected": gcloud_exe is not None,
                "install_hint": "gcloud auth login",
                "note": "Stages GPU/CPU batch.json kits for explicit operator submission using GCP credits.",
            },
        },
        "gpu_tiers": GPU_TIERS,
        "workload_routing": WORKLOAD_ROUTING,
    }


def canonical_live_bytes(scene):
    """Return deterministic UTF-8 JSON bytes for a staged studio scene."""
    return json.dumps(
        scene, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf8")


def _build_studio_bundle(
    scene,
    expected,
    *,
    device,
    size,
    samples,
    blender_version=DEFAULT_BLENDER_VERSION,
    blender_sha256=None,
):
    require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
    require(
        re.fullmatch(r"\d+\.\d+\.\d+", blender_version) is not None,
        "Choose a numeric Blender release like 4.3.2.",
    )
    if blender_sha256 is not None:
        require(
            re.fullmatch(r"[0-9a-fA-F]{64}", blender_sha256) is not None,
            "Expected a 64-character SHA-256 hex digest for blender_sha256.",
        )

    live_bytes = canonical_live_bytes(scene)
    live_sha = records.sha(live_bytes)
    job_payload = {
        "size": size,
        "samples": samples,
        "device": device,
        "materials": {k: v["material"] for k, v in expected.items()},
        "blender_version": blender_version,
    }
    if blender_sha256:
        job_payload["blender_sha256"] = blender_sha256.lower()
    job_bytes = json.dumps(job_payload, sort_keys=True, indent=2).encode("utf8")

    integrations = core.ROOT / "integrations"
    payloads = {
        "live.json": live_bytes,
        "job.json": job_bytes,
        "live.py": records.regular(integrations / "live.py").read_bytes(),
        "lab_blender.py": records.regular(integrations / "lab_blender.py").read_bytes(),
        "lab_worker.py": records.regular(integrations / "lab_worker.py").read_bytes(),
    }
    manifest = {
        "schema": BUNDLE_SCHEMA,
        "live_sha256": live_sha,
        "revision": scene["revision"],
        "files": {name: records.sha(raw) for name, raw in payloads.items()},
    }
    manifest_bytes = json.dumps(manifest, sort_keys=True, indent=2).encode("utf8")

    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as zf:
        for name, raw in payloads.items():
            zf.writestr(name, raw)
        zf.writestr("bundle_manifest.json", manifest_bytes)
    return buf.getvalue(), live_sha


def _studio_notebook(gpu_tier, device, size, samples):
    def cell(kind, key, source):
        entry = {"cell_type": kind, "id": key, "metadata": {}, "source": source}
        if kind == "code":
            entry.update(execution_count=None, outputs=[])
        return entry

    intro = (
        f"# CAD Workshop Cloud GPU Render ({gpu_tier} · {device})\n\n"
        f"Target resolution: `{size[0]}x{size[1]}`, samples: `{samples}`.\n\n"
        "1. Select a GPU runtime (`Runtime -> Change runtime type -> "
        f"{gpu_tier} GPU`).\n"
        "2. Upload `job_bundle.zip` to `/content/cad_job.zip` (and `run_cloud_studio.py`).\n"
        "3. Run the cells below once, then download `/content/cad_result.zip` and "
        "import locally with `cad lab studio <name> --import-cloud cad_result.zip`.\n"
    )
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {
                "name": "python3",
                "display_name": "Python 3",
                "language": "python",
            },
            "accelerator": "GPU",
        },
        "cells": [
            cell("markdown", "intro", intro),
            cell(
                "code",
                "check_gpu",
                "import subprocess\n"
                "subprocess.run(['nvidia-smi'], check=True)\n",
            ),
            cell(
                "code",
                "run_render",
                "import os, subprocess, sys\n"
                "os.environ.setdefault('CAD_JOB_ZIP', '/content/cad_job.zip')\n"
                "os.environ.setdefault('CAD_RESULT_ZIP', '/content/cad_result.zip')\n"
                "subprocess.run([sys.executable, 'run_cloud_studio.py'], check=True)\n",
            ),
            cell(
                "code",
                "inspect_result",
                "import json\n"
                "from zipfile import ZipFile\n"
                "with ZipFile('/content/cad_result.zip') as zf:\n"
                "    manifest = json.loads(zf.read('manifest.json'))\n"
                "    gpu = json.loads(zf.read('gpu.json'))\n"
                "print('GPU:', gpu)\n"
                "print('Manifest:', json.dumps(manifest, indent=2))\n",
            ),
        ],
    }


def _studio_batch_spec(gpu_tier, *, spot=False):
    spec = GPU_TIERS[gpu_tier]
    policy = {
        "machineType": spec["gcp_machine_type"],
        "accelerators": [
            {
                "type": spec["gcp_accelerator_type"],
                "count": str(spec["gcp_accelerator_count"]),
            }
        ],
        "provisioningModel": "SPOT" if spot else "STANDARD",
    }
    task = {
        "computeResource": {"cpuMilli": "4000", "memoryMib": "14336"},
        "maxRunDuration": "1800s",
        "maxRetryCount": 0,
        "environment": {
            "variables": {
                "GCS_INPUT_URI": "gs://BUCKET/cad_job.zip",
                "GCS_OUTPUT_URI": "gs://BUCKET/cad_result.zip",
            }
        },
        "runnables": [
            {
                "script": {
                    "text": (
                        "#!/bin/bash\nset -euo pipefail\n"
                        "export DEBIAN_FRONTEND=noninteractive\n"
                        "apt-get update -qq && apt-get install -y -qq --no-install-recommends "
                        "ca-certificates python3 xz-utils libgl1 libxi6 libxrender1 "
                        "libxxf86vm1 libxfixes3 libsm6 libxkbcommon0 libwayland-client0\n"
                        "cat <<'RUNNER' > /tmp/run_cloud_studio.py\n"
                        + REMOTE_STUDIO_RUNNER
                        + "\nRUNNER\n"
                        "python3 /tmp/run_cloud_studio.py\n"
                    )
                }
            }
        ],
    }
    return {
        "taskGroups": [{"taskCount": "1", "parallelism": "1", "taskSpec": task}],
        "allocationPolicy": {
            "instances": [{"policy": policy, "installGpuDrivers": True}],
            "serviceAccount": {"email": "SERVICE_ACCOUNT_EMAIL"},
        },
        "logsPolicy": {"destination": "CLOUD_LOGGING"},
    }


def _studio_readme(project_name, provider, gpu_tier, device, size, samples):
    lines = [
        f"# Staged Cloud GPU Studio Render ({provider})",
        "",
        "Nothing has been uploaded or submitted automatically.",
        "",
        f"- **GPU Tier**: `{gpu_tier}` ({GPU_TIERS[gpu_tier]['vram_gib']} GiB VRAM)",
        f"- **Cycles Backend**: `{device}`",
        f"- **Resolution / Samples**: `{size[0]}x{size[1]}` @ `{samples}` samples",
        "- **Master**: local `design.toml` remains authoritative.",
        "",
    ]
    if provider == "colab":
        lines.extend(
            [
                "## Run in Google Colab",
                "1. Open `studio_gpu.ipynb` in Colab (or connect via Colab MCP).",
                "2. Upload `job_bundle.zip` as `/content/cad_job.zip` and `run_cloud_studio.py`.",
                "3. Run the notebook cells, download `/content/cad_result.zip`, and disconnect runtime.",
                "4. Import and verify locally:",
                f"   `./cad lab studio {project_name} --import-cloud path/to/cad_result.zip --json`",
            ]
        )
    else:
        lines.extend(
            [
                "## Run in Google Cloud Batch",
                "1. Upload `job_bundle.zip` to a private GCS bucket and update `GCS_INPUT_URI` / `GCS_OUTPUT_URI` in a copy of `batch.json`.",
                "2. Replace `SERVICE_ACCOUNT_EMAIL` with a dedicated least-privilege Batch service account.",
                "3. Submit with explicit operator approval:",
                "   `gcloud batch jobs submit JOB_ID --project=PROJECT_ID --location=REGION --config=batch.json`",
                "4. Download `cad_result.zip` from GCS and verify locally:",
                f"   `./cad lab studio {project_name} --import-cloud path/to/cad_result.zip --json`",
            ]
        )
    return "\n".join(lines) + "\n"


def stage_studio(
    project_name,
    *,
    provider,
    gpu_tier="L4",
    device="OPTIX",
    size=None,
    samples=None,
    assembly=False,
    framing=False,
    high_mem=False,
    spot=False,
    output=None,
    blender_version=DEFAULT_BLENDER_VERSION,
    blender_sha256=None,
):
    """Stage an offline, hash-pinned cloud GPU studio bundle without submitting."""
    from .lab.studio import prepare_scene

    require(provider in PROVIDERS, f"Choose cloud provider from {', '.join(PROVIDERS)}.")
    require(gpu_tier in GPU_TIERS, f"Choose GPU tier from {', '.join(GPU_TIERS)}.")
    require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
    resolved_size = list(station.SIZE) if size is None else parse_size(size)
    resolved_samples = station.SAMPLES if samples is None else validate_samples(samples)
    if output is not None:
        validate_output_dir(output)

    folder = records.project(project_name)
    _rec, _spec, scene, expected = prepare_scene(folder, assembly, framing)
    bundle_bytes, live_sha = _build_studio_bundle(
        scene,
        expected,
        device=device,
        size=resolved_size,
        samples=resolved_samples,
        blender_version=blender_version,
        blender_sha256=blender_sha256,
    )

    files = {
        "job_bundle.zip": bundle_bytes,
        "run_cloud_studio.py": REMOTE_STUDIO_RUNNER,
        "README.md": _studio_readme(
            project_name, provider, gpu_tier, device, resolved_size, resolved_samples
        ),
    }
    if provider == "colab":
        files["studio_gpu.ipynb"] = (
            json.dumps(
                _studio_notebook(gpu_tier, device, resolved_size, resolved_samples),
                indent=2,
            )
            + "\n"
        )
    else:
        files["batch.json"] = (
            json.dumps(_studio_batch_spec(gpu_tier, spot=spot), indent=2) + "\n"
        )

    dest = write(files, "cloud-studio", output)
    digests = {
        name: hashlib.sha256(
            val if isinstance(val, bytes) else val.encode("utf8")
        ).hexdigest()
        for name, val in files.items()
    }
    return {
        "submitted": False,
        "provider": provider,
        "gpu_tier": gpu_tier,
        "high_mem": bool(high_mem and GPU_TIERS[gpu_tier]["colab_high_mem"]),
        "spot": bool(spot) if provider == "gcp-batch" else False,
        "device": device,
        "size": resolved_size,
        "samples": resolved_samples,
        "live_sha256": live_sha,
        "bundle_sha256": digests["job_bundle.zip"],
        "sha256": digests,
        "directory": str(dest),
    }


def _colab_base_args(colab_exe, auth):
    args = [str(colab_exe), f"--auth={auth}"]
    cfg = os.environ.get("CAD_COLAB_CONFIG")
    if cfg:
        args.extend(["--config", cfg])
    return args


def _scrub_error_detail(text):
    clean = str(text or "").strip()
    clean = re.sub(r"(https?://[^\s\"'?]+)\?[^\s\"']+", r"\1?[redacted]", clean)
    clean = re.sub(r"(?<![A-Za-z])[A-Za-z]:(?:\\|/(?!/))[^\s\"']+", "<path>", clean)
    clean = re.sub(r"/(?:Users|home)/[^\s\"']+", "<path>", clean)
    return clean[-400:]


def _prune_failed_archives(failed_dir: Path, *, keep: int = 5):
    """Delete oldest *.zip archives beyond `keep` by mtime, ignoring OSError."""
    try:
        candidates = list(Path(failed_dir).glob("*.zip"))
    except OSError:
        return
    stamped = []
    for path in candidates:
        try:
            if path.is_file() and not path.is_symlink():
                stamped.append((path.stat().st_mtime, path))
        except OSError:
            continue
    stamped.sort(key=lambda item: item[0], reverse=True)
    for _mtime, old in stamped[max(0, int(keep)) :]:
        try:
            old.unlink()
        except OSError:
            pass


def _save_failed_archive(local_result: Path, session: str):
    if local_result.is_file():
        try:
            failed_dir = core.data_root() / ".cad" / "cloud_failed"
            failed_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local_result, failed_dir / f"{session}.zip")
            _prune_failed_archives(failed_dir)
        except OSError:
            pass


def _run_colab(colab_exe, auth, args, *, timeout=180, retries=3):
    cmd = [*_colab_base_args(colab_exe, auth), *args]
    max_retries = max(0, int(retries))
    for attempt in range(max_retries + 1):
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf8",
            errors="replace",
            timeout=timeout,
        )
        if proc.returncode == 0:
            return proc
        combined = f"{proc.stderr or ''}\n{proc.stdout or ''}"
        if re.search(
            r"accounts\.google\.com/o/oauth2|code_challenge=|InstalledAppFlow|please visit this url",
            combined,
            re.I,
        ):
            raise ValueError(
                "Google Colab CLI is not signed in. Run 'colab usage' once in PowerShell "
                "to complete Google OAuth sign-in, then retry."
            )
        if attempt < max_retries and _COLAB_LOCK_RE.search(combined):
            delay = _COLAB_RETRY_DELAYS[min(attempt, len(_COLAB_RETRY_DELAYS) - 1)]
            time.sleep(delay)
            continue
        detail = _scrub_error_detail(proc.stderr or proc.stdout or "")
        raise ValueError(
            f"google-colab-cli command {' '.join(args[:2])} failed"
            + (f": {detail}" if detail else ".")
        )


def colab_usage(*, auth="oauth2") -> dict:
    """Query Google Colab compute unit balance on demand (never call in status())."""
    require(auth in AUTH_MODES, "Choose auth mode oauth2 or adc.")
    colab_exe, _ = locate_tool("CAD_COLAB_CLI", "colab")
    require(
        colab_exe is not None,
        "google-colab-cli ('colab') not found. Install natively on Windows with "
        "`uv tool install google-colab-cli` (no WSL required).",
    )
    proc = _run_colab(colab_exe, auth, ["usage"], timeout=30)
    text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    m_bal = re.search(r"Current balance:\s*([0-9.]+)\s*compute units", text, re.I)
    m_rate = re.search(r"Usage rate:\s*([0-9.]+)/hr", text, re.I)
    m_active = re.search(r"Active assignments:\s*(\d+)", text, re.I)
    return {
        "available": True,
        "balance_cu": float(m_bal[1]) if m_bal else None,
        "usage_rate_per_hr": float(m_rate[1]) if m_rate else None,
        "active_assignments": int(m_active[1]) if m_active else None,
    }


def execute_colab_studio(
    project_name,
    *,
    gpu_tier="L4",
    device="OPTIX",
    size=None,
    samples=None,
    assembly=False,
    framing=False,
    high_mem=False,
    auth="oauth2",
    timeout_s=900,
    output=None,
    blender_version=DEFAULT_BLENDER_VERSION,
    blender_sha256=None,
):
    """Run an ephemeral GPU studio render on Colab and verify before publishing."""
    from .lab.studio import prepare_scene

    require(gpu_tier in GPU_TIERS, f"Choose GPU tier from {', '.join(GPU_TIERS)}.")
    require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
    require(auth in AUTH_MODES, "Choose auth mode oauth2 or adc.")
    resolved_size = list(station.SIZE) if size is None else parse_size(size)
    resolved_samples = station.SAMPLES if samples is None else validate_samples(samples)
    if output is not None:
        validate_output_dir(output)

    colab_exe, _ = locate_tool("CAD_COLAB_CLI", "colab")
    require(
        colab_exe is not None,
        "google-colab-cli ('colab') not found. Install natively on Windows with "
        "`uv tool install google-colab-cli` (no WSL required), or pass --stage-only.",
    )

    folder = records.project(project_name)
    _rec, _spec, scene, expected = prepare_scene(folder, assembly, framing)
    bundle_bytes, _live_sha = _build_studio_bundle(
        scene,
        expected,
        device=device,
        size=resolved_size,
        samples=resolved_samples,
        blender_version=blender_version,
        blender_sha256=blender_sha256,
    )

    session = f"cad-studio-{secrets.token_hex(4)}"
    session_started = False
    runtime_stopped = False

    with TemporaryDirectory(prefix="cad-colab-") as tmp:
        root = Path(tmp)
        local_bundle = root / "cad_job.zip"
        local_runner = root / "run_cloud_studio.py"
        local_result = root / "cad_result.zip"
        local_bundle.write_bytes(bundle_bytes)
        local_runner.write_text(REMOTE_STUDIO_RUNNER, encoding="utf8", newline="\n")

        try:
            new_args = ["new", "-s", session, "--gpu", GPU_TIERS[gpu_tier]["colab_gpu"]]
            if high_mem and GPU_TIERS[gpu_tier]["colab_high_mem"]:
                new_args.append("--high-mem")
            _run_colab(colab_exe, auth, new_args, timeout=240)
            session_started = True
            _run_colab(
                colab_exe,
                auth,
                ["upload", "-s", session, str(local_bundle), "/content/cad_job.zip"],
                timeout=180,
            )
            _run_colab(
                colab_exe,
                auth,
                [
                    "exec",
                    "-s",
                    session,
                    "--timeout",
                    str(timeout_s),
                    "-f",
                    str(local_runner),
                ],
                timeout=timeout_s + 120,
            )
            _run_colab(
                colab_exe,
                auth,
                ["download", "-s", session, "/content/cad_result.zip", str(local_result)],
                timeout=180,
            )
        finally:
            if session_started:
                try:
                    _run_colab(colab_exe, auth, ["stop", "-s", session], timeout=60)
                    runtime_stopped = True
                except (OSError, subprocess.SubprocessError, ValueError):
                    runtime_stopped = False

        summary = verify_and_publish_studio(
            project_name,
            local_result,
            assembly=assembly,
            framing=framing,
            output=output,
            provider="colab",
            gpu_tier=gpu_tier,
            runtime_stopped=runtime_stopped,
        )
        summary["session"] = session
        return summary


def execute_colab_studio_monitored(
    project_name,
    *,
    gpu_tier="L4",
    device="OPTIX",
    size=None,
    samples=None,
    assembly=False,
    framing=False,
    high_mem=False,
    auth="oauth2",
    policy=None,
    expected_s=None,
    hard_timeout_s=None,
    heartbeat_timeout_s=None,
    on_session_start=None,
    on_session_stop=None,
    on_heartbeat=None,
    on_alert=None,
    poll_interval_s=1.0,
    clock=None,
    output=None,
    blender_version=DEFAULT_BLENDER_VERSION,
    blender_sha256=None,
):
    """Run a watchdog-monitored GPU studio render on Colab and always stop the runtime."""
    from .lab.studio import prepare_scene

    require(gpu_tier in GPU_TIERS, f"Choose GPU tier from {', '.join(GPU_TIERS)}.")
    require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
    require(auth in AUTH_MODES, "Choose auth mode oauth2 or adc.")
    resolved_size = list(station.SIZE) if size is None else parse_size(size)
    resolved_samples = station.SAMPLES if samples is None else validate_samples(samples)
    if output is not None:
        validate_output_dir(output)

    if policy is None:
        est_s = (
            expected_s
            if expected_s is not None
            else cloud_watchdog.estimate_expected_seconds(
                "studio_render",
                gpu_tier=gpu_tier,
                size=resolved_size,
                samples=resolved_samples,
            )
        )
        policy = cloud_watchdog.compute_watchdog_policy(
            est_s,
            hard_timeout_s=hard_timeout_s,
            heartbeat_timeout_s=heartbeat_timeout_s,
        )

    colab_exe, _ = locate_tool("CAD_COLAB_CLI", "colab")
    require(
        colab_exe is not None,
        "google-colab-cli ('colab') not found. Install natively on Windows with "
        "`uv tool install google-colab-cli` (no WSL required), or pass --stage-only.",
    )

    folder = records.project(project_name)
    _rec, _spec, scene, expected = prepare_scene(folder, assembly, framing)
    bundle_bytes, _live_sha = _build_studio_bundle(
        scene,
        expected,
        device=device,
        size=resolved_size,
        samples=resolved_samples,
        blender_version=blender_version,
        blender_sha256=blender_sha256,
    )

    session = f"cad-studio-{secrets.token_hex(4)}"
    session_started = False
    runtime_stopped = False

    with TemporaryDirectory(prefix="cad-colab-") as tmp:
        root = Path(tmp)
        local_bundle = root / "cad_job.zip"
        local_runner = root / "run_cloud_studio.py"
        local_result = root / "cad_result.zip"
        local_bundle.write_bytes(bundle_bytes)
        local_runner.write_text(REMOTE_STUDIO_RUNNER, encoding="utf8", newline="\n")

        try:
            new_args = ["new", "-s", session, "--gpu", GPU_TIERS[gpu_tier]["colab_gpu"]]
            if high_mem and GPU_TIERS[gpu_tier]["colab_high_mem"]:
                new_args.append("--high-mem")
            _run_colab(colab_exe, auth, new_args, timeout=240)
            session_started = True
            if on_session_start is not None:
                on_session_start(session)
            _run_colab(
                colab_exe,
                auth,
                ["upload", "-s", session, str(local_bundle), "/content/cad_job.zip"],
                timeout=180,
            )
            exec_cmd = [
                *_colab_base_args(colab_exe, auth),
                "exec",
                "-s",
                session,
                "--timeout",
                str(policy["hard_timeout_s"]),
                "-f",
                str(local_runner),
            ]
            mon_kwargs = {
                "policy": policy,
                "on_heartbeat": on_heartbeat,
                "on_alert": on_alert,
                "poll_interval_s": poll_interval_s,
            }
            if clock is not None:
                mon_kwargs["clock"] = clock
            run_res = cloud_watchdog.run_monitored_command(exec_cmd, **mon_kwargs)
            if run_res["status"] != "succeeded":
                _raise_watchdog_failure(run_res, policy)
            _run_colab(
                colab_exe,
                auth,
                ["download", "-s", session, "/content/cad_result.zip", str(local_result)],
                timeout=180,
            )
        finally:
            if session_started:
                try:
                    _run_colab(colab_exe, auth, ["stop", "-s", session], timeout=60)
                    runtime_stopped = True
                except (OSError, subprocess.SubprocessError, ValueError):
                    runtime_stopped = False
                if on_session_stop is not None:
                    on_session_stop(session, runtime_stopped)

        try:
            summary = verify_and_publish_studio(
                project_name,
                local_result,
                assembly=assembly,
                framing=framing,
                output=output,
                provider="colab",
                gpu_tier=gpu_tier,
                runtime_stopped=runtime_stopped,
            )
        except ValueError:
            _save_failed_archive(local_result, session)
            raise
        summary["session"] = session
        summary["watchdog"] = run_res
        return summary


def _raise_watchdog_failure(run_res, policy):
    tail = _scrub_error_detail(run_res.get("stdout_tail") or "")
    if run_res["status"] == "timed_out":
        exc = TimeoutError(
            f"Colab exec exceeded hard timeout ({policy['hard_timeout_s']}s)."
        )
    elif run_res["status"] == "hung_killed":
        exc = RuntimeError(
            f"Colab exec hung with no heartbeat for {policy['heartbeat_timeout_s']}s."
        )
    else:
        exc = ValueError(
            f"google-colab-cli exec failed (exit {run_res['returncode']})"
            + (f": {tail}" if tail else ".")
        )
    exc.watchdog = run_res
    raise exc


def _safe_extract_result(archive_path, dest_dir):
    path = records.regular(Path(archive_path))
    require(
        0 < path.stat().st_size <= MAX_ARCHIVE_BYTES,
        "Cloud result archive exceeds size bounds.",
    )
    archive_sha = records.sha(path.read_bytes())
    dest_root = dest_dir.resolve()
    names = set()
    with ZipFile(path) as zf:
        for info in zf.infolist():
            name = info.filename
            require(
                bool(name)
                and not info.is_dir()
                and not name.startswith("/")
                and "/" not in name
                and "\\" not in name
                and ":" not in name
                and ".." not in name,
                f"Unsafe member in cloud result archive: {name}",
            )
            require(
                ((info.external_attr >> 16) & 0o170000) != 0o120000,
                f"Symlink member rejected in cloud result archive: {name}",
            )
            require(name not in names, f"Duplicate member in archive: {name}")
            target = (dest_root / name).resolve()
            require(target.parent == dest_root, f"Invalid archive member path: {name}")
            target.write_bytes(zf.read(info))
            names.add(name)
    require(
        names == EXPECTED_RESULT_FILES,
        "Cloud result archive is missing required verification files or has extra files.",
    )
    return archive_sha


def _gpu_telemetry_ok(receipt, gpu_info):
    if not (
        isinstance(gpu_info, dict)
        and isinstance(gpu_info.get("gpu"), str)
        and bool(gpu_info["gpu"].strip())
        and type(gpu_info.get("vram_mib")) is int
        and gpu_info["vram_mib"] > 0
        and isinstance(gpu_info.get("driver"), str)
        and bool(gpu_info["driver"].strip())
    ):
        return False
    telemetry = receipt.get("telemetry", {})
    for view in ("first_render", "warm_render"):
        row = telemetry.get(view, {})
        if not (
            type(row.get("samples")) is int
            and row["samples"] > 0
            and score.finite(row.get("busy_pct"))
            and 0 <= row["busy_pct"] <= 100
            and score.finite(row.get("used_mib"))
            and row["used_mib"] > 0
        ):
            return False
    return True


def _diagnose_backend_failure(receipt, device, log_text, samples):
    """Return a concise, path-free diagnostic summary when device_proof fails."""
    clean_log = log_text.replace("\r\n", "\n")
    fb_match = re.search(
        r"^.*(?:fall(?:ing)?[ -]?back|fell back|switching to CPU|out of memory).*$",
        clean_log,
        re.I | re.M,
    )
    fallback = fb_match.group(0).strip()[:160] if fb_match else None
    blocks = re.split(r"(?m)^STEP ", clean_log)
    view_info = []
    for view in ("first", "warm"):
        step = view + "_render"
        sections = [s for s in blocks if s.startswith(step + "\n")]
        sel = (receipt.get(view) or {}).get("selected")
        if not sections:
            view_info.append(f"{view}:no_step selected={sel}")
            continue
        sec = sections[0]
        reports = re.findall(r"(?m)^\s*\|\s*Path tracing on: (.+)$", sec)
        rendered = bool(re.search(rf"\|\s*Rendered {samples} samples in ", sec))
        rep_txt = reports[0][:120] if reports else "none"
        view_info.append(
            f"{view}:selected={sel} report={rep_txt!r} rendered={rendered}"
        )
    parts = [f"expected={device}/{samples}", *view_info]
    if fallback:
        parts.append(f"fallback={fallback!r}")
    return "; ".join(parts)


def verify_and_publish_studio(
    project_name,
    archive_path,
    *,
    assembly=False,
    framing=False,
    output=None,
    provider=None,
    gpu_tier=None,
    runtime_stopped=None,
):
    """Cryptographically verify a cloud studio result ZIP and publish to out/."""
    from .lab.studio import prepare_scene

    if output is not None:
        validate_output_dir(output)
    folder = records.project(project_name)
    rec, spec, scene, expected = prepare_scene(folder, assembly, framing)
    expected_live_sha = records.sha(canonical_live_bytes(scene))

    with TemporaryDirectory(prefix="cad-cloud-verify-") as tmp:
        root = Path(tmp)
        archive_sha = _safe_extract_result(archive_path, root)
        manifest = intent.decode((root / "manifest.json").read_bytes())
        require(
            manifest.get("schema") == RESULT_SCHEMA,
            "Unsupported cloud result manifest schema.",
        )
        require(
            manifest.get("live_sha256") == expected_live_sha,
            "Cloud result does not match the current checked scene digest.",
        )
        device = manifest.get("device")
        require(device in CYCLES_DEVICES, "Unsupported cloud Cycles device.")
        size = parse_size(manifest.get("size"))
        samples = validate_samples(manifest.get("samples"))

        manifest_files = manifest.get("files", {})
        expected_hashed = EXPECTED_RESULT_FILES - {"manifest.json"}
        require(
            set(manifest_files) == expected_hashed,
            "Cloud manifest file inventory mismatch.",
        )
        for name, expected_sha in manifest_files.items():
            actual_sha = records.sha((root / name).read_bytes())
            require(
                actual_sha == expected_sha,
                f"Cloud result integrity check failed for {name}.",
            )

        gpu_info = intent.decode((root / "gpu.json").read_bytes())
        trial_keys = ("receipt.json", "process.json", "cycles.log", "first.png", "warm.png")
        trial_hashes = {name: manifest_files[name] for name in trial_keys}
        result, _ = stock.evaluate(
            root,
            expected,
            device,
            manifest["source_sha256"],
            trial_hashes,
            system="Linux",
            size=size,
            samples=samples,
        )
        receipt = intent.decode((root / "receipt.json").read_bytes())
        if not result.get("ok"):
            failed = [k for k, v in result.get("checks", {}).items() if not v]
            detail = f" ({', '.join(failed)})" if failed else ""
            ver = f" [blender {result.get('version')}]" if result.get("version") else ""
            diag = ""
            if "backend" in failed:
                log_text = (root / "cycles.log").read_text(encoding="utf8", errors="replace")
                diag = " — " + _diagnose_backend_failure(receipt, device, log_text, samples)
            raise ValueError(
                result.get("failure")
                or f"Cloud Cycles render failed checks{detail}{ver}{diag}."
            )
        gpu_ok = _gpu_telemetry_ok(receipt, gpu_info)
        result["checks"]["gpu_telemetry"] = gpu_ok
        result["ok"] = all(result["checks"].values())
        require(
            result["ok"],
            "Cloud result failed nvidia-smi GPU telemetry verification.",
        )

        require(
            records.read(folder).identity() == rec.identity()
            and intent.current(folder) == spec,
            "Design or requirements changed during render.",
        )

        result.update(
            device=device,
            blend_sha256=manifest["source_sha256"],
            source=rec.identity(),
            intent_sha256=intent.digest(spec),
            execution="cloud",
            cloud={
                "provider": provider or "imported",
                "gpu_tier": gpu_tier,
                "gpu_info": gpu_info,
                "device": device,
                "size": size,
                "samples": samples,
                "runtime_stopped": runtime_stopped,
                "result_sha256": archive_sha,
            },
        )
        dest = output or folder / "out" / datetime.now(UTC).strftime(
            "studio-cloud-%Y%m%d-%H%M%S-%fZ"
        )
        write(
            {
                "studio.blend": (root / "source.blend").read_bytes(),
                "hero.png": (root / "first.png").read_bytes(),
                "detail.png": (root / "warm.png").read_bytes(),
                "checks.json": result,
            },
            "studio",
            dest,
        )
    return {
        "directory": str(dest),
        "execution": "cloud",
        "provider": provider or "imported",
        "gpu_tier": gpu_tier,
        "gpu_info": gpu_info,
        "runtime_stopped": runtime_stopped,
        "device": device,
        "size": size,
        "samples": samples,
        "checks": result["checks"],
        "components": len(expected),
    }


def _build_sim_bundle(folder, *, study, native=False):
    require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
    simulation.compatible(folder, study)
    study_path = folder / "src" / f"{study}.toml"
    require(
        study_path.is_file(),
        f"Missing {study_path.name}. Initialize first with: ./cad simulate {folder.name} --study {study} --init",
    )
    rec = records.read(folder)
    intent.checked(rec)

    design_bytes = records.regular(folder / "design.toml").read_bytes()
    study_bytes = records.regular(study_path).read_bytes()
    payloads = {
        "design.toml": design_bytes,
        f"{study}.toml": study_bytes,
    }
    manifest = {
        "schema": SIM_BUNDLE_SCHEMA,
        "study": study,
        "native": bool(native),
        "revision": rec.directory.name,
        "solver_compute_class": "cpu_primary",
        "files": {name: records.sha(raw) for name, raw in payloads.items()},
    }
    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as zf:
        for name, raw in payloads.items():
            zf.writestr(name, raw)
        zf.writestr(
            "bundle_manifest.json",
            json.dumps(manifest, sort_keys=True, indent=2).encode("utf8"),
        )
    return buf.getvalue(), {
        "design_sha256": manifest["files"]["design.toml"],
        "study_sha256": manifest["files"][f"{study}.toml"],
        "revision": rec.directory.name,
    }


def _sim_batch_spec(
    compute="CPU",
    *,
    spot=False,
    gcs_input_uri="gs://BUCKET/sim_bundle.zip",
    gcs_output_uri="gs://BUCKET/cad_sim_result.zip",
    service_account="SERVICE_ACCOUNT_EMAIL",
):
    profile = SIM_COMPUTE_PROFILES[compute]
    policy = {
        "machineType": profile["gcp_machine_type"],
        "provisioningModel": "SPOT" if spot else "STANDARD",
    }
    if profile["gcp_accelerator_type"]:
        policy["accelerators"] = [
            {"type": profile["gcp_accelerator_type"], "count": "1"}
        ]
    return {
        "taskGroups": [
            {
                "taskCount": "1",
                "parallelism": "1",
                "taskSpec": {
                    "computeResource": {"cpuMilli": "8000", "memoryMib": "24576"},
                    "maxRunDuration": "3600s",
                    "maxRetryCount": 0,
                    "environment": {
                        "variables": {
                            "GCS_INPUT_URI": gcs_input_uri,
                            "GCS_OUTPUT_URI": gcs_output_uri,
                        }
                    },
                    "runnables": [
                        {
                            "script": {
                                "text": (
                                    "#!/bin/bash\nset -euo pipefail\n"
                                    "export DEBIAN_FRONTEND=noninteractive\n"
                                    "apt-get update -qq && apt-get install -y -qq --no-install-recommends "
                                    "ca-certificates curl git python3 unzip\n"
                                    "cat <<'RUNNER' > /tmp/run_cloud_sim.py\n"
                                    + REMOTE_SIM_RUNNER
                                    + "\nRUNNER\n"
                                    "python3 /tmp/run_cloud_sim.py\n"
                                )
                            }
                        }
                    ],
                },
            }
        ],
        "allocationPolicy": {
            "instances": [
                {
                    "policy": policy,
                    **({"installGpuDrivers": True} if profile["gcp_accelerator_type"] else {}),
                }
            ],
            "serviceAccount": {"email": service_account},
        },
        "logsPolicy": {"destination": "CLOUD_LOGGING"},
    }


def stage_simulation(
    project_name,
    *,
    study,
    provider,
    compute="CPU",
    native=False,
    spot=False,
    output=None,
):
    """Stage an offline cloud simulation bundle without submitting."""
    require(provider in PROVIDERS, f"Choose cloud provider from {', '.join(PROVIDERS)}.")
    require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
    require(
        compute in SIM_COMPUTE_PROFILES,
        f"Choose compute profile from {', '.join(SIM_COMPUTE_PROFILES)}.",
    )
    if output is not None:
        validate_output_dir(output)

    folder = records.project(project_name)
    bundle_bytes, _meta = _build_sim_bundle(folder, study=study, native=native)

    profile = SIM_COMPUTE_PROFILES[compute]
    runner_src = REMOTE_SIM_RUNNER
    readme = "\n".join(
        [
            f"# Staged Cloud Simulation Kit ({provider} · {study})",
            "",
            "Nothing has been submitted. `solver_compute_class`: `cpu_primary`.",
            "",
            f"- **Selected compute profile**: `{compute}` ({profile['gcp_machine_type']})",
            f"- **Note**: {profile['note']}",
            "- Stock Gmsh, CalculiX, OpenFOAM, Elmer, and EnergyPlus do not use GPU CUDA cores.",
            "",
        ]
    )
    files = {
        "sim_bundle.zip": bundle_bytes,
        "run_cloud_sim.py": runner_src,
        "README.md": readme,
    }
    if provider == "colab":
        nb = {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {
                "kernelspec": {
                    "name": "python3",
                    "display_name": "Python 3",
                    "language": "python",
                }
            },
            "cells": [
                {"cell_type": "markdown", "id": "intro", "metadata": {}, "source": readme},
                {
                    "cell_type": "code",
                    "id": "run",
                    "metadata": {},
                    "execution_count": None,
                    "outputs": [],
                    "source": "import subprocess, sys\nsubprocess.run([sys.executable, 'run_cloud_sim.py'], check=True)\n",
                },
            ],
        }
        files["sim_cloud.ipynb"] = json.dumps(nb, indent=2) + "\n"
    else:
        files["batch.json"] = (
            json.dumps(_sim_batch_spec(compute, spot=spot), indent=2) + "\n"
        )

    dest = write(files, "cloud-sim", output)
    digests = {
        name: hashlib.sha256(
            val if isinstance(val, bytes) else val.encode("utf8")
        ).hexdigest()
        for name, val in files.items()
    }
    return {
        "submitted": False,
        "provider": provider,
        "study": study,
        "compute": compute,
        "native": bool(native),
        "spot": bool(spot) if provider == "gcp-batch" else False,
        "solver_compute_class": "cpu_primary",
        "bundle_sha256": digests["sim_bundle.zip"],
        "sha256": digests,
        "directory": str(dest),
    }


def _safe_extract_sim_archive(archive_path, dest_dir):
    path = records.regular(Path(archive_path))
    require(
        0 < path.stat().st_size <= MAX_ARCHIVE_BYTES,
        "Cloud simulation archive exceeds size bounds.",
    )
    archive_sha = records.sha(path.read_bytes())
    dest_root = dest_dir.resolve()
    files = set()
    total_bytes = 0
    with ZipFile(path) as zf:
        for info in zf.infolist():
            name = info.filename
            require(
                bool(name)
                and not name.startswith("/")
                and "\\" not in name
                and ":" not in name
                and ".." not in Path(name).parts,
                f"Unsafe member in cloud simulation archive: {name}",
            )
            require(
                ((info.external_attr >> 16) & 0o170000) != 0o120000,
                f"Symlink member rejected in cloud simulation archive: {name}",
            )
            target = (dest_root / name).resolve()
            require(
                target.is_relative_to(dest_root) and target != dest_root,
                f"Invalid archive member path: {name}",
            )
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            require(name not in files, f"Duplicate member in archive: {name}")
            raw = zf.read(info)
            total_bytes += len(raw)
            require(
                total_bytes <= MAX_ARCHIVE_BYTES * 4,
                "Cloud simulation archive uncompressed size exceeds bounds.",
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            files.add(name)
    return archive_sha, files


def verify_and_publish_simulation(
    project_name,
    archive_path,
    *,
    study,
    native=False,
    output=None,
    provider=None,
    compute=None,
    runtime_stopped=None,
) -> dict:
    """Cryptographically verify a cloud simulation result ZIP and publish to out/."""
    require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
    if output is not None:
        validate_output_dir(Path(output))

    folder = records.project(project_name)
    simulation.compatible(folder, study)
    study_path = folder / "src" / f"{study}.toml"
    require(
        study_path.is_file(),
        f"Missing {study_path.name}. Initialize first with: ./cad simulate {project_name} --study {study} --init",
    )
    expected_design_sha = records.sha(records.regular(folder / "design.toml").read_bytes())
    expected_study_sha = records.sha(records.regular(study_path).read_bytes())

    with TemporaryDirectory(prefix="cad-cloud-sim-verify-") as tmp:
        root = Path(tmp)
        archive_sha, extracted = _safe_extract_sim_archive(archive_path, root)
        require(
            "sim_manifest.json" in extracted,
            "Cloud simulation archive missing sim_manifest.json.",
        )
        manifest = intent.decode((root / "sim_manifest.json").read_bytes())
        require(
            manifest.get("schema") == SIM_RESULT_SCHEMA,
            "Unsupported cloud simulation manifest schema.",
        )
        require(
            manifest.get("study") == study,
            "Cloud simulation archive study mismatch.",
        )
        if native:
            require(
                bool(manifest.get("native")),
                "Cloud simulation did not run the native solver.",
            )
        require(
            manifest.get("design_sha256") == expected_design_sha,
            "Cloud simulation result does not match the current design.toml.",
        )
        require(
            manifest.get("study_sha256") == expected_study_sha,
            f"Cloud simulation result does not match the current src/{study}.toml.",
        )
        manifest_files = manifest.get("files")
        require(
            isinstance(manifest_files, dict) and bool(manifest_files),
            "Cloud simulation manifest missing file inventory.",
        )
        payload_names = extracted - {"sim_manifest.json"}
        require(
            set(manifest_files) == payload_names,
            "Cloud simulation manifest file inventory mismatch.",
        )
        for rel, expected_sha in manifest_files.items():
            require(
                rel != "cloud_meta.json",
                "Unexpected cloud_meta.json in simulation archive.",
            )
            actual_sha = records.sha((root / rel).read_bytes())
            require(
                actual_sha == expected_sha,
                f"Cloud simulation integrity check failed for {rel}.",
            )

        require(
            "results.json" in manifest_files and (root / "results.json").is_file(),
            "Cloud simulation archive missing results.json.",
        )
        try:
            results_data = json.loads((root / "results.json").read_text(encoding="utf8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("Invalid results.json in cloud simulation archive.") from exc
        require(
            isinstance(results_data, dict),
            "Invalid results.json in cloud simulation archive.",
        )
        json.dumps(results_data, allow_nan=False)

        require(
            records.sha(records.regular(folder / "design.toml").read_bytes())
            == expected_design_sha
            and records.sha(records.regular(study_path).read_bytes())
            == expected_study_sha,
            "Design or study settings changed during cloud simulation.",
        )

        cloud_meta = {
            "schema": SIM_RESULT_SCHEMA,
            "execution": "cloud",
            "provider": provider or "imported",
            "compute": compute,
            "study": study,
            "native": bool(manifest.get("native")),
            "runtime_stopped": runtime_stopped,
            "design_sha256": expected_design_sha,
            "study_sha256": expected_study_sha,
            "result_sha256": archive_sha,
        }
        (root / "cloud_meta.json").write_text(
            json.dumps(cloud_meta, indent=2, allow_nan=False) + "\n",
            encoding="utf8",
        )

        dest = (
            Path(output)
            if output is not None
            else folder
            / "out"
            / datetime.now(UTC).strftime(f"sim-cloud-{study}-%Y%m%d-%H%M%S-%fZ")
        )
        require(
            not dest.exists() and not dest.is_symlink(),
            "Choose an unused output folder.",
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=dest.parent) as stage_tmp:
            stage = Path(stage_tmp) / "ready"
            shutil.copytree(root, stage)
            require(not dest.exists(), "Output folder appeared during simulation publish.")
            stage.rename(dest)

    return {
        "directory": str(dest),
        "execution": "cloud",
        "provider": provider or "imported",
        "compute": compute,
        "study": study,
        "native": bool(manifest.get("native")),
        "runtime_stopped": runtime_stopped,
        "solver_compute_class": "cpu_primary",
        "engine": results_data.get("engine"),
        "metrics": results_data.get("metrics"),
        "checks": results_data.get("checks"),
        "result_sha256": archive_sha,
    }


def execute_colab_simulation_monitored(
    project_name,
    *,
    study,
    compute="CPU",
    native=False,
    auth="oauth2",
    policy=None,
    expected_s=None,
    hard_timeout_s=None,
    heartbeat_timeout_s=None,
    on_session_start=None,
    on_session_stop=None,
    on_heartbeat=None,
    on_alert=None,
    poll_interval_s=1.0,
    clock=None,
    output=None,
) -> dict:
    """Run a watchdog-monitored engineering simulation on Colab and always stop the runtime."""
    require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
    require(
        compute in SIM_COMPUTE_PROFILES,
        f"Choose compute profile from {', '.join(SIM_COMPUTE_PROFILES)}.",
    )
    require(auth in AUTH_MODES, "Choose auth mode oauth2 or adc.")
    if output is not None:
        validate_output_dir(Path(output))

    if policy is None:
        est_s = (
            expected_s
            if expected_s is not None
            else cloud_watchdog.estimate_expected_seconds(
                "simulation", native=bool(native)
            )
        )
        policy = cloud_watchdog.compute_watchdog_policy(
            est_s,
            hard_timeout_s=hard_timeout_s,
            heartbeat_timeout_s=heartbeat_timeout_s,
        )

    colab_exe, _ = locate_tool("CAD_COLAB_CLI", "colab")
    require(
        colab_exe is not None,
        "google-colab-cli ('colab') not found. Install natively on Windows with "
        "`uv tool install google-colab-cli` (no WSL required), or pass --stage-only.",
    )

    folder = records.project(project_name)
    bundle_bytes, _meta = _build_sim_bundle(folder, study=study, native=native)

    session = f"cad-sim-{secrets.token_hex(4)}"
    session_started = False
    runtime_stopped = False

    with TemporaryDirectory(prefix="cad-colab-sim-") as tmp:
        root = Path(tmp)
        local_bundle = root / "sim_bundle.zip"
        local_runner = root / "run_cloud_sim.py"
        local_result = root / "cad_sim_result.zip"
        local_bundle.write_bytes(bundle_bytes)
        local_runner.write_text(REMOTE_SIM_RUNNER, encoding="utf8", newline="\n")

        try:
            new_args = ["new", "-s", session]
            colab_gpu = SIM_COMPUTE_PROFILES[compute]["colab_gpu"]
            if colab_gpu:
                new_args.extend(["--gpu", colab_gpu])
            _run_colab(colab_exe, auth, new_args, timeout=240)
            session_started = True
            if on_session_start is not None:
                on_session_start(session)
            _run_colab(
                colab_exe,
                auth,
                ["upload", "-s", session, str(local_bundle), "/content/sim_bundle.zip"],
                timeout=180,
            )
            exec_cmd = [
                *_colab_base_args(colab_exe, auth),
                "exec",
                "-s",
                session,
                "--timeout",
                str(policy["hard_timeout_s"]),
                "-f",
                str(local_runner),
            ]
            mon_kwargs = {
                "policy": policy,
                "on_heartbeat": on_heartbeat,
                "on_alert": on_alert,
                "poll_interval_s": poll_interval_s,
            }
            if clock is not None:
                mon_kwargs["clock"] = clock
            run_res = cloud_watchdog.run_monitored_command(exec_cmd, **mon_kwargs)
            if run_res["status"] != "succeeded":
                _raise_watchdog_failure(run_res, policy)
            _run_colab(
                colab_exe,
                auth,
                ["download", "-s", session, "/content/cad_sim_result.zip", str(local_result)],
                timeout=180,
            )
        finally:
            if session_started:
                try:
                    _run_colab(colab_exe, auth, ["stop", "-s", session], timeout=60)
                    runtime_stopped = True
                except (OSError, subprocess.SubprocessError, ValueError):
                    runtime_stopped = False
                if on_session_stop is not None:
                    on_session_stop(session, runtime_stopped)

        try:
            summary = verify_and_publish_simulation(
                project_name,
                local_result,
                study=study,
                native=native,
                output=output,
                provider="colab",
                compute=compute,
                runtime_stopped=runtime_stopped,
            )
        except ValueError:
            _save_failed_archive(local_result, session)
            raise
        summary["session"] = session
        summary["watchdog"] = run_res
        return summary


def _validate_gcp_token(value, label, pattern):
    require(
        isinstance(value, str)
        and bool(value)
        and value.strip() == value
        and not value.startswith("-")
        and ".." not in value
        and re.fullmatch(pattern, value) is not None,
        f"Invalid {label}.",
    )
    return value


def _run_gcloud(gcloud_exe, args, *, timeout=180):
    proc = subprocess.run(
        [str(gcloud_exe), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        detail = _scrub_error_detail(proc.stderr or proc.stdout or "")
        raise ValueError(
            f"gcloud command {' '.join(args[:3])} failed"
            + (f": {detail}" if detail else ".")
        )
    return proc


def submit_gcp_batch(
    project_name,
    *,
    gcp_project,
    region,
    bucket,
    service_account,
    task="studio_render",
    gpu_tier="L4",
    device="OPTIX",
    size=None,
    samples=None,
    assembly=False,
    framing=False,
    study=None,
    native=False,
    compute="CPU",
    spot=False,
) -> dict:
    """Explicitly upload a bundle to GCS and submit a Google Cloud Batch job."""
    require(task in ("studio_render", "simulation"), f"Unsupported cloud task: {task}")
    clean_project = _validate_gcp_token(
        gcp_project, "GCP project ID", r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}"
    )
    clean_region = _validate_gcp_token(
        region, "GCP region", r"[a-z0-9][a-z0-9-]{1,62}"
    )
    raw_bucket = bucket[5:] if isinstance(bucket, str) and bucket.startswith("gs://") else bucket
    clean_bucket = _validate_gcp_token(
        raw_bucket, "GCS bucket name", r"[a-z0-9][a-z0-9._-]{1,220}"
    )
    clean_sa = _validate_gcp_token(
        service_account,
        "GCP service account email",
        r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}@[A-Za-z0-9][A-Za-z0-9.-]{0,252}",
    )

    gcloud_exe, _ = locate_tool("CAD_GCLOUD_CLI", "gcloud")
    require(
        gcloud_exe is not None,
        "Google Cloud CLI ('gcloud') not found. Install Google Cloud SDK or pass --stage-only.",
    )

    folder = records.project(project_name)
    batch_job_id = (
        f"cad-{'studio' if task == 'studio_render' else 'sim'}-{secrets.token_hex(6)}"
    )

    if task == "studio_render":
        from .lab.studio import prepare_scene

        require(gpu_tier in GPU_TIERS, f"Choose GPU tier from {', '.join(GPU_TIERS)}.")
        require(device in CYCLES_DEVICES, "Choose OPTIX or CUDA for cloud GPU rendering.")
        resolved_size = list(station.SIZE) if size is None else parse_size(size)
        resolved_samples = station.SAMPLES if samples is None else validate_samples(samples)
        _rec, _spec, scene, expected = prepare_scene(folder, assembly, framing)
        bundle_bytes, live_sha = _build_studio_bundle(
            scene,
            expected,
            device=device,
            size=resolved_size,
            samples=resolved_samples,
        )
        bundle_name = "job_bundle.zip"
        result_name = "cad_result.zip"
        gcs_input_uri = f"gs://{clean_bucket}/cad-workshop/{batch_job_id}/{bundle_name}"
        gcs_output_uri = f"gs://{clean_bucket}/cad-workshop/{batch_job_id}/{result_name}"
        batch_spec = _studio_batch_spec(gpu_tier, spot=spot)
        batch_spec["taskGroups"][0]["taskSpec"]["environment"]["variables"] = {
            "GCS_INPUT_URI": gcs_input_uri,
            "GCS_OUTPUT_URI": gcs_output_uri,
        }
        batch_spec["allocationPolicy"]["serviceAccount"]["email"] = clean_sa
        extra = {
            "gpu_tier": gpu_tier,
            "device": device,
            "size": resolved_size,
            "samples": resolved_samples,
            "spot": bool(spot),
            "live_sha256": live_sha,
            "bundle_sha256": records.sha(bundle_bytes),
        }
        download_cmd = (
            f"gcloud storage cp {gcs_output_uri} ./cad_result.zip && "
            f"./cad jobs cloud-gpu import-studio {project_name} --archive ./cad_result.zip "
            f"--provider gcp-batch --gpu {gpu_tier} --json"
        )
    else:
        require(study in simulation.STUDIES, f"Unknown simulation study: {study}")
        require(
            compute in SIM_COMPUTE_PROFILES,
            f"Choose compute profile from {', '.join(SIM_COMPUTE_PROFILES)}.",
        )
        bundle_bytes, _meta = _build_sim_bundle(folder, study=study, native=native)
        bundle_name = "sim_bundle.zip"
        result_name = "cad_sim_result.zip"
        gcs_input_uri = f"gs://{clean_bucket}/cad-workshop/{batch_job_id}/{bundle_name}"
        gcs_output_uri = f"gs://{clean_bucket}/cad-workshop/{batch_job_id}/{result_name}"
        batch_spec = _sim_batch_spec(
            compute,
            spot=spot,
            gcs_input_uri=gcs_input_uri,
            gcs_output_uri=gcs_output_uri,
            service_account=clean_sa,
        )
        native_flag = " --native" if native else ""
        extra = {
            "study": study,
            "compute": compute,
            "native": bool(native),
            "spot": bool(spot),
            "solver_compute_class": "cpu_primary",
            "bundle_sha256": records.sha(bundle_bytes),
        }
        download_cmd = (
            f"gcloud storage cp {gcs_output_uri} ./cad_sim_result.zip && "
            f"./cad jobs cloud-gpu import-sim {project_name} --study {study}{native_flag} "
            f"--archive ./cad_sim_result.zip --provider gcp-batch --compute {compute} --json"
        )

    with TemporaryDirectory(prefix="cad-gcp-batch-") as tmp:
        root = Path(tmp)
        local_bundle = root / bundle_name
        batch_file = root / "batch.json"
        local_bundle.write_bytes(bundle_bytes)
        batch_file.write_text(json.dumps(batch_spec, indent=2) + "\n", encoding="utf8")

        _run_gcloud(gcloud_exe, ["storage", "cp", str(local_bundle), gcs_input_uri])
        _run_gcloud(
            gcloud_exe,
            [
                "batch",
                "jobs",
                "submit",
                batch_job_id,
                f"--project={clean_project}",
                f"--location={clean_region}",
                f"--config={batch_file}",
            ],
        )

    status_cmd = (
        f"gcloud batch jobs describe {batch_job_id} "
        f"--project={clean_project} --location={clean_region}"
    )
    return {
        "submitted": True,
        "provider": "gcp-batch",
        "task": task,
        "batch_job_id": batch_job_id,
        "gcs_input_uri": gcs_input_uri,
        "gcs_output_uri": gcs_output_uri,
        "status_cmd": status_cmd,
        "download_cmd": download_cmd,
        **extra,
    }


def register(actions):
    """Register `cad jobs cloud-gpu` subcommands."""
    parser = actions.add_parser(
        "cloud-gpu",
        help="run or stage Google AI Ultra cloud GPU/compute workflows",
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="cloud_action", required=True)

    st = sub.add_parser("status", help="inspect local cloud GPU CLI readiness")
    st.add_argument("--json", action="store_true")

    usg = sub.add_parser("usage", help="query Google Colab compute unit balance on demand")
    usg.add_argument("--auth", choices=AUTH_MODES, default="oauth2")
    usg.add_argument("--json", action="store_true")

    stu = sub.add_parser("studio", help="render or stage a studio GPU job")
    stu.add_argument("name")
    stu.add_argument("--provider", choices=PROVIDERS, required=True)
    stu.add_argument("--gpu", choices=tuple(GPU_TIERS), default="L4")
    stu.add_argument("--device", choices=CYCLES_DEVICES, default="OPTIX")
    stu.add_argument("--size")
    stu.add_argument("--samples", type=int)
    stu.add_argument("--high-mem", action="store_true")
    stu.add_argument("--auth", choices=AUTH_MODES, default="oauth2")
    stu.add_argument("--spot", action="store_true")
    stu.add_argument("--stage-only", action="store_true")
    grp = stu.add_mutually_exclusive_group()
    grp.add_argument("--framing", action="store_true")
    grp.add_argument("--assembly", action="store_true")
    stu.add_argument("--output", type=Path)
    stu.add_argument("--json", action="store_true")

    imp = sub.add_parser(
        "import-studio", help="verify and publish a downloaded cloud result ZIP"
    )
    imp.add_argument("name")
    imp.add_argument("--archive", type=Path, required=True)
    imp.add_argument("--provider", choices=PROVIDERS)
    imp.add_argument("--gpu", choices=tuple(GPU_TIERS))
    grp2 = imp.add_mutually_exclusive_group()
    grp2.add_argument("--framing", action="store_true")
    grp2.add_argument("--assembly", action="store_true")
    imp.add_argument("--output", type=Path)
    imp.add_argument("--json", action="store_true")

    sim = sub.add_parser("sim", help="stage an engineering simulation cloud bundle")
    sim.add_argument("name")
    sim.add_argument("--study", choices=tuple(simulation.STUDIES), required=True)
    sim.add_argument("--provider", choices=PROVIDERS, required=True)
    sim.add_argument("--compute", choices=("CPU", *GPU_TIERS), default="CPU")
    sim.add_argument("--native", action="store_true")
    sim.add_argument("--spot", action="store_true")
    sim.add_argument("--output", type=Path, required=True)
    sim.add_argument("--json", action="store_true")

    imp_sim = sub.add_parser(
        "import-sim", help="verify and publish a downloaded cloud simulation ZIP"
    )
    imp_sim.add_argument("name")
    imp_sim.add_argument("--study", choices=tuple(simulation.STUDIES), required=True)
    imp_sim.add_argument("--archive", type=Path, required=True)
    imp_sim.add_argument("--native", action="store_true")
    imp_sim.add_argument("--provider", choices=PROVIDERS)
    imp_sim.add_argument("--compute", choices=("CPU", *GPU_TIERS))
    imp_sim.add_argument("--output", type=Path)
    imp_sim.add_argument("--json", action="store_true")

    prop = sub.add_parser(
        "propose", help="propose a pending_approval cloud GPU job with watchdog thresholds"
    )
    prop.add_argument("name")
    prop.add_argument(
        "--task", choices=("studio_render", "simulation"), default="studio_render"
    )
    prop.add_argument("--provider", choices=PROVIDERS, default="colab")
    prop.add_argument("--gpu", choices=tuple(GPU_TIERS), default="L4")
    prop.add_argument("--device", choices=CYCLES_DEVICES, default="OPTIX")
    prop.add_argument("--size")
    prop.add_argument("--samples", type=int)
    prop.add_argument("--high-mem", action="store_true")
    prop.add_argument("--auth", choices=AUTH_MODES, default="oauth2")
    prop.add_argument("--spot", action="store_true")
    grp3 = prop.add_mutually_exclusive_group()
    grp3.add_argument("--framing", action="store_true")
    grp3.add_argument("--assembly", action="store_true")
    prop.add_argument("--study", choices=tuple(simulation.STUDIES))
    prop.add_argument("--compute", choices=("CPU", *GPU_TIERS), default="CPU")
    prop.add_argument("--native", action="store_true")
    prop.add_argument("--expected-s", type=int)
    prop.add_argument("--hard-timeout-s", type=int)
    prop.add_argument("--heartbeat-timeout-s", type=int)
    prop.add_argument("--requested-by", choices=("human", "ai"), default="human")
    prop.add_argument("--json", action="store_true")

    ls = sub.add_parser("list", help="list cloud GPU jobs in this workspace")
    ls.add_argument("--project")
    ls.add_argument("--include-alerts", action="store_true")
    ls.add_argument("--json", action="store_true")

    sh = sub.add_parser("show", help="inspect a cloud GPU job and its alerts")
    sh.add_argument("job_id")
    sh.add_argument("--json", action="store_true")

    ap = sub.add_parser("approve", help="approve a pending cloud GPU job")
    ap.add_argument("job_id")
    ap.add_argument("--code", required=True)
    ap.add_argument("--by", default="human-cli")
    ap.add_argument("--json", action="store_true")

    rj = sub.add_parser("reject", help="reject a pending or unstarted cloud GPU job")
    rj.add_argument("job_id")
    rj.add_argument("--reason", default="")
    rj.add_argument("--json", action="store_true")

    rn = sub.add_parser("run", help="run an approved cloud GPU job")
    rn.add_argument("job_id")
    rn.add_argument("--stage-only", action="store_true")
    rn.add_argument("--output", type=Path)
    rn.add_argument("--gcp-project")
    rn.add_argument("--gcp-region")
    rn.add_argument("--gcp-bucket")
    rn.add_argument("--gcp-service-account")
    rn.add_argument("--json", action="store_true")

    kl = sub.add_parser("kill", help="cancel a cloud GPU job and stop its runtime")
    kl.add_argument("job_id")
    kl.add_argument("--reason", default="Cancelled by operator")
    kl.add_argument("--json", action="store_true")

    al = sub.add_parser("alerts", help="list or acknowledge cloud GPU watchdog alerts")
    al.add_argument("--unacked", action="store_true")
    al.add_argument("--job")
    al_grp = al.add_mutually_exclusive_group()
    al_grp.add_argument("--ack", type=int)
    al_grp.add_argument("--ack-all", action="store_true")
    al.add_argument("--json", action="store_true")

    sw = sub.add_parser(
        "sweep", help="sweep stale running jobs and stop lingering Colab runtimes"
    )
    sw.add_argument("--json", action="store_true")


def run(args):
    """Dispatch `cad jobs cloud-gpu` actions."""
    action = args.cloud_action
    if action == "status":
        data = status()
    elif action == "usage":
        data = colab_usage(auth=args.auth)
    elif action == "studio":
        if args.stage_only or args.provider == "gcp-batch":
            data = stage_studio(
                args.name,
                provider=args.provider,
                gpu_tier=args.gpu,
                device=args.device,
                size=args.size,
                samples=args.samples,
                assembly=args.assembly,
                framing=args.framing,
                high_mem=args.high_mem,
                spot=args.spot,
                output=args.output,
            )
        else:
            data = execute_colab_studio(
                args.name,
                gpu_tier=args.gpu,
                device=args.device,
                size=args.size,
                samples=args.samples,
                assembly=args.assembly,
                framing=args.framing,
                high_mem=args.high_mem,
                auth=args.auth,
                output=args.output,
            )
    elif action == "import-studio":
        data = verify_and_publish_studio(
            args.name,
            args.archive,
            assembly=args.assembly,
            framing=args.framing,
            output=args.output,
            provider=args.provider,
            gpu_tier=args.gpu,
        )
    elif action == "sim":
        data = stage_simulation(
            args.name,
            study=args.study,
            provider=args.provider,
            compute=args.compute,
            native=args.native,
            spot=args.spot,
            output=args.output,
        )
    elif action == "import-sim":
        data = verify_and_publish_simulation(
            args.name,
            args.archive,
            study=args.study,
            native=args.native,
            output=args.output,
            provider=args.provider,
            compute=args.compute,
        )
    elif action in (
        "propose",
        "list",
        "show",
        "approve",
        "reject",
        "run",
        "kill",
        "alerts",
        "sweep",
    ):
        from . import cloud_jobs

        if action == "propose":
            data = cloud_jobs.propose(
                args.name,
                task=args.task,
                provider=args.provider,
                gpu_tier=args.gpu,
                device=args.device,
                size=args.size,
                samples=args.samples,
                assembly=args.assembly,
                framing=args.framing,
                high_mem=args.high_mem,
                spot=args.spot,
                auth=args.auth,
                study=args.study,
                native=args.native,
                compute=args.compute,
                expected_s=args.expected_s,
                hard_timeout_s=args.hard_timeout_s,
                heartbeat_timeout_s=args.heartbeat_timeout_s,
                requested_by=args.requested_by,
            )
        elif action == "list":
            data = cloud_jobs.listing(
                args.project, include_alerts=args.include_alerts
            )
        elif action == "show":
            data = cloud_jobs.show(args.job_id)
        elif action == "approve":
            data = cloud_jobs.approve(
                args.job_id, approval_code=args.code, approved_by=args.by
            )
        elif action == "reject":
            data = cloud_jobs.reject(args.job_id, reason=args.reason)
        elif action == "run":
            data = cloud_jobs.run_approved(
                args.job_id,
                output=args.output,
                force_stage_only=args.stage_only,
                gcp_project=args.gcp_project,
                gcp_region=args.gcp_region,
                gcp_bucket=args.gcp_bucket,
                gcp_service_account=args.gcp_service_account,
            )
        elif action == "kill":
            data = cloud_jobs.kill_job(args.job_id, reason=args.reason)
        elif action == "alerts":
            if args.ack is not None or args.ack_all:
                data = cloud_jobs.ack_alert(args.ack, ack_all=args.ack_all)
            else:
                data = cloud_jobs.alerts(
                    unacknowledged_only=args.unacked, job_id=args.job
                )
        else:
            data = cloud_jobs.sweep_lingering()
    else:
        raise ValueError(f"Unknown cloud-gpu action: {action}")
    print(json.dumps(data, indent=2, allow_nan=False))
    return 0
