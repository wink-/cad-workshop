"""Sample GPU activity belonging to a single renderer process.

These counters complement render receipts. They cannot identify a Cycles backend.
"""

import ctypes as ct
import math
import sys
import threading
import time
from functools import cache
from pathlib import Path


class _Item(ct.Structure):
    # PDH_FMT_COUNTERVALUE_ITEM_W with the PDH_FMT_DOUBLE union member.
    _fields_ = [
        ("name", ct.c_wchar_p),
        ("status", ct.c_uint32),
        ("value", ct.c_double),
    ]


def _peak(items, pid, engine):
    prefix = f"pid_{pid}_"
    peak = None
    for item in items:
        if item.status not in (0, 1):  # VALID_DATA, NEW_DATA
            continue
        name = item.name or ""
        if not name.startswith(prefix):
            continue
        if engine:
            queue = name.partition("_engtype_")[2].lower()
            if "3d" not in queue and "compute" not in queue:
                continue
        value = item.value
        if math.isfinite(value) and value >= 0:
            peak = max(peak or 0.0, value)
    if peak is None:
        return None
    return min(100.0, peak) if engine else peak / 2**20


@cache
def _pdh():
    pdh = ct.WinDLL("pdh.dll")
    handle, word, string = ct.c_void_p, ct.c_uint32, ct.c_wchar_p
    out = ct.POINTER(handle)
    count = ct.POINTER(word)
    pdh.PdhOpenQueryW.argtypes = [string, ct.c_size_t, out]
    pdh.PdhAddEnglishCounterW.argtypes = [handle, string, ct.c_size_t, out]
    pdh.PdhCollectQueryData.argtypes = pdh.PdhCloseQuery.argtypes = [handle]
    read = pdh.PdhGetFormattedCounterArrayW
    read.argtypes = [handle, word, count, count, ct.c_void_p]
    read.restype = word
    return pdh


def _windows(pid, poll):
    pdh = _pdh()
    read = pdh.PdhGetFormattedCounterArrayW
    query = ct.c_void_p()
    if pdh.PdhOpenQueryW(None, 0, ct.byref(query)):
        return

    def add(path):
        counter = ct.c_void_p()
        if not pdh.PdhAddEnglishCounterW(query, path, 0, ct.byref(counter)):
            return counter

    def peak(counter, engine):
        if not counter:
            return None
        # Size first, then read. If instances change in between, skip the sample.
        size, n = ct.c_uint32(), ct.c_uint32()
        flags = 0x200 | 0x1000 | 0x8000  # DOUBLE, NOSCALE, NOCAP100
        if read(counter, flags, size, n, None) != 0x800007D2:  # PDH_MORE_DATA
            return None
        buffer = ct.create_string_buffer(size.value)
        if read(counter, flags, size, n, buffer):
            return None
        return _peak((_Item * n.value).from_buffer(buffer), pid, engine)

    try:
        engine = add(r"\GPU Engine(*)\Utilization Percentage")
        memory = add(r"\GPU Process Memory(*)\Dedicated Usage")

        def sample():
            if pdh.PdhCollectQueryData(query):
                return None
            return peak(engine, True), peak(memory, False)

        if engine or memory:
            poll(sample)
    finally:
        pdh.PdhCloseQuery(query)


def _clients(proc):
    # Linux DRM fdinfo. The same client may have multiple open descriptors.
    clients = {}
    for fd in (proc / "fd").iterdir():
        try:
            if not fd.readlink().is_relative_to("/dev/dri"):
                continue
            text = (proc / "fdinfo" / fd.name).read_text(errors="replace")
        except OSError:
            continue
        data = {}
        for line in text.splitlines():
            key, _, value = line.partition(":")
            if key.startswith("drm-"):
                data[key[4:]] = value.strip()
        if "client-id" in data:
            clients[data.get("pdev"), data["client-id"]] = data
    return clients


def _linux(pid, poll):
    proc = Path("/proc") / str(pid)
    units = {"": 2**20, "KiB": 1024, "MiB": 1}
    previous = {}
    last = time.perf_counter_ns()

    def sample():
        nonlocal previous, last
        clients = _clients(proc)
        now = time.perf_counter_ns()
        elapsed = max(1, now - last)
        current, loads, memory = {}, [], []
        for client, data in clients.items():
            # AMD's older memory-vram is an alias for resident-vram.
            value = data.get("resident-vram", data.get("memory-vram", ""))
            amount, _, unit = value.partition(" ")
            if amount.isdigit() and unit in units:
                memory.append(int(amount) / units[unit])
            for key, value in data.items():
                if not key.startswith(
                    ("engine-gfx", "engine-compute", "engine-render")
                ):
                    continue
                capacity = data.get("engine-capacity-" + key[7:], "1")
                if (
                    not value.endswith(" ns")
                    or not capacity.isdigit()
                    or int(capacity) <= 0
                ):
                    continue
                ns = int(value[:-3])
                old = previous.get((client, key))
                # Drivers may temporarily return a decreasing busy-time counter.
                current[client, key] = max(old or 0, ns)
                if old is not None and ns >= old:
                    busy = (ns - old) * 100 / elapsed / int(capacity)
                    loads.append(min(100.0, busy))
        previous, last = current, now
        return max(loads, default=None), sum(memory) if memory else None

    poll(sample)


class Monitor:
    """A worker per process. Query peaks by perf_counter_ns after context exit."""

    def __init__(self, pid):
        self.pid = pid
        self.source = "unavailable"
        self._rows = []
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._watch, daemon=True)

    def __enter__(self):
        self._worker.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._worker.join(timeout=1)

    def _watch(self):
        try:
            if sys.platform == "win32":
                self.source = "windows-pdh-pid"
                _windows(self.pid, self._poll)
            elif sys.platform == "linux":
                self.source = "linux-drm-pid"
                _linux(self.pid, self._poll)
        except (OSError, AttributeError, ValueError, OverflowError):
            # A missing provider must not stop a render or manufacture zeros.
            return

    def _poll(self, sample):
        previous = None
        while not self._stop.is_set():
            start = time.perf_counter_ns()
            values = sample()
            end = time.perf_counter_ns()
            # Rate counters need two samples. Exclude intervals crossing a
            # render boundary so startup, saves and teardown cannot count.
            if previous is not None and values and values != (None, None):
                self._rows.append((previous, end, *values))
            previous = start if values else None
            self._stop.wait(max(0.0, 0.030 - (end - start) / 1e9))

    def summary(self, start_ns, end_ns):
        rows = [row for row in self._rows if start_ns <= row[0] and row[1] <= end_ns]

        def peak(index):
            return max((r[index] for r in rows if r[index] is not None), default=None)

        busy = [r[2] for r in rows if r[2] is not None]
        return {
            "samples": len(rows),
            "busy_samples": len(busy),
            "mean_busy": round(sum(busy) / len(busy), 4) if busy else None,
            "busy_pct": peak(2),
            "used_mib": peak(3),
            "source": self.source,
        }
