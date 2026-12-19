"""Neutral-exchange CAD kernel and mesh compiler adapter registry."""

from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path
from typing import Any

from . import sculta, solidcraft

SLOT_INCUMBENTS = {
    "brep_kernel": "build123d",
    "mesh_compiler": "openscad",
}

_ADAPTER_SPECS: tuple[dict[str, Any], ...] = (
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


def _is_available(adapter_id: str, *, probe: bool = False) -> bool | None:
    if adapter_id == "build123d":
        return True
    if adapter_id == "solidcraft":
        return solidcraft.find_cli() is not None
    if adapter_id == "openscad":
        passive = _openscad_available()
        if passive is None and probe:
            return _probe_openscad()
        return passive
    if adapter_id == "sculta":
        return sculta.find_cli() is not None
    return False


_DETAIL = {
    True: "Detected.",
    False: "Not found.",
    None: "Runs inside WSL; verify with `cad stack rollout status --probe`.",
}


def _descriptor(spec: dict[str, Any], probe: bool) -> dict[str, Any]:
    available = _is_available(spec["id"], probe=probe)
    return {
        "id": spec["id"],
        "name": spec["name"],
        "slot": spec["slot"],
        "role": spec["role"],
        "available": available,
        "detail": _DETAIL[available],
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


def _safe_error(exc: Exception) -> str:
    return solidcraft.sanitize_error(str(exc))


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

        if incumbent_stl is None:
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
        else:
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
                direct_bbox_delta = round(
                    max(
                        abs(a - b)
                        for a, b in zip(
                            candidate_mesh["bbox_mm"], incumbent_mesh["bbox_mm"]
                        )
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


def prove_mesh_compiler(backend_id: str) -> dict[str, Any]:
    """Run a disposable synthetic parity proof for a mesh_compiler adapter."""
    import subprocess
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
            elapsed = res.get("elapsed_ms") if isinstance(res, dict) else None
            if (
                isinstance(elapsed, (int, float))
                and not isinstance(elapsed, bool)
                and math.isfinite(elapsed)
                and elapsed >= 0
            ):
                candidate_ms = round(float(elapsed), 3)
            else:
                candidate_ms = round(max(0.0, (time.perf_counter() - c0) * 1000.0), 3)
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
    "prove_mesh_compiler",
]
