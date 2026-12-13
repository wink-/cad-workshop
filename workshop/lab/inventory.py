"""Local hardware facts. Enumeration alone never qualifies a render device."""

import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

MIB = 1024**2
PCI_ADDRESS = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]", re.I)


def _run(*args):
    """Optional diagnostics can be absent, slow or unsupported on this host."""
    try:
        # MCP clients can start in arbitrary directories. Never search that
        # directory implicitly when resolving a native diagnostic.
        exe = shutil.which(args[0])
        if not exe or not Path(exe).is_absolute():
            return ""
        return subprocess.run(
            [exe, *args[1:]],
            check=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=12,
            env={**os.environ, "LC_ALL": "C"},
        ).stdout.decode("utf8", "replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def _read(path):
    try:
        return Path(path).read_text(encoding="utf8", errors="replace").strip()
    except OSError:
        return ""


def _fields(text, delimiter=":"):
    fields = {}
    for line in text.splitlines():
        key, sep, value = line.partition(delimiter)
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def _number(value, divisor=1):
    try:
        count = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return count // divisor if count >= 0 else None


def _json(text):
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def _rows(data, key):
    rows = data.get(key)
    if isinstance(rows, list):
        yield from (row for row in rows if isinstance(row, dict))


def _gpu(model, vram, driver):
    return {"model": model, "vram_mib": vram, "driver": driver}


# Win32_VideoController.AdapterRAM is a DWORD and can silently truncate VRAM.
# Match the active adapter to its own 64-bit registry value via Plug and Play.
_WINDOWS = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$cpus = @(Get-CimInstance Win32_Processor)
$system = Get-CimInstance Win32_OperatingSystem
$cards = @(foreach ($card in Get-CimInstance Win32_VideoController) {
    $enum = "HKLM:\SYSTEM\CurrentControlSet\Enum\" + $card.PNPDeviceID
    $driver = (Get-ItemProperty -LiteralPath $enum -ErrorAction SilentlyContinue).Driver
    $bytes = $null
    if ($driver) {
        $key = "HKLM:\SYSTEM\CurrentControlSet\Control\Class\" + $driver
        $bytes = (Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue).'HardwareInformation.qwMemorySize'
    }
    @{model=$card.Name; driver=$card.DriverVersion; bytes=$bytes}
})
@{
    model=($cpus.Name | Select-Object -Unique) -join ', '
    cores=($cpus | Measure-Object NumberOfCores -Sum).Sum
    logical=($cpus | Measure-Object NumberOfLogicalProcessors -Sum).Sum
    total=$system.TotalVisibleMemorySize
    available=$system.FreePhysicalMemory
    gpus=$cards
} | ConvertTo-Json -Depth 4 -Compress
"""


def _windows(cpu, ram):
    ps = Path(os.environ.get("SystemRoot", "C:/Windows"))
    ps = ps / "System32/WindowsPowerShell/v1.0/powershell.exe"
    raw = _json(_run(str(ps), "-NoProfile", "-NonInteractive", "-Command", _WINDOWS))
    model = raw.get("model")
    model = model.strip() if isinstance(model, str) else None
    cpu.update(
        model=model or None,
        physical_cores=_number(raw.get("cores")) or None,
        logical_cores=_number(raw.get("logical")) or cpu["logical_cores"],
    )
    ram.update(
        total_mib=_number(raw.get("total"), 1024),
        available_mib=_number(raw.get("available"), 1024),
    )
    return [
        _gpu(card["model"], _number(card.get("bytes"), MIB), card.get("driver"))
        for card in _rows(raw, "gpus")
        if card.get("model")
    ]


def _linux(cpu, ram):
    chips = [_fields(record) for record in _read("/proc/cpuinfo").split("\n\n")]
    cores = {
        (chip.get("physical id"), chip["core id"])
        for chip in chips
        if "core id" in chip
    }
    cpu.update(
        model=chips[0].get("model name") or chips[-1].get("Hardware"),
        physical_cores=len(cores) or None,
    )
    memory = _fields(_read("/proc/meminfo"))
    for key, name in (("MemTotal", "total_mib"), ("MemAvailable", "available_mib")):
        ram[name] = _number(memory.get(key, "").removesuffix("kB"), 1024)

    cards = {}
    for block in _run("lspci", "-D", "-vmm", "-k").split("\n\n"):
        info = _fields(block)
        slot = info.get("Slot", "").lower()
        if not PCI_ADDRESS.fullmatch(slot):
            continue
        if not info.get("Class", "").startswith(("VGA", "3D", "Display")):
            continue
        module = info.get("Driver", "")
        version = ""
        if re.fullmatch(r"\w+", module):
            version = _read(f"/sys/module/{module}/version")
        vram = _read(f"/sys/bus/pci/devices/{slot}/mem_info_vram_total")
        driver = f"{module} {version}".strip() or None
        cards[slot] = _gpu(info.get("Device"), _number(vram, MIB), driver)
    # Match on PCI address internally so two identical GPUs remain distinct.
    for line in _run(
        "nvidia-smi",
        "--query-gpu=pci.bus_id,name,memory.total,driver_version",
        "--format=csv,noheader,nounits",
    ).splitlines():
        fields = [item.strip() for item in line.split(",")]
        if len(fields) == 4 and PCI_ADDRESS.fullmatch(fields[0][-12:]):
            bus, name, vram, driver = fields
            cards[bus[-12:].lower()] = _gpu(name, _number(vram), driver)
    return list(cards.values())


def _mac(cpu, ram):
    info = _fields(
        _run("sysctl", "machdep.cpu.brand_string", "hw.physicalcpu", "hw.memsize")
    )
    cpu.update(
        model=info.get("machdep.cpu.brand_string"),
        physical_cores=_number(info.get("hw.physicalcpu")),
    )
    ram["total_mib"] = _number(info.get("hw.memsize"), MIB)
    stats = _run("vm_stat")
    pages = _fields(stats)
    page = re.search(r"page size of (\d+) bytes", stats)
    # Approximate reclaimable memory. Keep unified memory separate from VRAM.
    free = _number(pages.get("Pages free", "").strip("."))
    inactive = _number(pages.get("Pages inactive", "").strip("."))
    if page and free is not None and inactive is not None:
        ram["available_mib"] = (free + inactive) * int(page[1]) // MIB
        ram["available_estimate"] = True

    raw = _json(_run("system_profiler", "SPDisplaysDataType", "-json"))
    cards = []
    for item in _rows(raw, "SPDisplaysDataType"):
        size = re.fullmatch(
            r"(\d{1,6})\s*(MB|GB)", str(item.get("spdisplays_vram", ""))
        )
        vram = int(size[1]) * (1024 if size[2] == "GB" else 1) if size else None
        name = item.get("sppci_model") or item.get("_name")
        cards.append(_gpu(name, vram, item.get("spdisplays_driverversion")))
    return cards


def _vulkan():
    summary = _run("vulkaninfo", "--summary")
    version = re.search(r"Vulkan Instance Version:\s*([\d.]+)", summary)
    devices = []
    for block in re.split(r"(?m)^\s*GPU\d+:", summary)[1:]:
        fields = _fields(block, "=")
        if fields.get("deviceName"):
            devices.append(
                {
                    "model": fields["deviceName"],
                    "api_version": fields.get("apiVersion"),
                    "driver": fields.get("driverVersion"),
                    "type": fields.get("deviceType"),
                }
            )
    return {
        "available": bool(devices) if version else None,
        "version": version[1] if version else None,
        "devices": devices,
    }


def discover():
    system = platform.system()
    cpu = {"model": None, "physical_cores": None, "logical_cores": os.cpu_count()}
    ram = {"total_mib": None, "available_mib": None}
    probe = {"Windows": _windows, "Linux": _linux, "Darwin": _mac}.get(system)
    gpus = probe(cpu, ram) if probe else []
    vulkan = _vulkan()
    if not gpus:
        gpus = [
            _gpu(d["model"], None, d["driver"])
            for d in vulkan["devices"]
            if d["type"]
            in (
                "PHYSICAL_DEVICE_TYPE_DISCRETE_GPU",
                "PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU",
            )
        ]
    return {"os": system, "cpu": cpu, "ram": ram, "gpus": gpus, "vulkan": vulkan}
