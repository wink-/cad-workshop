"""Part, assembly and mesh compiler adapter registry."""

from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import _common, sculta, solidcraft

SLOT_INCUMBENTS = {
    "assembly": "solidcraft",
    "brep_kernel": "build123d",
    "mesh_compiler": "openscad",
}

_ADAPTER_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "solidcraft",
        "name": "SolidCraft CLI",
        "slot": "assembly",
        "role": "incumbent",
        "description": "Native assemblies, joints, interference checks and motion studies.",
    },
    {
        "id": "build123d",
        "name": "build123d",
        "slot": "brep_kernel",
        "role": "incumbent",
        "description": "Default OpenCascade/build123d parametric B-Rep kernel.",
    },
    {
        "id": "solidcraft",
        "name": "SolidCraft CLI",
        "slot": "brep_kernel",
        "role": "candidate",
        "description": "Optional headless SolidCraft CLI neutral-exchange B-Rep kernel.",
    },
    {
        "id": "openscad",
        "name": "OpenSCAD",
        "slot": "mesh_compiler",
        "role": "incumbent",
        "description": "Default sandboxed OpenSCAD CSG mesh compiler.",
    },
    {
        "id": "sculta",
        "name": "Sculta 3D",
        "slot": "mesh_compiler",
        "role": "candidate",
        "description": "Optional headless Sculta WASM polyhedral mesh compiler.",
    },
)

_PART_FILES = ["model.step", "print.3mf", "print.stl"]


def _openscad_available() -> bool | None:
    """Passive OpenSCAD check. ``None`` means it runs inside WSL and needs a probe."""
    from ..stack import _openscad_bundle_exists

    if _openscad_bundle_exists():
        return True
    if sys.platform == "win32":
        system_root = os.environ.get("SystemRoot")
        if system_root and (Path(system_root) / "System32" / "wsl.exe").is_file():
            return None
    return False


def _probe_openscad() -> bool:
    from ..app import scad_runtime

    return bool(scad_runtime.status().get("ready"))


def _cli_status(spec: dict[str, Any], probe: bool) -> tuple[bool, str]:
    is_sculta = spec["id"] == "sculta"
    if spec["slot"] == "assembly":
        cli = solidcraft.find_assembly_cli()
    else:
        cli = sculta.find_cli() if is_sculta else solidcraft.find_cli()
    if cli is None:
        return False, "Not found."
    if not probe:
        return True, "Detected. Verify the CLI with --probe."
    try:
        command = sculta.cli_command(cli) if is_sculta else [str(cli)]
        result = subprocess.run(
            [*command, "--version"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10, check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "CLI version check timed out."
    except RuntimeError:
        return False, "Sculta requires a local Node.js runtime."
    except OSError:
        return False, "Could not launch the CLI."
    name = "sculta" if is_sculta else "solidcraft-cli"
    match = re.fullmatch(
        rf"{name}\s+v?({_common.SEMVER_RE.pattern})",
        (result.stdout or result.stderr or "").strip(), re.IGNORECASE,
    )
    if result.returncode or not match:
        return False, f"Expected {name} version check failed."
    return True, f"Verified {name} {match[1]}."


_DETAIL = {
    True: "Detected.",
    False: "Not found.",
    None: "Runs inside WSL; verify with `cad stack rollout status --probe`.",
}


def _descriptor(spec: dict[str, Any], probe: bool) -> dict[str, Any]:
    if spec["id"] in {"solidcraft", "sculta"}:
        available, detail = _cli_status(spec, probe)
    else:
        available = True if spec["id"] == "build123d" else _openscad_available()
        if available is None and probe:
            available = _probe_openscad()
        detail = _DETAIL[available]
    return {
        "id": spec["id"],
        "name": spec["name"],
        "slot": spec["slot"],
        "role": spec["role"],
        "available": available,
        "detail": detail,
        "description": spec["description"],
    }


def list_adapters(slot: str | None = None, *, probe: bool = False) -> list[dict[str, Any]]:
    """Return adapter metadata. Passive (no subprocesses) unless ``probe=True``.

    ``available`` is ``True``/``False`` when known passively and ``None`` when the
    tool runs in an isolated runtime (OpenSCAD under WSL) that only a probe can verify.
    """
    return [
        _descriptor(spec, probe)
        for spec in _ADAPTER_SPECS
        if slot is None or spec["slot"] == slot
    ]


def is_candidate(slot: str, backend_id: str) -> bool:
    """Check a saved engine identifier without requiring a current installation."""
    return any(
        spec["slot"] == slot and spec["id"] == backend_id and spec["role"] == "candidate"
        for spec in _ADAPTER_SPECS
    )


def get_adapter(slot: str, backend_id: str) -> dict[str, Any]:
    """Return the passive adapter descriptor for (slot, backend_id) or raise ValueError."""
    for spec in _ADAPTER_SPECS:
        if spec["slot"] == slot and spec["id"] == backend_id:
            return _descriptor(spec, False)
    raise ValueError(f"Unknown adapter '{backend_id}' for slot '{slot}'.")


def export_part_with_adapter(
    backend_id: str, folder: Path, nominal, printable
) -> dict[str, Any]:
    """Export model.step, print.3mf, and print.stl using the named brep_kernel adapter."""
    target = Path(folder)
    if backend_id == "build123d":
        from ..parts import geometry

        start = time.perf_counter()
        geometry.export(target, nominal, printable)
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
        return {
            "backend": "build123d",
            "elapsed_ms": elapsed_ms,
            "files": list(_PART_FILES),
        }
    if backend_id == "solidcraft":
        return solidcraft.export_part(target, nominal, printable)
    raise ValueError(f"Unsupported brep_kernel adapter '{backend_id}'.")


def _safe_error(exc: object) -> str:
    return _common.sanitize_error(exc)


def _step_bbox_and_volume(path: Path) -> tuple[tuple[float, ...], float]:
    from build123d import import_step

    shape = import_step(path)
    box = shape.bounding_box()
    bounds = tuple(float(v) for v in (*box.min, *box.max))
    return bounds, float(shape.volume)


def compare_part_outputs(
    incumbent_dir: Path, candidate_dir: Path, nominal, printable
) -> dict[str, Any]:
    """Independently inspect and compare incumbent vs. candidate part exports."""
    from ..parts import inspection

    inc_dir = Path(incumbent_dir)
    cand_dir = Path(candidate_dir)

    incumbent_checks: dict[str, Any] = {}
    candidate_checks: dict[str, Any] = {}
    errors: list[str] = []

    try:
        incumbent_checks = inspection.inspect(inc_dir, nominal, printable)
    except Exception as exc:
        errors.append(f"incumbent: {_safe_error(exc)}")

    try:
        candidate_checks = inspection.inspect(cand_dir, nominal, printable)
    except Exception as exc:
        errors.append(f"candidate: {_safe_error(exc)}")

    max_bbox_delta_mm: float | None = None
    volume_delta_pct: float | None = None

    inc_step = inc_dir / "model.step"
    cand_step = cand_dir / "model.step"
    if inc_step.is_file() and cand_step.is_file():
        try:
            inc_box, inc_vol = _step_bbox_and_volume(inc_step)
            cand_box, cand_vol = _step_bbox_and_volume(cand_step)
            max_bbox_delta_mm = round(
                max(abs(a - b) for a, b in zip(inc_box, cand_box)), 6
            )
            if math.isfinite(inc_vol) and inc_vol > 0:
                volume_delta_pct = round(abs(cand_vol - inc_vol) / inc_vol * 100.0, 6)
            else:
                volume_delta_pct = 0.0 if cand_vol == inc_vol else None
        except Exception as exc:
            errors.append(f"step_compare: {_safe_error(exc)}")

    if not errors:
        if max_bbox_delta_mm is None or volume_delta_pct is None:
            errors.append("Missing STEP comparison metrics.")
        elif max_bbox_delta_mm > inspection.CAD_EPS:
            errors.append(
                f"STEP bounding-box delta {max_bbox_delta_mm:.6f} mm exceeds {inspection.CAD_EPS} mm."
            )
        elif volume_delta_pct > 0.01:
            errors.append(
                f"STEP volume delta {volume_delta_pct:.6f}% exceeds 0.01%."
            )

    return {
        "passed": not errors,
        "max_bbox_delta_mm": max_bbox_delta_mm,
        "volume_delta_pct": volume_delta_pct,
        "incumbent_checks": incumbent_checks,
        "candidate_checks": candidate_checks,
        "error": "; ".join(errors),
    }


def compare_mesh_outputs(
    incumbent_stl: bytes | None,
    candidate_stl: bytes,
    expected_bbox_mm: tuple[float, float, float],
    expected_volume_mm3: float,
) -> dict[str, Any]:
    """Independently inspect candidate (and optional incumbent) STL bytes."""
    if len(expected_bbox_mm) != 3 or not all(
        type(x) in (int, float) and math.isfinite(x) and x > 0 for x in expected_bbox_mm
    ):
        raise ValueError("Expected three positive finite bounding dimensions.")
    errors: list[str] = []
    candidate_mesh: dict[str, Any] = {}
    incumbent_mesh: dict[str, Any] | None = None
    max_bbox_delta_mm: float | None = None
    volume_delta_pct: float | None = None
    comparison_basis = (
        "incumbent_vs_candidate"
        if incumbent_stl is not None
        else "analytical_vs_candidate"
    )

    try:
        candidate_mesh = sculta.inspect_stl_bytes(candidate_stl)
    except Exception as exc:
        errors.append(f"candidate: {_safe_error(exc)}")

    if candidate_mesh:
        if not candidate_mesh["watertight"]:
            errors.append(
                "Candidate STL is not watertight "
                f"(open_edges={candidate_mesh['open_edges']}, "
                f"non_manifold_edges={candidate_mesh['non_manifold_edges']})."
            )
        if not candidate_mesh["outward"]:
            errors.append("Candidate STL has reversed or zero signed volume.")
        cand_bbox_delta = round(
            max(
                abs(a - b)
                for a, b in zip(candidate_mesh["bbox_mm"], expected_bbox_mm)
            ),
            6,
        )
        cand_vol = candidate_mesh["volume_mm3"]
        if expected_volume_mm3 > 0 and math.isfinite(expected_volume_mm3):
            cand_vol_delta_pct = round(
                abs(cand_vol - expected_volume_mm3) / expected_volume_mm3 * 100.0, 6
            )
        else:
            cand_vol_delta_pct = None
            errors.append("Expected analytical volume must be positive and finite.")

        # Agreement between two engines cannot substitute for the design target.
        max_bbox_delta_mm = cand_bbox_delta
        volume_delta_pct = cand_vol_delta_pct
        if cand_bbox_delta > 0.01:
            errors.append(
                f"Candidate bbox delta {cand_bbox_delta:.6f} mm exceeds 0.01 mm."
            )
        if cand_vol_delta_pct is not None and cand_vol_delta_pct > 0.25:
            errors.append(
                f"Candidate volume delta {cand_vol_delta_pct:.6f}% exceeds 0.25%."
            )
        if incumbent_stl is not None:
            try:
                incumbent_mesh = sculta.inspect_stl_bytes(incumbent_stl)
            except Exception as exc:
                errors.append(f"incumbent: {_safe_error(exc)}")
            if incumbent_mesh is not None:
                if not incumbent_mesh["watertight"]:
                    errors.append(
                        "Incumbent STL is not watertight "
                        f"(open_edges={incumbent_mesh['open_edges']}, "
                        f"non_manifold_edges={incumbent_mesh['non_manifold_edges']})."
                    )
                if not incumbent_mesh["outward"]:
                    errors.append("Incumbent STL has reversed or zero signed volume.")
                direct_bbox_delta = round(
                    max(
                        abs(a - b)
                        for key in ("bbox_mm", "min_mm", "max_mm")
                        for a, b in zip(candidate_mesh[key], incumbent_mesh[key], strict=True)
                    ),
                    6,
                )
                inc_vol = incumbent_mesh["volume_mm3"]
                if inc_vol > 0 and math.isfinite(inc_vol):
                    direct_vol_delta_pct = round(
                        abs(cand_vol - inc_vol) / inc_vol * 100.0, 6
                    )
                else:
                    direct_vol_delta_pct = 0.0 if cand_vol == inc_vol else None
                max_bbox_delta_mm = direct_bbox_delta
                volume_delta_pct = direct_vol_delta_pct
                if direct_bbox_delta > 0.01:
                    errors.append(
                        f"Mesh bbox delta {direct_bbox_delta:.6f} mm exceeds 0.01 mm."
                    )
                if direct_vol_delta_pct is None:
                    errors.append("Missing mesh volume comparison metric.")
                elif direct_vol_delta_pct > 0.05:
                    errors.append(
                        f"Mesh volume delta {direct_vol_delta_pct:.6f}% exceeds 0.05%."
                    )

    return {
        "passed": not errors,
        "max_bbox_delta_mm": max_bbox_delta_mm,
        "volume_delta_pct": volume_delta_pct,
        "candidate_mesh": candidate_mesh,
        "incumbent_mesh": incumbent_mesh,
        "comparison_basis": comparison_basis,
        "error": "; ".join(errors),
    }


def _check_proof_plate(raw: bytes) -> None:
    """Verify the synthetic pattern even if both compilers make the same mistake."""
    from ..parts import catalog, design, inspection

    width, depth, height = sculta.SYNTHETIC_PLATE_BBOX_MM
    layout = design.Layout(
        "plate", {"height_mm": height, "corner_mm": 0}, width, depth,
        tuple(design.Hole(x, y, 4.5) for x in (-39, 39) for y in (-17, 17)),
        catalog.lookup("M4"), 0.1, "normal",
    )
    inspection.mesh(inspection.stl_triangles_from_bytes(raw), layout)


def prove_brep_kernel(backend_id: str) -> dict[str, Any]:
    """Run a disposable synthetic parity proof for a brep_kernel adapter."""
    from tempfile import TemporaryDirectory

    from ..parts import catalog, design

    incumbent_id = SLOT_INCUMBENTS["brep_kernel"]
    if backend_id == incumbent_id or not is_candidate("brep_kernel", backend_id):
        raise ValueError(f"Unsupported brep_kernel adapter '{backend_id}'.")

    case_name = sculta.SYNTHETIC_PLATE_NAME
    printer = catalog.profile(catalog.DEFAULT_PROFILE)
    hw = catalog.lookup("M4")
    plate_data = {
        "name": case_name,
        "kind": "part",
        "units": "mm",
        "part": "plate",
        "hardware": hw.id,
        "fit": "normal",
        "bore_tolerance_mm": 0.1,
        "dimensions": design.defaults(hw)["plate"],
    }
    nominal = design.layout(plate_data, printer)
    printed = nominal.printable(printer)

    with TemporaryDirectory() as tmp:
        inc_dir = Path(tmp) / "incumbent"
        cand_dir = Path(tmp) / "candidate"
        inc_dir.mkdir()
        cand_dir.mkdir()

        i0 = time.perf_counter()
        inc_res = export_part_with_adapter(incumbent_id, inc_dir, nominal, printed)
        inc_ms = _common.elapsed_ms(i0, inc_res)

        cand_ms: float | None = None
        try:
            c0 = time.perf_counter()
            cand_res = export_part_with_adapter(backend_id, cand_dir, nominal, printed)
            cand_ms = _common.elapsed_ms(c0, cand_res)
            cmp_res = compare_part_outputs(inc_dir, cand_dir, nominal, printed)
            err = _safe_error(cmp_res.get("error", ""))
            comparison = {**cmp_res, "error": err}
        except Exception as exc:
            err = _safe_error(exc) or exc.__class__.__name__
            comparison = {
                "passed": False,
                "max_bbox_delta_mm": None,
                "volume_delta_pct": None,
                "error": err,
            }

    return {
        "slot": "brep_kernel",
        "incumbent_id": incumbent_id,
        "backend_id": backend_id,
        "case_name": case_name,
        "incumbent_ms": inc_ms,
        "candidate_ms": cand_ms,
        "passed": bool(comparison.get("passed")),
        "max_bbox_delta_mm": comparison.get("max_bbox_delta_mm"),
        "volume_delta_pct": comparison.get("volume_delta_pct"),
        "comparison_basis": "incumbent_vs_candidate",
        "error": comparison.get("error", ""),
        "comparison": comparison,
    }


def prove_mesh_compiler(backend_id: str) -> dict[str, Any]:
    """Run a disposable synthetic parity proof for a mesh_compiler adapter."""
    from tempfile import TemporaryDirectory

    from ..app import scad_runtime

    if backend_id != "sculta":
        raise ValueError(f"Unsupported mesh_compiler adapter '{backend_id}'.")

    incumbent_stl: bytes | None = None
    incumbent_ms: float | None = None
    candidate_ms: float | None = None

    with TemporaryDirectory() as tmp:
        cand_stl_path = Path(tmp) / "candidate.stl"
        try:
            c0 = time.perf_counter()
            res = sculta.compile_pipe(
                sculta.SYNTHETIC_PLATE_PIPE.encode("utf-8"), cand_stl_path
            )
            candidate_ms = _common.elapsed_ms(c0, res)
            candidate_stl = cand_stl_path.read_bytes()
        except Exception as exc:
            err = _safe_error(exc) or exc.__class__.__name__
            return {
                "slot": "mesh_compiler",
                "incumbent_id": "openscad",
                "backend_id": backend_id,
                "case_name": sculta.SYNTHETIC_PLATE_NAME,
                "incumbent_ms": None,
                "candidate_ms": candidate_ms,
                "passed": False,
                "max_bbox_delta_mm": None,
                "volume_delta_pct": None,
                "candidate_mesh": {},
                "incumbent_mesh": None,
                "comparison_basis": "analytical_vs_candidate",
                "error": err,
            }

    try:
        i0 = time.perf_counter()
        compiled = scad_runtime.compile_parts(
            sculta.SYNTHETIC_PLATE_SCAD.encode("utf-8"), ["plate"]
        )
        incumbent_ms = round(max(0.0, (time.perf_counter() - i0) * 1000.0), 3)
        raw_inc = compiled.get("plate") if isinstance(compiled, dict) else None
        if isinstance(raw_inc, (bytes, bytearray)) and len(raw_inc) > 0:
            incumbent_stl = bytes(raw_inc)
        else:
            incumbent_ms = None
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError):
        incumbent_stl = None
        incumbent_ms = None

    comparison = compare_mesh_outputs(
        incumbent_stl,
        candidate_stl,
        sculta.SYNTHETIC_PLATE_BBOX_MM,
        sculta.SYNTHETIC_PLATE_VOLUME_MM3,
    )
    if comparison["passed"]:
        for role, raw in (("candidate", candidate_stl), ("incumbent", incumbent_stl)):
            if raw is None:
                continue
            try:
                _check_proof_plate(raw)
            except Exception as exc:
                comparison.update(passed=False, error=f"{role} plate: {_safe_error(exc)}")
                break
    return {
        "slot": "mesh_compiler",
        "incumbent_id": "openscad",
        "backend_id": backend_id,
        "case_name": sculta.SYNTHETIC_PLATE_NAME,
        "incumbent_ms": incumbent_ms,
        "candidate_ms": candidate_ms,
        **comparison,
    }


__all__ = [
    "SLOT_INCUMBENTS",
    "compare_mesh_outputs",
    "compare_part_outputs",
    "export_part_with_adapter",
    "get_adapter",
    "list_adapters",
    "prove_brep_kernel",
    "prove_mesh_compiler",
]
