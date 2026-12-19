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
from tempfile import TemporaryDirectory
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import numpy as np

from ..exchange import _CONTENT_TYPES, _RELS, unique_vertices
from ..parts.inspection import triangles_stl
from ..review.records import regular

ENV_CLI = "CAD_WORKSHOP_SOLIDCRAFT_CLI"
ASSEMBLY_ENV_CLI = "CAD_WORKSHOP_SOLIDCRAFT_ASSEMBLY_CLI"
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
# CLI diagnostics may quote a whole path or leave even spaces unquoted.
# Keep only the diagnostic prefix on such lines, including for UNC and WSL.
_PATH_PATTERN = re.compile(
    r"(?P<home><home>)|[A-Za-z]:[\\/]|\\\\|(?<![\w/])/(?=[^/\s])"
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
    lines = []
    for line in cleaned.splitlines():
        match = _PATH_PATTERN.search(line)
        if match:
            line = line[:match.start()] + (match["home"] or "<path>")
        lines.append(line)
    cleaned = " ".join(lines)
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


def find_assembly_cli() -> Path | None:
    """Use the station's assembly CLI without changing the parts adapter."""
    from ..apps import ROOT

    override = os.environ.get(ASSEMBLY_ENV_CLI, "").strip()
    if override:
        path = Path(override)
        return path if _is_regular_file(path) else None
    if os.environ.get(ENV_CLI, "").strip():
        return find_cli()
    directory = ROOT / ".cad" / "assembly"
    path = directory / ("solidcraft-cli.exe" if os.name == "nt" else "solidcraft-cli")
    if directory.exists() or directory.is_symlink() or directory.is_junction():
        try:
            regular(directory, True)
            return regular(path)
        except (OSError, ValueError):
            return None
    return find_cli()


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


def _run_cli(cmd: list[str], timeout_s: float, label: str) -> None:
    try:
        proc = subprocess.run(
            [*cmd, "--param-check", "strict"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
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
    timeout_s: float = DEFAULT_TIMEOUT_S,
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
    from ..parts.inspection import inspect

    cli = find_cli()
    if cli is None:
        raise RuntimeError("SolidCraft CLI is not available.")

    target = Path(folder)
    target.mkdir(parents=True, exist_ok=True)
    regular(target, directory=True)
    files = ["model.step", "print.3mf", "print.stl"]
    start = time.perf_counter()
    with TemporaryDirectory(dir=target) as tmp:
        stage = Path(tmp)
        step, tmf, stl = (stage / name for name in files)

        def run(stem, layout, *outputs):
            program = stage / f"{stem}.json"
            program.write_text(json.dumps(layout_to_commands(layout), allow_nan=False), encoding="utf-8")
            command = [str(cli), "run", str(program)]
            for path in outputs:
                command.extend(["--out", str(path)])
            if stl in outputs:
                command.extend(_NATIVE_MESH_FLAGS)
            label = "/".join(p.suffix[1:].upper() for p in outputs)
            _run_cli([*command, "--quiet"], timeout_s, f"{label} export")
            for path in outputs:
                if not _is_regular_file(path) or not path.stat().st_size:
                    raise RuntimeError(f"SolidCraft {label} export produced no output file.")

        # The exact master is always nominal. Only print meshes take the
        # profile correction, including when native tessellation is selected.
        if mesh == "native" and nominal == printable:
            run("nominal", nominal, step, stl)
        else:
            run("nominal", nominal, step)
        if mesh == "native":
            if nominal != printable:
                run("printable", printable, stl)
            write_3mf_from_stl(stl, tmf)
        else:
            mesh_step = step
            if nominal != printable:
                mesh_step = stage / "printable.step"
                run("printable", printable, mesh_step)
            _tessellate_step(mesh_step, tmf, stl)

        # Direct adapter callers also get the same dimensional, bore and
        # topology checks as a Workshop build, before any old file is replaced.
        inspect(stage, nominal, printable)
        _publish_outputs(stage, target, files)

    return {
        "backend": "solidcraft",
        "elapsed_ms": round((time.perf_counter() - start) * 1000.0, 3),
        "mesh": mesh,
        "files": files,
    }


def _publish_outputs(stage: Path, target: Path, files: list[str]) -> None:
    """Replace verified siblings and restore the earlier set on a sharing violation."""
    backup = stage / "previous"
    backup.mkdir()
    for name in files:
        old = target / name
        if old.exists() or old.is_symlink() or old.is_junction():
            regular(old)
            shutil.copy2(old, backup / name)

    published = []
    try:
        for name in files:
            (stage / name).replace(target / name)
            published.append(name)
    except OSError:
        for name in reversed(published):
            if (backup / name).exists():
                (backup / name).replace(target / name)
            else:
                (target / name).unlink(missing_ok=True)
        raise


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
