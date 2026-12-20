"""GPU tier tables, remote runner scripts, notebook and Batch templates for cloud GPU."""

import json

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

