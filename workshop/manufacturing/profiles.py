"""List printer/material combinations and their local coupon evidence."""

import json
from dataclasses import asdict, replace

from .. import core
from ..parts import catalog
from ..parts.catalog import require


def register(sub):
    p = sub.add_parser(
        "print-profiles",
        help="list or initialize local printer profiles and review calibration records",
    )
    p.add_argument("profile", nargs="?", help="profile ID")
    p.add_argument(
        "--init",
        action="store_true",
        help="create a new local profile with zero correction",
    )
    p.add_argument(
        "--base", help="template for geometry and layer settings (default generic-pla)"
    )
    p.add_argument("--printer", help="printer name for the new profile")
    p.add_argument("--material", help="material for the new profile")
    p.add_argument("--json", action="store_true")


def initialize(name, printer, material, base="generic-pla"):
    require(
        name and printer and material,
        "Provide a new profile ID, --printer and --material",
    )
    core.valid_name(name)
    source = catalog.profile(base)
    profile = replace(
        source, printer=printer, material=material, hole_correction_mm=0.0
    )
    return catalog.save_local(
        name,
        profile,
        "# Confirm the physical bed, nozzle, margins and material before printing a coupon.",
    )


def describe(name):
    item = catalog.profile(name)
    path = catalog.profile_path(name)
    info = {
        "id": name,
        "scope": path.parent.name,
        "settings": asdict(item),
        "status": "no coupon record",
    }
    prefix = "# Coupon measurements "
    raw = path.read_text(encoding="utf-8-sig").splitlines()[0]
    if raw.startswith(prefix):
        record = json.loads(raw[len(prefix) :])
        require(isinstance(record, dict), "Invalid calibration record")
        info["coupon"] = record
        if "profile_sha256" not in record:
            info["status"] = "legacy coupon record, recheck printer settings"
        elif record["profile_sha256"] != catalog.profile_digest(item):
            info["status"] = "profile changed since measurement"
        else:
            info["status"] = "coupon recorded, confirm with another print"
    return info


def library(name=None):
    ids = (
        [name]
        if name
        else sorted(
            {
                p.stem
                for folder in ("print", "local")
                for p in catalog.profile_directory(folder).glob("*.toml")
            }
        )
    )
    return [describe(profile) for profile in ids]


def run(args):
    data = {}
    if args.init:
        data["created"] = str(
            initialize(
                args.profile, args.printer, args.material, args.base or "generic-pla"
            )
        )
    else:
        require(
            not any(x is not None for x in (args.base, args.printer, args.material)),
            "--base, --printer and --material require --init",
        )
    data["profiles"] = library(args.profile)
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        for row in data["profiles"]:
            p = row["settings"]
            print(
                f"{row['id']} [{row['scope']}] {p['printer']} / {p['material']} / nozzle {p['nozzle_mm']:g} mm / bore correction {p['hole_correction_mm']:+g} mm / {row['status']}"
            )
        if "created" in data:
            print("Review all settings in", data["created"])
    return 0
