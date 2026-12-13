"""Run each renderer in a fresh Linux mount, network, home and PID namespace."""

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core
from ..parts.catalog import require
from ..review.records import regular, sha

ENGINES = ("blender", "baku")
DEVICES = ("CPU", "CUDA", "OPTIX")
SAMPLES = 24
SIZE = [640, 400]


def gpu_info(device):
    if device == "CPU":
        return None
    result = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,driver_version",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        capture_output=True,
        check=True,
        timeout=12,
    )
    rows = result.stdout.strip().splitlines()
    require(len(rows) == 1, "Use a dedicated Orb with exactly one visible NVIDIA GPU.")
    model, vram, driver = rows[0].split(", ")
    return {"gpu": model, "vram_mib": int(vram), "driver": driver}


def box(input_dir, output, device, engine, dist=None, blender=None):
    require(
        (device in DEVICES and engine in (*ENGINES, "prepare"))
        or (engine == "studio" and device in (*DEVICES, "HIP", "ONEAPI")),
        "Unknown station configuration.",
    )
    env = ["bwrap", "--unshare-all", "--new-session", "--die-with-parent", "--clearenv"]
    path = "/usr/bin"

    def bind(src, dest=None, flag="--ro-bind"):
        env.extend([flag, str(src), str(dest or src)])

    bind("/usr")
    for name in ("lib", "lib64", "bin"):
        env.extend(["--symlink", "usr/" + name, name])
    for item in ("/etc/ld.so.cache", "/etc/fonts", "/etc/alternatives"):
        if Path(item).exists():
            bind(item)
    env.extend(
        ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/dev/shm"]
    )
    driver = core.ROOT / "integrations"
    for name in (
        ["live.py", "lab_blender.py"]
        if engine == "prepare"
        else ["lab_worker.py", "lab_blender.py"]
        if engine in ("blender", "studio")
        else ["lab_worker.py"]
    ):
        bind(driver / name, "/driver/" + name)
    if engine == "baku":
        bind(dist, "/baku")
        path = "/baku/bin:" + path
    elif blender:
        # Mount only the designated, self-contained official Blender distribution.
        blender = regular(blender.resolve(), True)
        require(
            (blender / "blender").is_file()
            and (blender / "blender-launcher").exists()
            or (blender / "blender").is_file()
            and any(blender.glob("[4-9].*/scripts")),
            "Use a dedicated Blender distribution directory.",
        )
        bind(blender, "/blender")
        path = "/blender:" + path
    if engine == "studio" and device in ("HIP", "ONEAPI"):
        for dev in Path("/dev/dri").glob("renderD[0-9]*"):
            if dev.is_char_device():
                bind(dev, flag="--dev-bind")
        if device == "HIP" and Path("/dev/kfd").is_char_device():
            bind("/dev/kfd", flag="--dev-bind")
        for folder in (
            "/sys/bus/pci",
            "/sys/devices",
            "/sys/class/drm",
            "/sys/class/kfd",
            "/opt/rocm",
            "/etc/OpenCL/vendors",
        ):
            if Path(folder).is_dir():
                bind(folder)
    elif device != "CPU" and engine != "prepare":
        for dev in Path("/dev").glob("nvidia*"):
            if dev.is_char_device() and re.fullmatch(
                "nvidia([0-9]+|ctl|-uvm|-uvm-tools|-modeset)", dev.name
            ):
                bind(dev, flag="--dev-bind")
        for folder in (
            "/proc/driver/nvidia",
            "/sys/bus/pci",
            "/sys/devices",
            "/sys/module/nvidia",
        ):
            if Path(folder).is_dir():
                bind(folder)
    for k, v in {
        "HOME": "/tmp",
        "LANG": "C.UTF-8",
        "BAKU_RUNTIME_DIR": "/tmp/ba",
        "PATH": path,
    }.items():
        env.extend(["--setenv", k, v])
    bind(input_dir, "/input")
    bind(output, "/work", "--bind")
    env.extend(["--chdir", "/work"])
    if engine == "studio":
        from . import stock

        return env + stock.command("blender", "trial", sandbox=True)
    if engine == "prepare":
        return env + [
            "blender",
            "-b",
            "-t",
            "4",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            "/driver/lab_blender.py",
            "--",
            "prepare",
        ]
    return env + ["/usr/bin/python3", "-I", "/driver/lab_worker.py", engine]


def execute(args, timeout):
    begin = time.monotonic()
    try:
        run = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            check=False,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"exit": 124, "error": "Isolated worker timed out."}
    result = {"exit": run.returncode, "wall_s": round(time.monotonic() - begin, 3)}
    if run.returncode:
        result["error"] = run.stdout.decode("utf8", "replace")[-800:]
    return result


def prepare(folder, expected, device, blender):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = root / "in"
        src.mkdir()
        out = root / "out"
        out.mkdir()
        shutil.copyfile(folder / "live.json", src / "live.json")
        job = {
            "size": SIZE,
            "samples": SAMPLES,
            "device": device,
            "materials": {k: v["material"] for k, v in expected.items()},
        }
        (src / "job.json").write_text(json.dumps(job))
        result = execute(box(src, out, device, "prepare", blender=blender), 180)
        require(
            result["exit"] == 0,
            "Isolated Blender preparation failed. " + result.get("error", ""),
        )
        shutil.copyfile(regular(out / "source.blend"), folder / "source.blend")
        return result


def trial(folder, dest, engine, device, dist, blender):
    dest.mkdir()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = root / "in"
        src.mkdir()
        out = root / "out"
        out.mkdir()
        (src / "job.json").write_text(
            json.dumps({"device": device, "size": SIZE, "samples": SAMPLES})
        )
        shutil.copyfile(folder / "source.blend", src / "source.blend")
        result = execute(box(src, out, device, engine, dist, blender), 240)
        result["source_sha256"] = sha((src / "source.blend").read_bytes())
        for name in ("receipt.json", "first.png", "warm.png"):
            path = out / name
            if path.exists() and regular(path).stat().st_size <= 2_000_000:
                shutil.copyfile(path, dest / name)
        (dest / "process.json").write_text(json.dumps(result, indent=2))
        return result
