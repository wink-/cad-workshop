"""One-way stock Blender handoff. The candidate never sees personal geometry."""

import json
import platform
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import intent
from ..benchmark import write
from ..parts.catalog import require
from ..review import model, records
from . import devices, fixtures, hardware, inventory, station, stock


def render_checked(root, expected, blender_dir, *, approved=None, force_cpu=False):
    """Use the saved station choice only for the executable that was tested."""
    sandbox = platform.system() == "Linux"
    require(
        not blender_dir or sandbox,
        "Use cad machine configure --app for native Blender.",
    )
    require(
        approved is None or not blender_dir, "Queued renders use the station Blender."
    )
    exe = None if blender_dir else devices.executable()
    if not exe:
        return _trial(root, expected, blender_dir, None, "CPU", sandbox)
    from .. import capabilities

    info = inventory.discover()
    renderer = hardware.fingerprint(info, exe)
    saved = hardware.settings()
    status = hardware.resolve(info, exe, saved, renderer)
    device = status["selected"]
    if approved is not None:
        device = "CPU" if force_cpu else device
        require(
            approved in stock.BACKENDS
            and device == approved
            and status["current"]
            and "CYCLES" in status["engines"]
            and (device == "CPU" or status["devices"].get(device))
            and hardware.passed(status["tests"].get("CPU"))
            and hardware.passed(status["tests"].get(device)),
            "The queued Blender device is no longer selected or verified.",
        )
    ok = False
    try:
        result = _trial(root, expected, blender_dir, exe, device, sandbox)
        if approved is not None:
            require(
                result["device"] == approved
                and devices.executable() == exe
                and hardware.fingerprint(inventory.discover(), exe) == renderer
                and hardware.settings() == saved,
                "Blender, device or rendering settings changed during the job.",
            )
        ok = True
        return result
    finally:
        capabilities.automatic(capabilities.remember_render, renderer, device, ok)


def _trial(root, expected, blender_dir, exe, device, sandbox):
    if sandbox:
        if exe and exe != Path("/usr/bin/blender").resolve():
            blender_dir = exe.parent
            require(
                exe.name == "blender", "Select a self-contained Blender distribution."
            )
        station.prepare(root, expected, "CPU", blender_dir)
    else:
        stock.prepare(exe, root, expected)
    output = root / "result"
    source = records.sha((root / "source.blend").read_bytes())
    stock.trial(exe, root, output, device, sandbox=sandbox, blender=blender_dir)
    result, _ = stock.evaluate(
        output,
        expected,
        device,
        source,
        stock.digests(output),
        system=platform.system(),
    )
    require(
        result["ok"],
        f"Stock Blender {device} failed device or scene validation. "
        "Check the renderer with cad hardware-probe or configure --renderer CPU.",
    )
    result.update(device=device, blend_sha256=source)
    return result


def render(args, *, approved=None, force_cpu=False):
    folder = records.project(args.name)
    rec = records.read(folder)
    spec = intent.current(folder)
    intent.checked(rec)
    intent.enforce(rec, spec)
    scene = model.live_data(rec, args.assembly, args.framing, brep=False)
    findings = scene.pop("report").get("findings", [])
    require(not findings, "Resolve assembly review findings before rendering.")
    scene["revision"] = {
        "custom": "enclosure",
        "part": "enclosure",
        "building": "shed",
    }.get(rec.kind, rec.kind)
    expected = fixtures.target(scene)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "live.json").write_text(json.dumps(scene))
        output = root / "result"
        result = render_checked(
            root, expected, args.blender_dir, approved=approved, force_cpu=force_cpu
        )
        result.update(
            source=rec.identity(),
            intent_sha256=intent.digest(spec),
        )
        require(
            records.read(folder).identity() == rec.identity()
            and intent.current(folder) == spec,
            "Design or requirements changed during render.",
        )
        dest = args.output or folder / "out" / datetime.now(UTC).strftime(
            "studio-%Y%m%d-%H%M%S-%fZ"
        )
        write(
            {
                "studio.blend": (root / "source.blend").read_bytes(),
                "hero.png": (output / "first.png").read_bytes(),
                "detail.png": (output / "warm.png").read_bytes(),
                "checks.json": result,
            },
            "studio",
            dest,
        )
    return {
        "directory": str(dest),
        "device": result["device"],
        "checks": result["checks"],
        "components": len(expected),
    }
