"""Optional rendering trials. No package manager, editor or project changes."""

import json
import subprocess
from pathlib import Path

from .. import intent
from ..benchmark import write
from ..parts.catalog import require
from . import release, watch


def register(sub):
    lab = sub.add_parser(
        "lab", help="discover releases and benchmark isolated renderers"
    )
    actions = lab.add_subparsers(dest="action", required=True)
    for name, info in [
        ("studio", "render a checked local project in stock Blender"),
        ("cloud-status", "inspect local readiness for Google AI Ultra cloud GPU workflows"),
        ("scan", "discover public repositories and watch releases"),
        ("fetch", "download and verify the pinned Baku archive without running it"),
        ("bench", "benchmark stock Blender and Baku on synthetic scenes"),
        ("handoff", "author public examples in isolated WSL Baku and render in Windows HIP"),
        ("handoff-report", "replay a reference handoff or the full suite offline"),
        ("native", "render public references with the pinned Windows Baku fork"),
        ("native-report", "verify a native Windows Baku run offline"),
        ("devices", "pair stock Blender CPU and GPU on synthetic scenes"),
        ("devices-report", "verify a stock device campaign offline"),
        ("report", "recheck the trial evidence and make a report"),
        ("compare", "compare two campaigns for regressions"),
    ]:
        p = actions.add_parser(name, help=info)
        if name == "fetch":
            p.add_argument("--handoff", action="store_true",
                           help="fetch the separate public scene handoff pin")
        if name == "devices":
            from .stock import BACKENDS

            p.add_argument("--device", choices=BACKENDS[1:], required=True)
            p.add_argument("--repeats", type=int, choices=range(2, 9), default=3)
        if name == "devices-report":
            p.add_argument("folder", type=Path)
        if name in ("handoff", "native"):
            from .fixtures import CASES

            p.add_argument("--kit", type=Path, required=True,
                           help="pinned portable Windows ZIP" if name == "native" else "signed Linux kit")
            p.add_argument("--scene", choices=(*CASES, "all"), default="workbench",
                           help="public fixture, or all four still pairs (default workbench)")
            if name == "native":
                p.add_argument("--backend", required=True, choices=("hip", "hiprt", "compare"),
                               help="Baku mode, or both modes plus stock Blender")
                p.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
                p.add_argument("--compare-denoise", action="store_true",
                               help="also measure raw stills with --backend compare")
            else:
                p.add_argument("--wsl-distro", help="trusted Linux x64 distribution")
            p.add_argument("--animation", action="store_true",
                           help="animate both drawers and doors and verify every HIP frame")
        if name in ("handoff-report", "native-report"):
            p.add_argument("folder", type=Path)
            p.add_argument("--json", action="store_true")
            continue
        if name == "studio":
            from .. import cloud_gpu

            p.add_argument("name")
            p.add_argument("--blender-dir", type=Path)
            p.add_argument("--cloud", choices=cloud_gpu.PROVIDERS)
            p.add_argument("--gpu", choices=tuple(cloud_gpu.GPU_TIERS))
            p.add_argument("--device", choices=cloud_gpu.CYCLES_DEVICES)
            p.add_argument("--size")
            p.add_argument("--samples", type=int)
            p.add_argument("--denoise", action="store_true", help="enable Cycles OpenImageDenoise on local stock Blender renders")
            p.add_argument(
                "--camera-side",
                choices=("-y", "+y", "auto"),
                default="-y",
                help="camera side along Y ('+y' faces front-projecting wall systems; 'auto' picks based on geometry)",
            )
            p.add_argument("--high-mem", action="store_true")
            p.add_argument("--auth", choices=cloud_gpu.AUTH_MODES, default="oauth2")
            p.add_argument("--stage-only", action="store_true")
            p.add_argument("--spot", action="store_true")
            p.add_argument("--import-cloud", type=Path, metavar="RESULT_ZIP")
            choice = p.add_mutually_exclusive_group()
            choice.add_argument("--framing", action="store_true")
            choice.add_argument("--assembly", action="store_true")
        if name == "scan":
            source = p.add_mutually_exclusive_group(required=True)
            source.add_argument("--online", action="store_true")
            source.add_argument("--snapshot", type=Path)
            p.add_argument("--watch", action="append", default=[], metavar="OWNER/REPO")
            p.add_argument("--topic", default="blender-mcp")
            p.add_argument("--previous", type=Path)
        if name == "bench":
            p.add_argument("--kit", type=Path, required=True)
            p.add_argument(
                "--frozen", type=Path, help="Workshop 18 reference scenes only"
            )
            p.add_argument("--device", choices=["CPU", "CUDA", "OPTIX"], default="CPU")
            p.add_argument("--repeats", type=int, choices=range(2, 9), default=3)
            p.add_argument("--blender-dir", type=Path)
        if name == "report":
            p.add_argument("folder", type=Path)
            p.add_argument("--review", type=Path)
        if name == "compare":
            p.add_argument("before", type=Path)
            p.add_argument("after", type=Path)
        p.add_argument(
            "--output", type=Path, required=name in ("bench", "fetch", "devices", "handoff", "native")
        )
        p.add_argument("--json", action="store_true")


def run(args):
    try:
        return dispatch(args)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Lab operation timed out.") from exc
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError) as exc:
        raise ValueError(
            "Malformed lab data. Check the inputs and trial files."
        ) from exc


def dispatch(args):
    status = 0
    if args.action in ("devices", "devices-report"):
        from . import devices, report

        if args.action == "devices":
            root = args.output
            devices.run(root, args.device, args.repeats)
        else:
            root = args.folder
        data = devices.assess(root)
        if args.action == "devices":
            from .. import capabilities

            capabilities.automatic(capabilities.history.campaign, root, data)
        dest = root / "review" if args.action == "devices" else args.output
        if dest:
            write(
                {"index.html": report.device_html(root, data), "results.json": data},
                "devices",
                devices.destination(dest),
            )
            data["directory"] = str(dest)
        if not args.json:
            data.pop("pairs")
            data.pop("by_case")
        status = int(data["status"] != "passed")
    elif args.action in ("native", "native-report"):
        from . import native

        if args.action == "native":
            data = native.run(args.kit, args.output, args.scene, args.backend, args.repeats,
                              args.animation, args.compare_denoise)
        else:
            data = native.assess(args.folder)
        summary = native.summary(data)
        data = data | summary if args.json else summary
        status = int(data["status"] != "passed")
    elif args.action in ("handoff", "handoff-report"):
        from . import handoff

        if args.action == "handoff":
            data = handoff.run(args.kit, args.output, args.wsl_distro,
                               name=args.scene, animation=args.animation)
        else:
            data = handoff.assess(args.folder)
        status = int(data["status"] != "passed")
    elif args.action == "cloud-status":
        from .. import cloud_gpu

        data = cloud_gpu.status()
    elif args.action == "studio":
        from .studio import render

        data = render(args)
    elif args.action == "fetch":
        pin = release.HANDOFF if args.handoff else release.BENCH
        release.fetch(args.output, pin)
        data = {"directory": str(args.output), "verified": pin.digest}
    elif args.action == "scan":
        current = (
            watch.scan(args.watch, args.topic)
            if args.online
            else intent.read(args.snapshot)
        )
        prior = intent.read(args.previous) if args.previous else None
        items = watch.diff(current, prior)
        known = {d["repository"] for d in prior["discoveries"]} if prior else set()
        new = [
            d["repository"]
            for d in current["discoveries"]
            if d["repository"] not in known
        ]
        data = {
            "watch": items,
            "new_repositories": new,
            "discoveries": current["discoveries"],
            "errors": current["errors"],
        }
        status = (
            1
            if data["errors"]
            else 2
            if (any(v["review"] for v in items) or (prior and new))
            else 0
        )
        dest = write(
            {"scan.json": current, "changes.json": data}, "lab-scan", args.output
        )
        data["directory"] = str(dest)
    else:
        from . import campaign, report, score

        if args.action == "compare":
            data = report.changes(score.assess(args.before), score.assess(args.after))
            dest = write({"comparison.json": data}, "lab-comparison", args.output)
            status = int(bool(data["regressions"]))
        else:
            if args.action == "bench":
                require(not args.output.exists(), "Choose a new output folder.")
                campaign.run(
                    args.kit,
                    args.output,
                    args.device,
                    args.repeats,
                    args.blender_dir,
                    args.frozen,
                )
                root = args.output
                dest = root / "review"
                review = None
            else:
                root = args.folder
                dest = args.output
                review = intent.read(args.review) if args.review else None
            result = score.assess(root, review)
            dest = write(report.files(root, result), "lab-review", dest)
            status = {"blocked": 1, "pending": 2, "ready_for_review": 0}[
                result["status"]
            ]
            data = {
                k: result[k]
                for k in (
                    "status",
                    "recommendation",
                    "passed_pairs",
                    "requested_pairs",
                    "summary",
                    "blocked",
                    "pending",
                )
            }
        data["directory"] = str(dest)
    print(json.dumps(data, indent=2, allow_nan=False))
    return status
