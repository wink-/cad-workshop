"""Mechanical CLI. Keep CAD imports lazy for catalog and project operations."""

import json
from dataclasses import asdict

from . import catalog, design


def register(sub, new=None):
    if new is not None:
        new.add_argument(
            "--type",
            dest="part",
            choices=design.PARTS,
            help="part template (default spacer)",
        )
        new.add_argument("--hardware", help="fastener ID (default M4)")
    sub.add_parser("parts", help="list parametric part types")
    hw = sub.add_parser("hardware", help="list fasteners or show dimensions for an ID")
    hw.add_argument("id", nargs="?")
    hw.add_argument("--json", action="store_true")
    for command, desc in (
        ("print", "review or open the latest validated 3MF"),
        ("measure", "check physical fastener bores against design limits"),
        ("calibrate", "estimate diameter correction from a printed coupon"),
    ):
        p = sub.add_parser(command, help=desc)
        p.add_argument("name", help="project under projects/")
        p.add_argument("--json", action="store_true")
        if command == "print":
            p.add_argument(
                "--open",
                action="store_true",
                help="open in local slicer without printing",
            )
        if command == "measure":
            p.add_argument(
                "--measured",
                type=float,
                nargs="+",
                required=True,
                metavar="MM",
                help="fastener diameters in bores.csv order",
            )
        if command == "calibrate":
            p.add_argument(
                "--measured",
                type=float,
                nargs=5,
                required=True,
                metavar="MM",
                help="five measured diameters from the clipped end",
            )
            p.add_argument(
                "--save",
                metavar="PROFILE",
                help="write a new local profile without overwriting",
            )


def run(args):
    if args.command == "parts":
        for key, desc in design.PARTS.items():
            print(f"{key:12} {desc}")
        return
    if args.command == "hardware":
        if args.id:
            data = asdict(catalog.lookup(args.id))
            if args.json:
                print(json.dumps(data, indent=2))
            else:
                for key, value in data.items():
                    print(f"{key:18} {value if value is not None else 'not specified'}")
        elif args.json:
            print(
                json.dumps([asdict(h) for h in catalog.hardware().values()], indent=2)
            )
        else:
            print("ID          Shank     Pitch     Close    Normal     Loose   (mm)")
            for h in catalog.hardware().values():
                print(
                    f"{h.id:8} {h.shank_mm:8g} {h.pitch_mm:9g} {h.close_mm:9g} {h.normal_mm:9g} {h.loose_mm:9g}"
                )
        return

    from .. import core
    from . import workflow

    folder = workflow.project(args.name)
    if args.command == "print":
        workflow.handoff(folder, args.open, as_json=args.json)
        return
    if args.command == "measure":
        result = workflow.measure(folder, args.measured)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            for row in result["bores"]:
                verdict = "PASS" if row["pass"] else "FAIL"
                print(
                    f"{verdict}  Hole {row['id']}  {row['measured_mm']:g} mm  error {row['error_mm']:+g} mm"
                )
        return 0 if result["ok"] else 1
    if args.command == "calibrate":
        result = workflow.calibrate(folder, args.measured, args.save)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(
                f"Suggested total diameter correction: {result['suggested_mm']:+g} mm. Verify with a new coupon."
            )
            if args.save:
                print(f"Saved local profile {args.save}")
        return
    if args.command == "build":
        path, report = workflow.build(folder, args.profile or catalog.DEFAULT_PROFILE)
    else:
        path, report, *_ = workflow.validate(folder)
    if args.json:
        print(json.dumps(core.public_cli({"directory": path, **report}), indent=2))
    else:
        print(
            f"Verified STEP, 3MF and STL for {folder.name}. Profile: {report['profile']}"
        )
        print(
            f"Minimum wall {report['min_wall_mm']:g} mm, required {report['required_wall_mm']:g} mm"
        )
        if report["profile"] == catalog.DEFAULT_PROFILE:
            print(
                "Example printer settings. Verify on the actual machine before printing."
            )
        print(core.public_path(path))
