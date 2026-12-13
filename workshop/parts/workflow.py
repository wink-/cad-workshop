"""Reproducible project builds and explicit, local-only slicer handoff."""

import hashlib
import itertools
import json
import os
import subprocess
import tomllib
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from .. import apps, core
from . import catalog, geometry, inspection, review
from .catalog import number, require
from .design import layout

FILES = (
    "design.toml",
    "model.step",
    "print.3mf",
    "print.stl",
    "bores.csv",
    "print.md",
    "review.svg",
)


project = core.project


def inputs(folder, profile_name):
    source = (folder / "design.toml").read_bytes()
    data = tomllib.loads(source.decode("utf-8-sig"))
    require(
        data.get("name") == folder.name,
        "design.toml name must match the project folder",
    )
    printer = catalog.profile(profile_name)
    nominal = layout(data, printer)
    return source, printer, nominal, nominal.printable(printer)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metadata(folder, profile_name, printer, nominal, printed, checks, hashes):
    return {
        "project": folder.name,
        "part": nominal.part,
        "profile": profile_name,
        "printer": asdict(printer),
        "hardware": asdict(nominal.hardware),
        "fit": nominal.fit,
        "bore_tolerance_mm": nominal.tolerance,
        "envelope_mm": list(nominal.size),
        "target_bores_mm": [h.diameter for h in nominal.holes],
        "mesh_bores_mm": [h.diameter for h in printed.holes],
        "min_wall_mm": round(min(nominal.min_web(upper=True), printed.min_web()), 6),
        "required_wall_mm": printer.wall,
        "checks": checks,
        "sha256": hashes,
    }


def build(folder, profile_name):
    source, printer, nominal, printed = inputs(folder, profile_name)
    out = folder / "out"
    out.mkdir(exist_ok=True)
    dest = out / datetime.now(UTC).strftime("build-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / "verified"
        stage.mkdir()
        (stage / "design.toml").write_bytes(source)
        geometry.export(stage, nominal, printed)
        checks = inspection.inspect(stage, nominal, printed)
        review.write_files(stage, folder.name, nominal, printed, printer, profile_name)
        report = metadata(
            folder,
            profile_name,
            printer,
            nominal,
            printed,
            checks,
            {f: sha(stage / f) for f in FILES},
        )
        (stage / "checks.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf8"
        )
        stage.rename(dest)
    return dest, report


def validate(folder):
    builds = sorted(p for p in (folder / "out").glob("build-*Z") if p.is_dir())
    require(builds, f"Run cad build {folder.name} first.")
    dest = builds[-1]
    report = json.loads((dest / "checks.json").read_text(encoding="utf8"))
    require(
        isinstance(report, dict)
        and isinstance(report.get("profile"), str)
        and isinstance(report.get("sha256"), dict),
        "Invalid build record. Rebuild the project.",
    )
    source, printer, nominal, printed = inputs(folder, report["profile"])
    require(
        source == (dest / "design.toml").read_bytes(),
        "Design changed. Rebuild before printing.",
    )
    require(
        report.get("printer") == asdict(printer)
        and report.get("hardware") == asdict(nominal.hardware),
        "Profile or hardware changed. Rebuild before printing.",
    )
    for file in FILES:
        require(
            sha(dest / file) == report["sha256"].get(file),
            f"{file} changed. Rebuild before printing.",
        )
    checks = inspection.inspect(dest, nominal, printed)
    require(
        set(report["sha256"]) == set(FILES)
        and report
        == metadata(
            folder,
            report["profile"],
            printer,
            nominal,
            printed,
            checks,
            report["sha256"],
        ),
        "Validation report differs. Rebuild the project.",
    )
    return dest, report, printer, nominal, printed


def handoff(folder, launch):
    dest, *_ = validate(folder)
    print((dest / "print.md").read_text(encoding="utf8"))
    path = dest / "print.3mf"
    print(path)
    if launch:
        tool = os.environ.get("CAD_SLICER") or apps.locate("prusaslicer")
        require(
            tool and Path(tool).is_file(),
            "Install the print profile with cad apps print --install or set CAD_SLICER to the slicer executable.",
        )
        subprocess.Popen([tool, str(path)])


def calibrate(folder, measured, save=None):
    dest, report, printer, nominal, printed = validate(folder)
    require(nominal.part == "coupon", "Calibration requires a coupon project")
    require(len(measured) == 5, "Supply five measured diameters from the clipped end")
    for value in measured:
        number(value, "measured diameter")
    require(
        all(a <= b for a, b in itertools.pairwise(measured)),
        "Read holes from smallest to largest",
    )
    offsets = [h.diameter - m for h, m in zip(printed.holes, measured, strict=True)]
    adjustment = round(median(offsets), 6)
    require(
        max(offsets) - min(offsets) <= 0.2 + 1e-8,
        "Inconsistent errors across the strip. Check measurements and scale.",
    )
    corrected = replace(printer, hole_correction_mm=adjustment)
    nominal.check(corrected)
    result = {
        "build": dest.name,
        "measured_mm": list(measured),
        "source_profile": report["profile"],
        "previous_mm": printer.hole_correction_mm,
        "suggested_mm": adjustment,
    }
    if save:
        result.update(
            profile_sha256=catalog.profile_digest(corrected),
            source_profile_sha256=catalog.profile_digest(printer),
            recorded_utc=datetime.now(UTC).isoformat(timespec="seconds"),
            coupon_sha256=report["sha256"]["print.3mf"],
            mesh_bores_mm=report["mesh_bores_mm"],
        )
        catalog.save_local(
            save, corrected, "# Coupon measurements " + json.dumps(result)
        )
        result["saved_profile"] = save
    return result


def measure(folder, measured):
    """Evaluate cooled, physical fastener bores against nominal limits, in CSV order."""
    dest, _, _, nominal, _ = validate(folder)
    targets = [(i, h) for i, h in enumerate(nominal.holes, 1) if h.role == "fastener"]
    require(targets, "Use cad calibrate for a coupon")
    require(
        len(measured) == len(targets),
        f"Supply {len(targets)} fastener diameters in bores.csv order, excluding the center bore",
    )
    rows = []
    for (i, h), actual in zip(targets, measured, strict=True):
        number(actual, "measured diameter")
        error = actual - h.diameter
        rows.append(
            {
                "id": i,
                "measured_mm": actual,
                "target_mm": h.diameter,
                "error_mm": round(error, 6),
                "pass": abs(error) <= nominal.tolerance + 1e-9,
            }
        )
    return {
        "build": dest.name,
        "ok": all(r["pass"] for r in rows),
        "bores": rows,
        "tolerance_mm": nominal.tolerance,
    }
