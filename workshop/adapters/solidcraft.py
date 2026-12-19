"""Passive discovery and neutral-exchange exporter for SolidCraft CLI."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import string
import subprocess
import time
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import numpy as np

from ..exchange import _CONTENT_TYPES, _RELS, unique_vertices
from ..parts.inspection import triangles_stl
from ..review.records import regular

ENV_CLI = "CAD_WORKSHOP_SOLIDCRAFT_CLI"
DEFAULT_TIMEOUT_S = 60
DEFAULT_CHORD_MM = 0.004
MESH_MODES = ("neutral", "native")
DEFAULT_MESH_MODE = "neutral"
# Native SolidCraft tessellation: planar faces from their boundary, curves to the chord.
_NATIVE_MESH_FLAGS = (
    "--chord",
    str(DEFAULT_CHORD_MM),
    "--flat-faces",
    "compact",
    "--curved-faces",
    "chord",
)
_MAX_ERROR_LEN = 400
_PATH_PATTERN = re.compile(
    r"(?:[A-Za-z]:[\\/][^\s'\";,)]+|/(?:Users|home|workspace|tmp|var|usr|opt)/[^\s'\";,)]+)"
)


def sanitize_error(text: str) -> str:
    """Redact local filesystem paths and bound error message length."""
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    try:
        home_str = str(Path.home())
        if home_str:
            cleaned = cleaned.replace(home_str, "<home>")
    except (OSError, RuntimeError):
        pass
    cleaned = _PATH_PATTERN.sub("<path>", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > _MAX_ERROR_LEN:
        return cleaned[: _MAX_ERROR_LEN - 3] + "..."
    return cleaned


def _is_regular_file(path: Path) -> bool:
    try:
        regular(path)
        return True
    except (OSError, ValueError):
        return False


def _candidate_paths() -> list[Path]:
    paths: list[Path] = []
    if os.name == "nt":
        drives = (
            os.listdrives()
            if hasattr(os, "listdrives")
            else [f"{letter}:\\" for letter in string.ascii_uppercase[2:]]
        )
        for drive in drives:
            paths.append(Path(drive) / "Programs" / "SolidCraft" / "solidcraft-cli.exe")
        program_files = os.environ.get("ProgramFiles")
        if program_files:
            paths.append(Path(program_files) / "SolidCraft" / "solidcraft-cli.exe")
        try:
            paths.append(Path.home() / "Programs" / "SolidCraft" / "solidcraft-cli.exe")
        except (OSError, RuntimeError):
            pass
    paths.append(Path("/usr/local/bin/solidcraft-cli"))
    return paths


def find_cli() -> Path | None:
    """Passively locate a regular, non-symlink solidcraft-cli binary (zero subprocesses)."""
    env_override = os.environ.get(ENV_CLI, "").strip()
    if env_override:
        candidate = Path(env_override)
        return candidate if _is_regular_file(candidate) else None

    found = shutil.which("solidcraft-cli")
    if found:
        candidate = Path(found)
        if _is_regular_file(candidate):
            return candidate

    for candidate in _candidate_paths():
        if _is_regular_file(candidate):
            return candidate
    return None


def _hole_cut_command(hole, height: float) -> dict[str, Any]:
    return {
        "command": "solid.cylinder",
        "params": {
            "radius": float(hole.diameter) / 2.0,
            "height": float(height) + 2.0,
            "base": [float(hole.x), float(hole.y), -1.0],
            "operation": "cut",
            "targets": ["Part"],
        },
    }


def layout_to_commands(layout) -> dict[str, list[dict[str, Any]]]:
    """Translate a workshop.parts.design.Layout into SolidCraft JSON commands."""
    part = layout.part
    w = float(layout.width)
    d = float(layout.depth)
    h = float(layout.height)
    commands: list[dict[str, Any]] = []

    if layout.polygon:
        points = [[float(x), float(y)] for x, y in layout.polygon]
        commands.extend(
            [
                {
                    "command": "sketch.create",
                    "params": {"plane": "XY", "name": "Profile"},
                },
                {
                    "command": "sketch.line",
                    "params": {"points": points, "closed": True},
                },
                {
                    "command": "solid.extrude",
                    "params": {
                        "distance": h,
                        "operation": "new",
                        "body_name": "Part",
                    },
                },
            ]
        )
    elif part in ("spacer", "flange"):
        commands.append(
            {
                "command": "solid.cylinder",
                "params": {
                    "radius": w / 2.0,
                    "height": h,
                    "base": [0.0, 0.0, 0.0],
                    "operation": "new",
                    "body_name": "Part",
                },
            }
        )
    elif part == "plate":
        commands.append(
            {
                "command": "solid.box",
                "params": {
                    "corner": [-w / 2.0, -d / 2.0, 0.0],
                    "length": w,
                    "width": d,
                    "height": h,
                    "operation": "new",
                    "body_name": "Part",
                },
            }
        )
        corner_mm = float(layout.dims.get("corner_mm", 0.0))
        if corner_mm > 0.0:
            commands.append(
                {
                    "command": "solid.fillet",
                    "params": {
                        "edges": [
                            [w / 2.0, d / 2.0, h / 2.0],
                            [-w / 2.0, d / 2.0, h / 2.0],
                            [w / 2.0, -d / 2.0, h / 2.0],
                            [-w / 2.0, -d / 2.0, h / 2.0],
                        ],
                        "radius": corner_mm,
                        "body": "Part",
                    },
                }
            )
    else:
        raise ValueError(
            f"SolidCraft adapter does not support part '{part}'; "
            "use canary fallback or build123d."
        )

    for hole in layout.holes:
        commands.append(_hole_cut_command(hole, h))

    return {"commands": commands}


def write_3mf_from_stl(stl_path: Path, path_3mf: Path) -> None:
    """Read a binary STL and write a clean untransformed mm non-ZIP64 3MF container."""
    triangles = triangles_stl(stl_path)
    if len(triangles) == 0 or not np.isfinite(triangles).all():
        raise ValueError("Empty or nonfinite STL triangles.")

    raw_verts = np.round(triangles.reshape(-1, 3).astype(np.float64), 6)
    vertices, inverse = unique_vertices(raw_verts)
    faces = inverse.reshape(-1, 3).astype(np.int64)
    valid = (
        (faces[:, 0] != faces[:, 1])
        & (faces[:, 1] != faces[:, 2])
        & (faces[:, 2] != faces[:, 0])
    )
    if not valid.all():
        faces = faces[valid]
        if not len(faces):
            raise ValueError("Degenerate STL tessellation.")
        used, remap = np.unique(faces.ravel(), return_inverse=True)
        vertices = vertices[used]
        faces = remap.reshape(-1, 3)

    tris = vertices[faces]
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    cross = np.cross(v1 - v0, v2 - v0)
    signed_vol = float(np.einsum("ij,ij->", v0, cross) / 6.0)
    if signed_vol <= 0.0:
        faces = faces[:, [0, 2, 1]]

    verts_xml = "".join(
        f'<vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>'
        for x, y, z in vertices.tolist()
    )
    faces_xml = "".join(
        f'<triangle v1="{a}" v2="{b}" v3="{c}"/>'
        for a, b, c in faces.tolist()
    )
    model_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'unit="millimeter" xml:lang="en-US">'
        '<resources><object id="1" type="model"><mesh>'
        f"<vertices>{verts_xml}</vertices><triangles>{faces_xml}</triangles>"
        '</mesh></object></resources><build><item objectid="1"/></build></model>'
    ).encode("utf-8")

    with ZipFile(path_3mf, "w", ZIP_DEFLATED, allowZip64=False) as archive:
        archive.writestr(
            ZipInfo("[Content_Types].xml"), _CONTENT_TYPES, compress_type=ZIP_DEFLATED
        )
        archive.writestr(ZipInfo("_rels/.rels"), _RELS, compress_type=ZIP_DEFLATED)
        archive.writestr(
            ZipInfo("3D/3dmodel.model"), model_xml, compress_type=ZIP_DEFLATED
        )


def _run_cli(cmd: list[str], timeout_s: int, label: str) -> None:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"SolidCraft {label} timed out after {timeout_s}s.") from exc
    except OSError as exc:
        raise RuntimeError(
            f"SolidCraft {label} could not start: {sanitize_error(str(exc))}"
        ) from exc

    if proc.returncode != 0:
        detail = sanitize_error(proc.stderr or proc.stdout)
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(
            f"SolidCraft {label} failed with exit code {proc.returncode}{suffix}"
        )


def _tessellate_step(step_path: Path, path_3mf: Path, path_stl: Path) -> None:
    """Mesh an exact STEP with the same neutral OCCT tessellation the incumbent uses."""
    from build123d import import_step

    from ..exchange import write_3mf_and_stl

    shape = import_step(step_path)
    solids = shape.solids()
    if not shape.is_valid or len(solids) != 1:
        raise RuntimeError("SolidCraft STEP must contain one valid solid.")
    write_3mf_and_stl(solids[0], path_3mf, path_stl)


def export_part(
    folder: Path,
    nominal,
    printable,
    *,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    mesh: str = DEFAULT_MESH_MODE,
) -> dict[str, Any]:
    """Export model.step, print.stl, and print.3mf via solidcraft-cli.

    ``mesh="neutral"`` (default) has SolidCraft produce exact STEP B-Rep only and
    meshes it with the shared OCCT tessellator, so print files match the incumbent's
    size and density. ``mesh="native"`` uses SolidCraft's own STL tessellation.
    """
    if not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool) or not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be a positive finite number.")
    if mesh not in MESH_MODES:
        raise ValueError(f"mesh must be one of {', '.join(MESH_MODES)}.")
    if mesh == "neutral":
        return _export_part_neutral(folder, nominal, printable, int(timeout_s))

    nominal_spec = layout_to_commands(nominal)
    printable_spec = layout_to_commands(printable)

    cli = find_cli()
    if cli is None:
        raise RuntimeError("SolidCraft CLI is not available.")

    target = Path(folder)
    target.mkdir(parents=True, exist_ok=True)

    start = time.perf_counter()
    with TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        nom_json = tmp_dir / "nominal.json"
        prt_json = tmp_dir / "printable.json"
        staged_step = tmp_dir / "model.step"
        staged_stl = tmp_dir / "print.stl"
        staged_3mf = tmp_dir / "print.3mf"

        nom_json.write_text(json.dumps(nominal_spec), encoding="utf-8")
        if nominal == printable:
            _run_cli(
                [
                    str(cli),
                    "run",
                    str(nom_json),
                    "--out",
                    str(staged_step),
                    "--out",
                    str(staged_stl),
                    *_NATIVE_MESH_FLAGS,
                    "--quiet",
                ],
                int(timeout_s),
                "STEP/STL export",
            )
            if not staged_step.is_file() or staged_step.stat().st_size == 0:
                raise RuntimeError("SolidCraft STEP export produced no output file.")
            if not staged_stl.is_file() or staged_stl.stat().st_size == 0:
                raise RuntimeError("SolidCraft STL export produced no output file.")
        else:
            prt_json.write_text(json.dumps(printable_spec), encoding="utf-8")

            _run_cli(
                [str(cli), "run", str(nom_json), "--out", str(staged_step), "--quiet"],
                int(timeout_s),
                "STEP export",
            )
            if not staged_step.is_file() or staged_step.stat().st_size == 0:
                raise RuntimeError("SolidCraft STEP export produced no output file.")

            _run_cli(
                [
                    str(cli),
                    "run",
                    str(prt_json),
                    "--out",
                    str(staged_stl),
                    *_NATIVE_MESH_FLAGS,
                    "--quiet",
                ],
                int(timeout_s),
                "STL export",
            )
            if not staged_stl.is_file() or staged_stl.stat().st_size == 0:
                raise RuntimeError("SolidCraft STL export produced no output file.")

        write_3mf_from_stl(staged_stl, staged_3mf)

        for name, src in (
            ("model.step", staged_step),
            ("print.stl", staged_stl),
            ("print.3mf", staged_3mf),
        ):
            shutil.copyfile(src, target / name)

    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
    return {
        "backend": "solidcraft",
        "elapsed_ms": elapsed_ms,
        "mesh": "native",
        "files": ["model.step", "print.3mf", "print.stl"],
    }


def _export_part_neutral(folder: Path, nominal, printable, timeout_s: int) -> dict[str, Any]:
    nominal_spec = layout_to_commands(nominal)
    printable_spec = layout_to_commands(printable)

    cli = find_cli()
    if cli is None:
        raise RuntimeError("SolidCraft CLI is not available.")

    target = Path(folder)
    target.mkdir(parents=True, exist_ok=True)

    start = time.perf_counter()
    with TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        nom_json = tmp_dir / "nominal.json"
        staged_step = tmp_dir / "model.step"
        mesh_step = staged_step
        staged_stl = tmp_dir / "print.stl"
        staged_3mf = tmp_dir / "print.3mf"

        nom_json.write_text(json.dumps(nominal_spec), encoding="utf-8")
        _run_cli(
            [str(cli), "run", str(nom_json), "--out", str(staged_step), "--quiet"],
            timeout_s,
            "STEP export",
        )
        if not staged_step.is_file() or staged_step.stat().st_size == 0:
            raise RuntimeError("SolidCraft STEP export produced no output file.")

        if nominal != printable:
            prt_json = tmp_dir / "printable.json"
            mesh_step = tmp_dir / "printable.step"
            prt_json.write_text(json.dumps(printable_spec), encoding="utf-8")
            _run_cli(
                [str(cli), "run", str(prt_json), "--out", str(mesh_step), "--quiet"],
                timeout_s,
                "printable STEP export",
            )
            if not mesh_step.is_file() or mesh_step.stat().st_size == 0:
                raise RuntimeError("SolidCraft printable STEP export produced no output file.")

        _tessellate_step(mesh_step, staged_3mf, staged_stl)

        for name, src in (
            ("model.step", staged_step),
            ("print.stl", staged_stl),
            ("print.3mf", staged_3mf),
        ):
            shutil.copyfile(src, target / name)

    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
    return {
        "backend": "solidcraft",
        "elapsed_ms": elapsed_ms,
        "mesh": "neutral",
        "files": ["model.step", "print.3mf", "print.stl"],
    }


__all__ = [
    "DEFAULT_TIMEOUT_S",
    "ENV_CLI",
    "MESH_MODES",
    "export_part",
    "find_cli",
    "layout_to_commands",
    "sanitize_error",
    "write_3mf_from_stl",
]
