"""Read-only workstation features and short, system-wide availability samples."""

import ctypes as ct
import math
import os
import platform
import plistlib
import shutil
import subprocess
import time
from pathlib import Path
from xml.parsers.expat import ExpatError

import psutil

from .lab import telemetry

ROOT = Path(__file__).resolve().parents[1]
MIB = 2**20
INSTRUCTIONS = (
    "SSE2",
    "SSE3",
    "SSSE3",
    "SSE41",
    "SSE42",
    "AVX",
    "AVX2",
    "FMA3",
    "AVX512F",
    "AVX512BW",
    "AVX512VL",
    "NEON",
    "ASIMD",
    "SVE",
    "VSX",
    "RVV",
)


def _optional(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (
        OSError,
        psutil.Error,
        AttributeError,
        ValueError,
        OverflowError,
        subprocess.SubprocessError,
        ImportError,
        NotImplementedError,
        ExpatError,
    ):
        return None


def _instructions():
    # Pinned NumPy reports instructions usable by this Python runtime, including
    # OS support for the necessary register state. Keep its private API optional.
    from numpy._core._multiarray_umath import __cpu_features__

    return [name for name in INSTRUCTIONS if __cpu_features__.get(name)]


def _windows_drive():
    kernel = ct.WinDLL("kernel32")
    if kernel.GetDriveTypeW(ROOT.anchor) != 3:  # DRIVE_FIXED
        return None
    kernel.CreateFileW.restype = ct.c_void_p
    # Open the checkout volume for metadata only, sharing read and write access.
    raw = kernel.CreateFileW("\\\\.\\" + ROOT.drive, 0, 3, None, 3, 0, None)
    handle = ct.c_void_p(raw)
    if handle.value == ct.c_void_p(-1).value:
        return None
    try:
        # IOCTL_STORAGE_QUERY_PROPERTY, StorageDeviceSeekPenaltyProperty.
        query = (ct.c_uint32 * 3)(7, 0, 0)
        reply = ct.create_string_buffer(12)
        count = ct.c_uint32()
        ok = kernel.DeviceIoControl(
            handle,
            0x2D1400,
            query,
            ct.sizeof(query),
            reply,
            ct.sizeof(reply),
            ct.byref(count),
            None,
        )
        if ok and count.value >= 9:
            return {0: "SSD", 1: "HDD"}.get(reply.raw[8])
    finally:
        kernel.CloseHandle(handle)


def _drive_type():
    if platform.system() == "Windows":
        return _windows_drive()
    if platform.system() == "Linux":
        dev = ROOT.stat().st_dev
        block = Path(f"/sys/dev/block/{os.major(dev)}:{os.minor(dev)}").resolve()
        if (block / "partition").exists():
            block = block.parent
        flag = (block / "queue/rotational").read_text().strip()
        return {"0": "SSD", "1": "HDD"}.get(flag)
    if platform.system() == "Darwin":
        # Ask about a device, never pass the checkout path to a command.
        volume = max(
            (p for p in psutil.disk_partitions() if ROOT.is_relative_to(p.mountpoint)),
            key=lambda p: len(p.mountpoint),
            default=None,
        )
        if volume and volume.device.startswith("/dev/disk"):
            data = subprocess.check_output(
                ["/usr/sbin/diskutil", "info", "-plist", volume.device],
                timeout=2,
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            solid = plistlib.loads(data).get("SolidState")
            return {True: "SSD", False: "HDD"}.get(solid)


def features():
    """Stable capabilities only. Drive class is inferred from rotation/seek data."""
    arch = platform.machine().lower()
    aliases = {"amd64": "x86_64", "aarch64": "arm64"}
    return {
        "architecture": aliases.get(arch, arch) or None,
        "instructions": _optional(_instructions),
        "drive_type": _optional(_drive_type),
    }


def _temp():
    # tempfile.gettempdir() probes writability by creating files on first use.
    for name in ("TMPDIR", "TEMP", "TMP"):
        if value := os.environ.get(name):
            return Path(value)
    if os.name != "nt":
        return Path("/tmp")


def _free(path):
    if path is None or not path.is_absolute():
        return None
    if os.name == "nt" and (
        path.drive.startswith("\\\\")
        or ct.windll.kernel32.GetDriveTypeW(path.anchor) == 4
    ):
        return None
    return psutil.disk_usage(str(path)).free // MIB


def _counters(pdh, counter, *, require_all=False):
    if not counter:
        return []
    read = pdh.PdhGetFormattedCounterArrayW
    size, n = ct.c_uint32(), ct.c_uint32()
    flags = 0x200 | 0x1000 | 0x8000  # DOUBLE, NOSCALE, NOCAP100
    if read(counter, flags, size, n, None) != 0x800007D2:  # PDH_MORE_DATA
        return []
    buffer = ct.create_string_buffer(size.value)
    if read(counter, flags, size, n, buffer):
        return []
    rows = [
        (item.name or "", item.value)
        for item in (telemetry._Item * n.value).from_buffer(buffer)
        if item.status in (0, 1) and math.isfinite(item.value) and item.value >= 0
    ]
    return [] if require_all and len(rows) != n.value else rows


def _windows_usage(inventory, memory, engines):
    # Sum per-process utilization of the same physical engine, then take the
    # busiest engine. Never add together parallel graphics/video/copy engines.
    busy = {}
    for name, value in engines:
        key = name.partition("_luid_")[2]
        if key:
            busy[key] = busy.get(key, 0) + value
    peak = min(100.0, max(busy.values())) if busy else None

    # Counters lack a model name. Never mix VRAM totals across adapters. A
    # virtual display can report a second zero-byte counter without any VRAM.
    cards = (inventory or {}).get("gpus", [])
    capacities = [
        g.get("vram_mib")
        for g in cards
        if "virtual display" not in (g.get("model") or "").lower()
    ]
    used = [value for _, value in memory]
    free = None
    if (
        len(capacities) == 1
        and type(capacities[0]) is int
        and capacities[0] > 0
        and len(used) == len(cards)
        and sum(value > 0 for value in used) <= 1
    ):
        remaining = capacities[0] - math.ceil(max(used) / MIB)
        if remaining >= 0:
            free = remaining
    return free, peak


def _windows_gpu(inventory):
    pdh = telemetry._pdh()
    query = ct.c_void_p()
    if pdh.PdhOpenQueryW(None, 0, ct.byref(query)):
        return None

    def add(path):
        counter = ct.c_void_p()
        if not pdh.PdhAddEnglishCounterW(query, path, 0, ct.byref(counter)):
            return counter

    try:
        memory = add(r"\GPU Adapter Memory(*)\Dedicated Usage")
        engines = add(r"\GPU Engine(*)\Utilization Percentage")
        if pdh.PdhCollectQueryData(query):
            return None
        time.sleep(0.1)  # PDH utilization is a rate, requiring two observations.
        if not pdh.PdhCollectQueryData(query):
            return _windows_usage(
                inventory,
                _counters(pdh, memory, require_all=True),
                _counters(pdh, engines),
            )
    finally:
        pdh.PdhCloseQuery(query)


def _integer(text):
    return int(text) if text.isdecimal() and len(text) < 20 else None


def _nvidia():
    executable = shutil.which("nvidia-smi")
    if executable and Path(executable).is_absolute():
        return subprocess.check_output(
            [
                executable,
                "--query-gpu=memory.free,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            timeout=2,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )


def _linux_gpu():
    free, busy = [], []
    for card in Path("/sys/class/drm").glob("card[0-9]*"):
        if not card.name[4:].isdecimal():
            continue

        def stat(name):
            read = (card / "device" / name).read_text
            return _integer((_optional(read) or "").strip())

        load = stat("gpu_busy_percent")
        if load is not None and load <= 100:
            busy.append(load)
        total, used = stat("mem_info_vram_total"), stat("mem_info_vram_used")
        if total and used is not None and used <= total:
            free.append((total - used) // MIB)
    nvidia = _optional(_nvidia)
    for line in (nvidia or "").splitlines():
        amount, sep, percent = line.partition(",")
        if sep:
            value, load = _integer(amount.strip()), _integer(percent.strip())
            if value is not None:
                free.append(value)
            if load is not None and load <= 100:
                busy.append(load)
    return free[0] if len(free) == 1 else None, max(busy, default=None)


def _percent(value):
    return round(value, 2) if value is not None and 0 <= value <= 100 else None


def sample(inventory=None):
    """Current usage only. Windows VRAM requires a fresh hardware inventory."""
    memory = _optional(psutil.virtual_memory)
    cpu = _optional(psutil.cpu_percent, 0.1)
    gpu = None
    if platform.system() == "Windows":
        gpu = _optional(_windows_gpu, inventory)
    elif platform.system() == "Linux":
        gpu = _optional(_linux_gpu)
    free, busy = gpu or (None, None)
    if platform.system() == "Linux" and len((inventory or {}).get("gpus", [])) > 1:
        # One readable counter on a hybrid system may belong to the wrong card.
        free = None
    return {
        "cpu_percent": _percent(cpu),
        "ram_total_mib": memory.total // MIB if memory else None,
        "ram_available_mib": memory.available // MIB if memory else None,
        "ram_used_percent": _percent(memory.percent) if memory else None,
        "disk_free_mib": _optional(_free, ROOT),
        "temp_free_mib": _optional(_free, _temp()),
        "gpu_free_mib": free,
        "gpu_used_percent": _percent(busy),
    }
