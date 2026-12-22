"""Reproducible project builds and explicit, local-only slicer handoff."""

import hashlib
import itertools
import json
import math
import os
import subprocess
import time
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
    "model.html",
)
OPTIONAL_FILES = ("model.html",)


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


def _safe_rollout_error(exc_or_text):
    from ..adapters._common import sanitize_error

    return sanitize_error(exc_or_text)


def _elapsed_ms(start, result=None):
    from ..adapters._common import elapsed_ms

    return elapsed_ms(start, result)


def _record_proof(notes, home, **fields):
    """Record a rollout proof; bookkeeping failures never break a build."""
    from .. import rollout

    err = rollout.safe_record_proof(home, **fields)
    if err is not None:
        notes.append(err)


def _export_with_rollout(data_home, folder, stage, nominal, printed, notes):
    from .. import adapters, rollout

    if data_home is None:
        geometry.export(stage, nominal, printed)
        return inspection.inspect(stage, nominal, printed), None
    state = rollout.get_slot(data_home, "brep_kernel", "build123d")
    rollout_stage = state["stage"]
    backend_id = state["backend_id"]

    if rollout_stage == "incumbent":
        geometry.export(stage, nominal, printed)
        checks = inspection.inspect(stage, nominal, printed)
        return checks, None

    if rollout_stage == "shadow":
        t0 = time.perf_counter()
        geometry.export(stage, nominal, printed)
        checks = inspection.inspect(stage, nominal, printed)
        inc_ms = round(max(0.0, (time.perf_counter() - t0) * 1000.0), 3)
        shadow_dir = stage.parent / "shadow"
        shadow_dir.mkdir(exist_ok=True)
        shadow_passed = False
        max_bbox_delta_mm = None
        volume_delta_pct = None
        cand_ms = None
        shadow_err = ""
        try:
            c0 = time.perf_counter()
            cand_res = adapters.export_part_with_adapter(
                backend_id, shadow_dir, nominal, printed
            )
            cand_ms = _elapsed_ms(c0, cand_res)
            cmp_res = adapters.compare_part_outputs(
                stage, shadow_dir, nominal, printed
            )
            shadow_passed = bool(cmp_res.get("passed"))
            max_bbox_delta_mm = cmp_res.get("max_bbox_delta_mm")
            volume_delta_pct = cmp_res.get("volume_delta_pct")
            shadow_err = _safe_rollout_error(cmp_res.get("error", ""))
        except Exception as exc:
            shadow_passed = False
            shadow_err = _safe_rollout_error(exc) or exc.__class__.__name__
        _record_proof(
            notes,
            data_home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id=backend_id,
            stage="shadow",
            passed=shadow_passed,
            fallback_used=False,
            max_bbox_delta_mm=max_bbox_delta_mm,
            volume_delta_pct=volume_delta_pct,
            incumbent_ms=inc_ms,
            candidate_ms=cand_ms,
            case_name=folder.name[:128],
            error=shadow_err,
        )
        return checks, {
            "slot": "brep_kernel",
            "stage": "shadow",
            "backend": "build123d",
            "shadow_backend": backend_id,
            "shadow_parity": {
                "passed": shadow_passed,
                "max_bbox_delta_mm": max_bbox_delta_mm,
                "volume_delta_pct": volume_delta_pct,
                "error": shadow_err,
            },
        }

    if rollout_stage == "canary":
        t0 = time.perf_counter()
        try:
            cand_res = adapters.export_part_with_adapter(
                backend_id, stage, nominal, printed
            )
            checks = inspection.inspect(stage, nominal, printed)
            cand_ms = _elapsed_ms(t0, cand_res)
        except Exception as exc:
            safe_err = _safe_rollout_error(exc) or exc.__class__.__name__
            inc_t0 = time.perf_counter()
            try:
                for name in ("model.step", "print.3mf", "print.stl"):
                    (stage / name).unlink(missing_ok=True)
                geometry.export(stage, nominal, printed)
                checks = inspection.inspect(stage, nominal, printed)
            except Exception as fallback:
                safe_err = f"Fallback failed ({_safe_rollout_error(fallback)}). Candidate: {safe_err}"[:400]
                raise ValueError(safe_err) from None
            finally:
                # Even a failed fallback must reset the sequence of passing proofs.
                _record_proof(
                    notes,
                    data_home,
                    slot="brep_kernel",
                    incumbent_id="build123d",
                    backend_id=backend_id,
                    stage="canary",
                    passed=False,
                    fallback_used=True,
                    incumbent_ms=_elapsed_ms(inc_t0),
                    case_name=folder.name[:128],
                    error=safe_err,
                )
            return checks, {
                "slot": "brep_kernel",
                "stage": "canary",
                "backend": "build123d",
                "attempted_backend": backend_id,
                "fallback_used": True,
                "fallback_reason": safe_err,
            }
        _record_proof(
            notes,
            data_home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id=backend_id,
            stage="canary",
            passed=True,
            fallback_used=False,
            candidate_ms=cand_ms,
            case_name=folder.name[:128],
        )
        return checks, {
            "slot": "brep_kernel",
            "stage": "canary",
            "backend": backend_id,
            "fallback_used": False,
        }

    # promoted
    t0 = time.perf_counter()
    try:
        cand_res = adapters.export_part_with_adapter(
            backend_id, stage, nominal, printed
        )
        checks = inspection.inspect(stage, nominal, printed)
        cand_ms = _elapsed_ms(t0, cand_res)
    except Exception as exc:
        safe_err = _safe_rollout_error(exc) or exc.__class__.__name__
        _record_proof(
            notes,
            data_home,
            slot="brep_kernel",
            incumbent_id="build123d",
            backend_id=backend_id,
            stage="promoted",
            passed=False,
            fallback_used=False,
            case_name=folder.name[:128],
            error=safe_err,
        )
        raise ValueError(
            f"{safe_err} Run: cad stack rollout rollback brep_kernel"
        ) from None
    _record_proof(
        notes,
        data_home,
        slot="brep_kernel",
        incumbent_id="build123d",
        backend_id=backend_id,
        stage="promoted",
        passed=True,
        fallback_used=False,
        candidate_ms=cand_ms,
        case_name=folder.name[:128],
    )
    return checks, {
        "slot": "brep_kernel",
        "stage": "promoted",
        "backend": backend_id,
        "fallback_used": False,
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
        from .. import rollout

        notes = []
        checks, rollout_info = _export_with_rollout(
            rollout.home_for(folder), folder, stage, nominal, printed, notes
        )
        if rollout_info is not None and notes:
            rollout_info["proof_not_recorded"] = notes[-1]
        review.write_files(stage, folder.name, nominal, printed, printer, profile_name)
        from ..buildings.viewer import page as viewer_page
        from ..review.assembly import Item
        from ..review.model import mesh as viewer_mesh

        w, d, h = nominal.size
        model = viewer_mesh(Item(folder.name, geometry.solid(nominal), "model"))
        (stage / "model.html").write_text(
            viewer_page(
                json.dumps([[model]], separators=(",", ":")),
                folder.name,
                f"{w:g} × {d:g} × {h:g} mm   /   {nominal.part}   /   {nominal.hardware.id} {nominal.fit}",
                default_units="mm",
            ),
            encoding="utf8",
        )
        report = metadata(
            folder,
            profile_name,
            printer,
            nominal,
            printed,
            checks,
            {f: sha(stage / f) for f in FILES},
        )
        if rollout_info is not None:
            report["rollout"] = rollout_info
        (stage / "checks.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf8"
        )
        stage.rename(dest)
    return dest, report


def _validate_rollout(meta):
    """Validate historical build evidence independently of the current stage."""
    from ..adapters import is_candidate

    error = "Invalid engine record. Rebuild the project."
    require(isinstance(meta, dict) and meta.get("slot") == "brep_kernel", error)
    stage = meta.get("stage")
    backend = meta.get("backend")
    keys = {"slot", "stage", "backend"}
    if "proof_not_recorded" in meta:
        keys.add("proof_not_recorded")
        require(isinstance(meta["proof_not_recorded"], str) and meta["proof_not_recorded"], error)
    if stage == "shadow":
        keys.update(("shadow_backend", "shadow_parity"))
        require(backend == "build123d" and is_candidate("brep_kernel", meta.get("shadow_backend")), error)
        result = meta.get("shadow_parity")
        require(isinstance(result, dict) and set(result) == {
            "passed", "max_bbox_delta_mm", "volume_delta_pct", "error",
        }, error)
        passed = result["passed"]
        require(type(passed) is bool and isinstance(result["error"], str), error)
        require(bool(result["error"]) != passed, error)
        for field, limit in (("max_bbox_delta_mm", inspection.CAD_EPS), ("volume_delta_pct", 0.01)):
            value = result[field]
            if value is None and not passed:
                continue
            require(type(value) in (int, float) and math.isfinite(value) and value >= 0, error)
            require(not passed or value <= limit, error)
    else:
        keys.add("fallback_used")
        fallback = meta.get("fallback_used")
        require(stage in ("canary", "promoted") and type(fallback) is bool, error)
        if fallback:
            keys.update(("attempted_backend", "fallback_reason"))
            require(stage == "canary" and backend == "build123d", error)
            require(is_candidate("brep_kernel", meta.get("attempted_backend")), error)
            require(isinstance(meta.get("fallback_reason"), str) and meta["fallback_reason"], error)
        else:
            require(is_candidate("brep_kernel", backend), error)
    require(set(meta) == keys, error)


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
    expected_files = tuple(
        f for f in FILES if f not in OPTIONAL_FILES or f in report.get("sha256", {})
    )
    for file in expected_files:
        require(
            sha(dest / file) == report["sha256"].get(file),
            f"{file} changed. Rebuild before printing.",
        )
    checks = inspection.inspect(dest, nominal, printed)
    if "rollout" in report:
        _validate_rollout(report["rollout"])
        comparable_report = {k: v for k, v in report.items() if k != "rollout"}
    else:
        comparable_report = report
    require(
        set(report["sha256"]) == set(expected_files)
        and comparable_report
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


def handoff(folder, launch, as_json=False):
    dest, report, *_ = validate(folder)
    path = dest / "print.3mf"
    if as_json:
        print(
            json.dumps(
                core.public_cli(
                    {
                        "project": folder.name,
                        "directory": dest,
                        "file": path,
                        "profile": report.get("profile"),
                        "opened": bool(launch),
                    }
                ),
                indent=2,
            )
        )
    else:
        print((dest / "print.md").read_text(encoding="utf8"))
        print(core.public_path(path))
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
