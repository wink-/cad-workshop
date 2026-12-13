"""Local discovery, synthetic qualification and per-machine Cycles policy."""

import json
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from .. import apps, intent, machine
from ..parts.catalog import require
from . import campaign, devices, fixtures, inventory, score, stock


def settings():
    path = machine.render_settings()
    if path.parent.is_symlink() or path.parent.is_junction() or not path.exists():
        return {}
    try:
        return intent.read(path)
    except (OSError, ValueError):
        return {}


def preference(mode):
    path = machine.render_settings()
    if mode == "CPU" and not path.exists():
        return
    machine.write_local(path, settings() | {"mode": mode})


def fingerprint(info, exe):
    # Available RAM fluctuates constantly. Bind the choice to stable facts only.
    return intent.digest(
        {
            "os": info["os"],
            "release": platform.version(),
            "cpu": info["cpu"],
            "gpus": info["gpus"],
            "binary": devices.binary_digest(exe),
            "path": str(exe),
            "protocol": campaign.protocol(),
            "schema": 1,
        }
    )


def passed(row):
    return (
        isinstance(row, dict)
        and row.get("ok") is True
        and all(
            score.finite(t) and t > 0
            for t in (row.get("preview_ms"), row.get("iteration_ms"))
        )
    )


def winner(tests):
    """Minimize time to the first preview plus one saved edit. CPU wins ties."""

    def cost(key):
        row = tests.get(key)
        return row["preview_ms"] + row["iteration_ms"] if passed(row) else float("inf")

    if cost("CPU") == float("inf"):
        return "CPU"
    return min(stock.BACKENDS, key=cost)


def status():
    info = inventory.discover()
    path = apps.locate("blender")
    saved = settings()
    signature = fingerprint(info, Path(path).resolve()) if path and saved else None
    return resolve(info, path, saved, signature)


def resolve(info, path, saved, signature):
    """Use one hardware sample and one executable hash across all station views."""
    report = dict(
        inventory=info,
        blender=bool(path),
        current=False,
        selected="CPU",
        version=None,
        verified_at=None,
        engines=[],
        devices={},
        tests={},
        vulkan_test=None,
    )
    if not path or not signature or saved.get("fingerprint") != signature:
        return report
    if not (
        isinstance(saved.get("tests"), dict)
        and isinstance(saved.get("devices"), dict)
        and isinstance(saved.get("engines"), list)
    ):
        return report
    for field in (
        "version",
        "verified_at",
        "engines",
        "devices",
        "tests",
        "vulkan_test",
    ):
        report[field] = saved.get(field)
    report["current"] = True
    if saved.get("mode") == "auto":
        report["selected"] = winner(report["tests"])
    return report


def vulkan_test(exe, root, engines):
    import cv2

    engine = next((e for e in engines if e.startswith("BLENDER_EEVEE")), None)
    if not engine or platform.system() not in ("Windows", "Linux"):
        return None
    dest = root / "vulkan"
    dest.mkdir()
    try:
        report = stock.invoke(exe, dest, "vulkan", {"engine": engine})
        image = cv2.imread(str(dest / "preview.png"), cv2.IMREAD_GRAYSCALE)
        report["ok"] = (
            report["backend"] == "VULKAN"
            and report["vendor"] in ("AMD", "NVIDIA", "INTEL")
            and not any(
                word in report["model"].lower()
                for word in ("llvmpipe", "software", "swiftshader")
            )
            and image is not None
            and image.shape == (160, 256)
            and bool(image.std() > 8)
        )
        return report
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"ok": False}


def probe(root, save):
    exe = devices.executable()
    root = devices.output(root)
    info = inventory.discover()
    signature = fingerprint(info, exe)
    if save:
        # Do not let a later switch back to auto revive a failed qualification.
        machine.write_local(
            machine.render_settings(), {"mode": "CPU", "incomplete": True}
        )
    capabilities = stock.invoke(exe, root, "devices", {})
    require("CYCLES" in capabilities["engines"], "This Blender lacks Cycles.")
    tests = {}
    case = fixtures.CASES[0]
    scene = devices.scene(exe, root, case)
    folder = root / case
    expected = fixtures.target(json.loads((folder / "live.json").read_bytes()))
    baseline = {}
    for backend in stock.BACKENDS:
        if backend != "CPU" and not capabilities["devices"].get(backend):
            continue
        dest = folder / backend
        stock.trial(exe, folder, dest, backend)
        hashes = stock.digests(dest)
        result, frames = stock.evaluate(
            dest, expected, backend, scene["source"], hashes, system=info["os"]
        )
        ok = result["ok"]
        if backend == "CPU" and ok:
            baseline = frames
        elif backend != "CPU" and ok:
            comparisons = {
                v: score.compare_frames(baseline[v], frames[v]) for v in baseline
            }
            result["images"] = comparisons
            ok = bool(baseline) and all(v["ok"] for v in comparisons.values())
        campaign.write(
            dest / "check.json", {"result": result, "files": hashes, "ok": ok}
        )
        metrics = result.get("metrics", {})
        tests[backend] = {
            "ok": ok,
            "preview_ms": round(metrics["preview"], 3) if ok else None,
            "iteration_ms": round(metrics["iteration"], 3) if ok else None,
            "error": None if ok else "Render, device evidence or scene checks failed.",
        }
    report = dict(
        **capabilities,
        tests=tests,
        mode="auto",
        fingerprint=signature,
        verified_at=datetime.now(UTC).isoformat(timespec="seconds"),
        vulkan_test=vulkan_test(exe, root, capabilities["engines"]),
    )
    require(
        fingerprint(inventory.discover(), exe) == signature,
        "Hardware or Blender changed during check.",
    )
    campaign.write(root / "probe.json", report | {"inventory": info, "scene": scene})
    if save:
        machine.write_local(machine.render_settings(), report)
    return dict(
        **capabilities,
        inventory=info,
        tests=tests,
        selected=winner(tests),
        vulkan_test=report["vulkan_test"],
        verified_at=report["verified_at"],
        saved=save,
        directory=str(root),
    )


def register(sub):
    for name, help_text in (
        ("hardware-info", "inspect this station and the current renderer selection"),
        ("hardware-probe", "test local stock Blender devices on a synthetic scene"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("--json", action="store_true")
        if name == "hardware-probe":
            parser.add_argument(
                "--output", type=Path, help="new evidence folder outside this checkout"
            )
            parser.add_argument(
                "--save",
                action="store_true",
                help="enable measured automatic selection",
            )


def run(args):
    if args.command == "hardware-info":
        data = status()
        code = 0
    else:
        root = args.output or Path.home() / "CAD Workshop Evidence" / datetime.now(
            UTC
        ).strftime("probe-%Y%m%d-%H%M%S-%fZ")
        try:
            data = probe(root, args.save)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Stock Blender capability check timed out.") from exc
        if args.save:
            from .. import capabilities

            capabilities.automatic(capabilities.refresh)
        code = int(any(not row["ok"] for row in data["tests"].values()))
    print(json.dumps(data, indent=2, allow_nan=False))
    return code
