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


def _parse_local_size(raw):
    if raw is None:
        return None
    require(isinstance(raw, str) and "x" in raw.lower(), "Use --size WIDTHxHEIGHT (e.g. 1280x720).")
    parts = raw.lower().split("x")
    require(len(parts) == 2 and all(p.isdigit() for p in parts), "Use integer --size WIDTHxHEIGHT.")
    w, h = int(parts[0]), int(parts[1])
    require(256 <= w <= 3840 and 256 <= h <= 3840, "--size dimensions must be between 256 and 3840 pixels.")
    return (w, h)


def resolve_camera_side(scene, camera_side="-y"):
    """Resolve '-y', '+y', or 'auto' (picks '+y' for thin wall assemblies projecting toward +Y)."""
    require(camera_side in ("-y", "+y", "auto"), "camera_side must be '-y', '+y', or 'auto'.")
    if camera_side != "auto":
        return camera_side
    pts = [pt for obj in scene.get("objects", []) for pt in obj.get("points", [])]
    if not pts:
        return "-y"
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    span_x = max(xs) - min(xs)
    span_y = max(ys) - min(ys)
    if span_y <= 0 or span_x <= 2.5 * span_y:
        return "-y"
    mid_y = 0.5 * (min(ys) + max(ys))
    mean_y = sum(ys) / len(ys)
    return "+y" if mean_y <= mid_y + 0.05 * span_y else "-y"


def render_checked(
    root,
    expected,
    blender_dir,
    *,
    approved=None,
    force_cpu=False,
    size=None,
    samples=None,
    denoise=False,
    camera_side="-y",
):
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
    extra = {}
    if size is not None:
        extra["size"] = size
    if samples is not None:
        extra["samples"] = samples
    if denoise:
        extra["denoise"] = True
    if camera_side != "-y":
        extra["camera_side"] = camera_side
    if not exe:
        return _trial(root, expected, blender_dir, None, "CPU", sandbox, **extra)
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
        result = _trial(root, expected, blender_dir, exe, device, sandbox, **extra)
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


def _trial(
    root,
    expected,
    blender_dir,
    exe,
    device,
    sandbox,
    *,
    size=None,
    samples=None,
    denoise=False,
    camera_side="-y",
):
    if sandbox:
        if exe and exe != Path("/usr/bin/blender").resolve():
            blender_dir = exe.parent
            require(
                exe.name == "blender", "Select a self-contained Blender distribution."
            )
        station.prepare(root, expected, "CPU", blender_dir)
    else:
        stock.prepare(
            exe,
            root,
            expected,
            size=size,
            samples=samples,
            denoise=denoise,
            camera_side=camera_side,
        )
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
        size=size,
        samples=samples,
    )
    require(
        result["ok"],
        f"Stock Blender {device} failed device or scene validation. "
        "Check the renderer with cad hardware-probe or configure --renderer CPU.",
    )
    result.update(device=device, blend_sha256=source)
    return result


def prepare_scene(folder, assembly=False, framing=False):
    """Validate revision, intent, and assembly review before staging or rendering."""
    rec = records.read(folder)
    spec = intent.current(folder)
    intent.checked(rec)
    intent.enforce(rec, spec)
    scene = model.live_data(rec, assembly, framing, brep=False)
    findings = scene.pop("report").get("findings", [])
    require(not findings, "Resolve assembly review findings before rendering.")
    scene["revision"] = {
        "custom": "enclosure",
        "part": "enclosure",
        "building": "shed",
    }.get(rec.kind, rec.kind)
    expected = fixtures.target(scene)
    return rec, spec, scene, expected


def render(args, *, approved=None, force_cpu=False):
    import_cloud = getattr(args, "import_cloud", None)
    cloud = getattr(args, "cloud", None)
    stage_only = bool(getattr(args, "stage_only", False))
    high_mem = bool(getattr(args, "high_mem", False))
    spot = bool(getattr(args, "spot", False))
    size = getattr(args, "size", None)
    samples = getattr(args, "samples", None)
    gpu_tier = getattr(args, "gpu", None) or "L4"
    cloud_device = getattr(args, "device", None) or "OPTIX"
    auth = getattr(args, "auth", None) or "oauth2"

    if import_cloud or cloud:
        require(
            approved is None and not force_cpu and not args.blender_dir,
            "Cloud studio rendering cannot be combined with local queued or --blender-dir runs.",
        )
        require(
            not (import_cloud and cloud),
            "Choose either --cloud or --import-cloud, not both.",
        )
        from .. import cloud_gpu

        if import_cloud:
            return cloud_gpu.verify_and_publish_studio(
                args.name,
                import_cloud,
                assembly=args.assembly,
                framing=args.framing,
                output=args.output,
                provider=None,
                gpu_tier=getattr(args, "gpu", None),
            )
        if stage_only or cloud == "gcp-batch":
            return cloud_gpu.stage_studio(
                args.name,
                provider=cloud,
                gpu_tier=gpu_tier,
                device=cloud_device,
                size=size,
                samples=samples,
                assembly=args.assembly,
                framing=args.framing,
                high_mem=high_mem,
                spot=spot,
                output=args.output,
            )
        return cloud_gpu.execute_colab_studio(
            args.name,
            gpu_tier=gpu_tier,
            device=cloud_device,
            size=size,
            samples=samples,
            assembly=args.assembly,
            framing=args.framing,
            high_mem=high_mem,
            auth=auth,
            output=args.output,
        )

    require(
        not any(
            (
                stage_only,
                high_mem,
                spot,
                getattr(args, "gpu", None) is not None,
                getattr(args, "device", None) is not None,
            )
        ),
        "Cloud options (--gpu, --device, --stage-only, --high-mem, --spot) require --cloud.",
    )
    local_size = _parse_local_size(size)
    if samples is not None:
        require(type(samples) is int and 4 <= samples <= 256, "--samples must be an integer between 4 and 256.")
    denoise = bool(getattr(args, "denoise", False))
    raw_side = getattr(args, "camera_side", "-y") or "-y"
    folder = records.project(args.name)
    rec, spec, scene, expected = prepare_scene(folder, args.assembly, args.framing)
    camera_side = resolve_camera_side(scene, raw_side)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "live.json").write_text(json.dumps(scene))
        output = root / "result"
        result = render_checked(
            root,
            expected,
            args.blender_dir,
            approved=approved,
            force_cpu=force_cpu,
            size=local_size,
            samples=samples,
            denoise=denoise,
            camera_side=camera_side,
        )
        result.update(
            source=rec.identity(),
            intent_sha256=intent.digest(spec),
            camera_side=camera_side,
            denoise=denoise,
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
