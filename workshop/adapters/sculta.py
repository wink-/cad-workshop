"""Passive discovery and bounded pipe compiler adapter for Sculta 3D."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from struct import unpack_from
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from .solidcraft import sanitize_error
from ..review.records import regular

ENV_CLI = "CAD_WORKSHOP_SCULTA_CLI"
MAX_SOURCE_BYTES = 128 * 1024
DEFAULT_TIMEOUT_S = 60
SUPPORTED_EXTENSIONS = (".stl", ".step", ".stp", ".3mf")

SYNTHETIC_PLATE_NAME = "synthetic_plate_m4"
SYNTHETIC_PLATE_BBOX_MM = (94.0, 50.0, 5.0)
SYNTHETIC_PLATE_VOLUME_MM3 = 94.0 * 50.0 * 5.0 - 4.0 * (math.pi * 2.25**2 * 5.0)
SYNTHETIC_PLATE_SCAD = """\
$fn = 64;
part = "plate";
if (part == "plate") {
    difference() {
        translate([-47, -25, 0]) cube([94, 50, 5]);
        translate([-39, -17, -1]) cylinder(h = 7, r = 2.25);
        translate([ 39, -17, -1]) cylinder(h = 7, r = 2.25);
        translate([-39,  17, -1]) cylinder(h = 7, r = 2.25);
        translate([ 39,  17, -1]) cylinder(h = 7, r = 2.25);
    }
}
"""
SYNTHETIC_PLATE_PIPE = """\
plate = box(94, 50, 5, z0=0)
  | cut(cyl(2.25, 7, segs=64, z0=-1, at=(-39, -17, 0)))
  | cut(cyl(2.25, 7, segs=64, z0=-1, at=(39, -17, 0)))
  | cut(cyl(2.25, 7, segs=64, z0=-1, at=(-39, 17, 0)))
  | cut(cyl(2.25, 7, segs=64, z0=-1, at=(39, 17, 0)))
"""

_UNSAFE_DIRECTIVE = re.compile(r"\b(?:import|include|read)\s*\(", re.IGNORECASE)
_STL_DTYPE = np.dtype([
    ("normal", "<f4", (3,)),
    ("verts", "<f4", (3, 3)),
    ("attr", "<u2"),
])
_QUANTIZE_SCALE = 100_000.0  # 1e-5 mm


def _is_regular_file(path: Path) -> bool:
    try:
        regular(path)
        return True
    except (OSError, ValueError):
        return False


def find_cli() -> Path | None:
    """Passively locate a regular, non-symlink sculta binary or sculta.mjs script."""
    env_override = os.environ.get(ENV_CLI, "").strip()
    if env_override:
        candidate = Path(env_override)
        return candidate if _is_regular_file(candidate) else None

    found = shutil.which("sculta")
    if found:
        candidate = Path(found)
        if _is_regular_file(candidate):
            return candidate

    try:
        npx_root = Path.home() / "AppData" / "Local" / "npm-cache" / "_npx"
        if npx_root.is_dir() and not npx_root.is_symlink():
            for child in sorted(npx_root.iterdir()):
                if not child.is_dir() or child.is_symlink():
                    continue
                script = child / "node_modules" / "sculta-3d" / "bin" / "sculta.mjs"
                if _is_regular_file(script):
                    return script
    except OSError:
        pass
    return None


def validate_source(source: bytes) -> str:
    """Validate bounded UTF-8 Sculta pipe source without unsafe file directives."""
    if not isinstance(source, (bytes, bytearray)):
        raise ValueError("Sculta source must be bytes.")
    raw = bytes(source)
    if len(raw) == 0:
        raise ValueError("Sculta source must not be empty.")
    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError(f"Sculta source exceeds {MAX_SOURCE_BYTES} bytes.")
    if b"\x00" in raw:
        raise ValueError("Sculta source must not contain NUL bytes.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Sculta source must be valid UTF-8.") from exc
    match = _UNSAFE_DIRECTIVE.search(text)
    if match:
        raise ValueError(
            f"Sculta source contains forbidden directive '{match.group(0).strip()}'."
        )
    return text


def validate_binary_stl(path: Path) -> int:
    """Validate a binary STL header and exact byte length; return triangle count."""
    raw = Path(path).read_bytes()
    if len(raw) < 84:
        raise ValueError("Sculta output STL is truncated (fewer than 84 bytes).")
    tri_count = unpack_from("<I", raw, 80)[0]
    expected = 84 + 50 * tri_count
    if tri_count == 0 or len(raw) != expected:
        raise ValueError("Sculta output STL has an invalid header or triangle count.")
    return int(tri_count)


def inspect_stl_bytes(raw: bytes) -> dict[str, Any]:
    """Inspect binary STL bytes with vectorized NumPy half-edge watertightness checks."""
    if not isinstance(raw, (bytes, bytearray)):
        raise ValueError("STL payload must be bytes.")
    data = bytes(raw)
    size = len(data)
    if size < 84:
        raise ValueError("Sculta output STL is truncated (fewer than 84 bytes).")
    tri_count = unpack_from("<I", data, 80)[0]
    expected = 84 + 50 * tri_count
    if tri_count == 0 or size != expected:
        raise ValueError("Sculta output STL has an invalid header or triangle count.")

    tris = np.frombuffer(data, dtype=_STL_DTYPE, offset=84, count=tri_count)["verts"].astype(
        np.float64
    )
    if not np.isfinite(tris).all():
        raise ValueError("Sculta output STL contains non-finite vertex coordinates.")

    pts = tris.reshape(-1, 3)
    bmin = pts.min(axis=0)
    bmax = pts.max(axis=0)
    bbox_mm = [round(float(bmax[i] - bmin[i]), 6) for i in range(3)]

    v0, v1, v2 = tris[:, 0, :], tris[:, 1, :], tris[:, 2, :]
    signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
    volume_mm3 = round(abs(signed_vol), 6)

    q = np.rint(tris * _QUANTIZE_SCALE).astype(np.int64)
    a = np.concatenate((q[:, 0], q[:, 1], q[:, 2]), axis=0)
    b = np.concatenate((q[:, 1], q[:, 2], q[:, 0]), axis=0)
    a_lt_b = (
        (a[:, 0] < b[:, 0])
        | ((a[:, 0] == b[:, 0]) & (a[:, 1] < b[:, 1]))
        | ((a[:, 0] == b[:, 0]) & (a[:, 1] == b[:, 1]) & (a[:, 2] < b[:, 2]))
    )
    ab = np.concatenate((a, b), axis=1)
    ba = np.concatenate((b, a), axis=1)
    undirected = np.ascontiguousarray(np.where(a_lt_b[:, None], ab, ba))
    edge_keys = undirected.view(np.dtype((np.void, undirected.dtype.itemsize * 6))).ravel()

    _, inv, counts = np.unique(edge_keys, return_inverse=True, return_counts=True)
    directions = np.where(a_lt_b, 1.0, -1.0)
    dir_sum = np.bincount(inv, weights=directions)
    open_edges = int(np.sum(counts == 1))
    non_manifold_edges = int(np.sum((counts > 2) | ((counts == 2) & (dir_sum != 0.0))))
    watertight = (
        open_edges == 0
        and non_manifold_edges == 0
        and tri_count >= 4
        and volume_mm3 > 0.0
    )

    return {
        "triangles": int(tri_count),
        "bytes": size,
        "bbox_mm": bbox_mm,
        "volume_mm3": volume_mm3,
        "open_edges": open_edges,
        "non_manifold_edges": non_manifold_edges,
        "watertight": watertight,
    }


def _fmt_num(value: float) -> str:
    rounded = round(float(value), 6)
    if rounded == 0.0:
        return "0"
    return f"{rounded:.6f}".rstrip("0").rstrip(".")


def layout_to_pipe(layout: Any, *, segs: int = 64) -> str:
    """Translate a CAD Workshop Layout (plate, spacer, flange) into Sculta-Pipe source."""
    if not isinstance(segs, int) or isinstance(segs, bool) or segs < 8:
        raise ValueError("segs must be an integer >= 8.")
    if layout.polygon:
        raise ValueError(
            f"Sculta adapter does not yet support polygon part '{layout.part}'."
        )

    height = float(layout.height)
    if layout.part == "plate":
        lines = [
            f"plate = box({_fmt_num(layout.width)}, {_fmt_num(layout.depth)}, {_fmt_num(height)}, z0=0)"
        ]
        corner = float(layout.dims.get("corner_mm", 0.0) or 0.0)
        if corner > 0.0:
            corner_segs = max(8, segs // 4)
            lines.append(f"  | bevel(vertical, {_fmt_num(corner)}, segs={corner_segs})")
    elif layout.part in ("spacer", "flange"):
        radius = float(layout.width) / 2.0
        lines = [
            f"{layout.part} = cyl({_fmt_num(radius)}, {_fmt_num(height)}, segs={segs}, z0=0)"
        ]
    else:
        raise ValueError(f"Sculta adapter does not support part '{layout.part}'.")

    cut_h = height + 2.0
    for hole in layout.holes:
        radius = float(hole.diameter) / 2.0
        lines.append(
            f"  | cut(cyl({_fmt_num(radius)}, {_fmt_num(cut_h)}, segs={segs}, "
            f"z0=-1, at=({_fmt_num(hole.x)}, {_fmt_num(hole.y)}, 0)))"
        )
    return "\n".join(lines) + "\n"


def _validate_step_file(path: Path) -> None:
    raw = Path(path).read_bytes()
    if not raw:
        raise ValueError("Sculta output STEP file is empty.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Sculta output STEP file is not valid UTF-8.") from exc
    if "ISO-10303-21;" not in text or "END-ISO-10303-21;" not in text:
        raise ValueError("Sculta output STEP file is missing ISO-10303-21 markers.")


def _validate_3mf_file(path: Path) -> None:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "3D/3dmodel.model" not in zf.namelist():
                raise ValueError("Sculta output 3MF is missing 3D/3dmodel.model.")
            if zf.getinfo("3D/3dmodel.model").file_size <= 0:
                raise ValueError("Sculta output 3MF has an empty 3D/3dmodel.model.")
    except zipfile.BadZipFile as exc:
        raise ValueError("Sculta output 3MF is not a valid ZIP archive.") from exc


def export_pipe(
    source: bytes, out_path: Path, *, timeout_s: int = DEFAULT_TIMEOUT_S
) -> dict[str, Any]:
    """Compile bounded Sculta pipe source into a verified STL, STEP, or 3MF file."""
    if (
        not isinstance(timeout_s, (int, float))
        or isinstance(timeout_s, bool)
        or not math.isfinite(timeout_s)
        or timeout_s <= 0
    ):
        raise ValueError("timeout_s must be a positive finite number.")

    validate_source(source)

    target = Path(out_path)
    ext = target.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"Unsupported Sculta export format '{ext or '<none>'}'. "
            f"Expected one of: {', '.join(SUPPORTED_EXTENSIONS)}."
        )

    cli = find_cli()
    if cli is None:
        raise RuntimeError("Sculta CLI is not available.")

    if cli.suffix.lower() == ".mjs":
        node = shutil.which("node")
        if not node or not _is_regular_file(Path(node)):
            raise RuntimeError("Node.js runtime is required to execute Sculta.")
        base_cmd = [node, str(cli)]
    else:
        base_cmd = [str(cli)]

    target.parent.mkdir(parents=True, exist_ok=True)

    start = time.perf_counter()
    triangles: int | None = None
    with TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        src_path = tmp_dir / "input.sculta"
        staged_out = tmp_dir / f"output{ext}"
        src_path.write_bytes(bytes(source))

        cmd = [
            *base_cmd,
            "eval",
            "--dialect",
            "pipe",
            "--unit",
            "mm",
            "--strict",
            "--out",
            str(staged_out),
            str(src_path),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=float(timeout_s),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Sculta compilation timed out after {int(timeout_s)}s."
            ) from exc
        except OSError as exc:
            raise RuntimeError(
                f"Sculta could not start: {sanitize_error(str(exc))}"
            ) from exc

        if proc.returncode != 0:
            detail = sanitize_error(proc.stderr or proc.stdout)
            suffix = f": {detail}" if detail else ""
            raise RuntimeError(
                f"Sculta compilation failed with exit code {proc.returncode}{suffix}"
            )

        if not _is_regular_file(staged_out):
            raise RuntimeError(f"Sculta did not produce an output {ext} file.")

        if ext == ".stl":
            triangles = validate_binary_stl(staged_out)
        elif ext in (".step", ".stp"):
            _validate_step_file(staged_out)
        elif ext == ".3mf":
            _validate_3mf_file(staged_out)

        size_bytes = staged_out.stat().st_size
        shutil.copyfile(staged_out, target)

    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
    result: dict[str, Any] = {
        "backend": "sculta",
        "elapsed_ms": elapsed_ms,
        "format": ext.lstrip("."),
        "bytes": int(size_bytes),
        "file": target.name,
    }
    if triangles is not None:
        result["triangles"] = triangles
    return result


def compile_pipe(
    source: bytes, out_stl: Path, *, timeout_s: int = DEFAULT_TIMEOUT_S
) -> dict[str, Any]:
    """Compile bounded Sculta pipe source into a verified binary STL file."""
    target = Path(out_stl)
    if target.suffix.lower() != ".stl":
        raise ValueError("compile_pipe requires a '.stl' output path.")
    res = export_pipe(source, target, timeout_s=timeout_s)
    return {
        "backend": res["backend"],
        "elapsed_ms": res["elapsed_ms"],
        "triangles": res["triangles"],
        "file": res["file"],
    }


__all__ = [
    "DEFAULT_TIMEOUT_S",
    "ENV_CLI",
    "MAX_SOURCE_BYTES",
    "SUPPORTED_EXTENSIONS",
    "SYNTHETIC_PLATE_BBOX_MM",
    "SYNTHETIC_PLATE_NAME",
    "SYNTHETIC_PLATE_PIPE",
    "SYNTHETIC_PLATE_SCAD",
    "SYNTHETIC_PLATE_VOLUME_MM3",
    "compile_pipe",
    "export_pipe",
    "find_cli",
    "inspect_stl_bytes",
    "layout_to_pipe",
    "validate_binary_stl",
    "validate_source",
]
