"""Neutral-exchange CAD kernel and mesh compiler adapter registry."""

from __future__ import annotations

import math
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


def _openscad_available() -> bool:
    from ..stack import _openscad_bundle_exists

    return bool(_openscad_bundle_exists())


def _is_available(adapter_id: str) -> bool:
    if adapter_id == "build123d":
        return True
    if adapter_id == "solidcraft":
        return solidcraft.find_cli() is not None
    if adapter_id == "openscad":
        return _openscad_available()
    if adapter_id == "sculta":
        return sculta.find_cli() is not None
    return False


def list_adapters(slot: str | None = None) -> list[dict[str, Any]]:
    """Return passive metadata for registered adapters without spawning subprocesses."""
    items: list[dict[str, Any]] = []
    for spec in _ADAPTER_SPECS:
        if slot is not None and spec["slot"] != slot:
            continue
        items.append(
            {
                "id": spec["id"],
                "name": spec["name"],
                "slot": spec["slot"],
                "role": spec["role"],
                "available": _is_available(spec["id"]),
                "description": spec["description"],
            }
        )
    return items


def get_adapter(slot: str, backend_id: str) -> dict[str, Any]:
    """Return the passive adapter descriptor for (slot, backend_id) or raise ValueError."""
    for spec in _ADAPTER_SPECS:
        if spec["slot"] == slot and spec["id"] == backend_id:
            return {
                "id": spec["id"],
                "name": spec["name"],
                "slot": spec["slot"],
                "role": spec["role"],
                "available": _is_available(spec["id"]),
                "description": spec["description"],
            }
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


__all__ = [
    "SLOT_INCUMBENTS",
    "compare_part_outputs",
    "export_part_with_adapter",
    "get_adapter",
    "list_adapters",
]
