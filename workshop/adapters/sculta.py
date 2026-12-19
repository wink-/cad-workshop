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
from xml.etree.ElementTree import ParseError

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


def cli_command(cli: Path) -> list[str]:
    """Resolve the same local runtime for a version probe and an actual export."""
    if cli.suffix.lower() != ".mjs":
        return [str(cli)]
    node = shutil.which("node")
    if not node or not _is_regular_file(Path(node)):
        raise RuntimeError("Node.js runtime is required to execute Sculta.")
    return [node, str(cli)]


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
    return _inspect_triangles(tris, size)


def _inspect_triangles(tris: np.ndarray, size: int) -> dict[str, Any]:
    tri_count = len(tris)
    if not tri_count or not np.isfinite(tris).all():
        raise ValueError("Sculta mesh is empty or contains non-finite vertex coordinates.")

    pts = tris.reshape(-1, 3)
    if np.max(np.abs(pts)) >= np.iinfo(np.int64).max / _QUANTIZE_SCALE:
        raise ValueError("Sculta vertex coordinate exceeds the inspection range.")
    bmin = pts.min(axis=0)
    bmax = pts.max(axis=0)
    bbox_mm = [round(float(bmax[i] - bmin[i]), 6) for i in range(3)]

    v0, v1, v2 = tris[:, 0, :], tris[:, 1, :], tris[:, 2, :]
    normals = np.cross(v1 - v0, v2 - v0)
    degenerate = int(np.count_nonzero(np.linalg.norm(normals, axis=1) <= 1e-10))
    signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, normals)) / 6.0)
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
        and degenerate == 0
        and tri_count >= 4
        and volume_mm3 > 0.0
    )

    return {
        "triangles": int(tri_count),
        "bytes": size,
        "bbox_mm": bbox_mm,
        "min_mm": bmin.tolist(),
        "max_mm": bmax.tolist(),
        "outward": signed_vol > 0.0,
        "degenerate_faces": degenerate,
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


DEFAULT_CHORD_MM = 0.004
_MAX_EXTRUSION_HOLES = 32
_MAX_PIPE_ITERATIONS = 8192


def _arc_segments(radius: float, sweep: float, chord_mm: float) -> int:
    """Segments for an inscribed arc whose sagitta stays within chord_mm."""
    if radius <= chord_mm:
        return max(4, int(math.ceil(sweep / (math.pi / 2))))
    step = 2.0 * math.acos(1.0 - chord_mm / radius)
    return max(4, int(math.ceil(sweep / step)))


def _circle_loop(cx: float, cy: float, radius: float, chord_mm: float) -> list[tuple[float, float]]:
    n = max(16, _arc_segments(radius, 2.0 * math.pi, chord_mm))
    return [
        (cx + radius * math.cos(2.0 * math.pi * k / n), cy + radius * math.sin(2.0 * math.pi * k / n))
        for k in range(n)
    ]


def _rounded_rect_loop(w: float, d: float, r: float, chord_mm: float) -> list[tuple[float, float]]:
    a, b = w / 2.0, d / 2.0
    if r <= 0.0:
        return [(-a, -b), (a, -b), (a, b), (-a, b)]
    n = _arc_segments(r, math.pi / 2.0, chord_mm)
    pts: list[tuple[float, float]] = []
    # Counter-clockwise, starting at the bottom-right corner arc.
    for cx, cy, start in ((a - r, -b + r, -math.pi / 2), (a - r, b - r, 0.0), (-a + r, b - r, math.pi / 2), (-a + r, -b + r, math.pi)):
        for k in range(n + 1):
            t = start + (math.pi / 2.0) * k / n
            pts.append((cx + r * math.cos(t), cy + r * math.sin(t)))
    return pts


def _signed_area(loop: list[tuple[float, float]]) -> float:
    return 0.5 * sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(loop, loop[1:] + loop[:1]))


def _loop_text(loop: list[tuple[float, float]]) -> str:
    return "[" + ", ".join(f"({_fmt_num(x)}, {_fmt_num(y)})" for x, y in loop) + "]"


def _flange_sectors(layout: Any, chord_mm: float) -> str:
    """Split a radial pattern between bolts, leaving each rim on one extrusion."""
    center, *bolts = layout.holes
    if center.x or center.y or not all(h.diameter == bolts[0].diameter for h in bolts):
        raise ValueError("Expected a centered flange with equal bolt bores.")
    # Reuse one clockwise rim. Repeating all coordinates can exceed the
    # bounded source size on fine tessellations.
    rim = _circle_loop(0, 0, bolts[0].diameter / 2, chord_mm)
    pitch = math.tau / len(bolts)
    shared = _MAX_PIPE_ITERATIONS // len(rim)

    def bore(i: int) -> str:
        h = bolts[i]
        if i < shared:
            return f"[(x+({_fmt_num(h.x)}),y+({_fmt_num(h.y)})) for (x,y) in _rim]"
        # Sculta counts list iterations across the entire program. Spell
        # out only the excess rims to keep the requested chord unchanged.
        return _loop_text([(x + h.x, y + h.y) for x, y in reversed(rim)])

    def sector(first: int, stop: int) -> str:
        start = (first - 0.5) * pitch
        sweep = (stop - first) * pitch

        def arc(radius: float) -> list[tuple[float, float]]:
            n = max(8, _arc_segments(radius, sweep, chord_mm))
            angles = (start + sweep * i / n for i in range(n + 1))
            return [(radius * math.cos(a), radius * math.sin(a)) for a in angles]

        outer = arc(layout.width / 2) + arc(center.diameter / 2)[::-1]
        loops = ", ".join(bore(i) for i in range(first, stop))
        return f"extrude2d({_loop_text(outer)}, 0, {_fmt_num(layout.height)}, holes=[{loops}])"

    # A radial seam in a gap also works with an odd number of bolts. Cutting
    # each bore separately can trigger approximate booleans under --strict.
    mid = len(bolts) // 2
    return (
        f"_rim = {_loop_text(rim[::-1])}\n"
        f"flange = {sector(0, mid)}\n"
        f"  | add({sector(mid, len(bolts))})\nflange\n"
    )


def layout_to_pipe(layout: Any, *, chord_mm: float = DEFAULT_CHORD_MM) -> str:
    """Extrude a planar layout from Z=0 with chord-controlled through-bores.

    Sculta limits one extrude2d to 32 holes. Larger flanges use two
    adjoining sectors, with the seams halfway between adjacent bolts.
    """
    if (
        not isinstance(chord_mm, (int, float))
        or isinstance(chord_mm, bool)
        or not math.isfinite(chord_mm)
        or not 0.0005 <= chord_mm <= 1.0
    ):
        raise ValueError("chord_mm must be a finite number between 0.0005 and 1.0.")

    height = float(layout.height)
    if layout.part == "flange" and len(layout.holes) > _MAX_EXTRUSION_HOLES:
        return validate_source(_flange_sectors(layout, chord_mm).encode("utf-8"))
    if layout.polygon:
        outer = [(float(x), float(y)) for x, y in layout.polygon]
    elif layout.part == "plate":
        corner = float(layout.dims.get("corner_mm", 0.0) or 0.0)
        outer = _rounded_rect_loop(float(layout.width), float(layout.depth), corner, chord_mm)
    elif layout.part in ("spacer", "flange"):
        outer = _circle_loop(0.0, 0.0, float(layout.width) / 2.0, chord_mm)
    else:
        raise ValueError(f"Sculta adapter does not support part '{layout.part}'.")
    if _signed_area(outer) < 0.0:
        outer.reverse()

    name = re.sub(r"[^a-z0-9_]", "_", str(layout.part).lower()) or "part"
    outline = f"{name} = extrude2d({_loop_text(outer)}, 0, {_fmt_num(height)}, holes="
    loops = []
    for hole in layout.holes:
        loop = _circle_loop(float(hole.x), float(hole.y), float(hole.diameter) / 2.0, chord_mm)
        loops.append(_loop_text(list(reversed(loop))))  # clockwise inner loops
    source = outline + "[" + ", ".join(loops) + f"])\n{name}\n"
    if layout.part == "flange" and len(source) > MAX_SOURCE_BYTES:
        source = _flange_sectors(layout, chord_mm)
    return validate_source(source.encode("utf-8"))


class _StepGeometryError(ValueError):
    """Sculta could not preserve the requested layout in a STEP solid."""


def _step_source(layout: Any, *, grouped: bool = False) -> str:
    """Keep Sculta's analytic face tags for STEP, including plate corners.

    An extrude2d circle is a polygon and reopens with no circular edges.
    Tagged cylinders survive the STEP lift. A different intersection pattern
    can recover lost rims without changing the analytic radii or tolerances.
    """
    w, d, h = map(float, layout.size)
    segments = 64
    if grouped:
        # Dense flanges need well-resolved intersections. On small corner
        # fillets too many nearly coincident vertices can break the union.
        segments = 72 if layout.part == "flange" else 48

    def cylinder(x, y, radius, z, height):
        return (
            f"cyl({radius}, {height}, segs={segments}, z0={z}, "
            f"at=({float(x)}, {float(y)}, 0))"
        )

    if layout.part in ("spacer", "flange"):
        base = cylinder(0, 0, w / 2, 0, h)
    elif layout.part == "plate":
        r = float(layout.dims["corner_mm"])
        base = f"box({w - 2 * r}, {d}, {h}, z0=0)"
        if r:
            base += f"\n  | add(box({w}, {d - 2 * r}, {h}, z0=0))"
            for sx, sy in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
                corner = cylinder(sx * (w / 2 - r), sy * (d / 2 - r), r, 0, h)
                base += f"\n  | add({corner})"
    elif layout.polygon:
        base = f"extrude2d({layout.polygon}, 0, {h})"
    else:
        raise ValueError(f"Sculta adapter does not support part '{layout.part}'.")

    tools = [cylinder(b.x, b.y, b.diameter / 2, -1, h + 2) for b in layout.holes]
    if grouped:
        tools = ["[" + ", ".join(tools) + "]"]
    cuts = (f"  | cut({tool})" for tool in tools)
    return "\n".join([f"part = {base}", *cuts, "part", ""])


def export_layout(
    layout: Any, out_path: Path, *, timeout_s: float = DEFAULT_TIMEOUT_S
) -> dict[str, Any]:
    """Export one checked part. Pass the nominal layout for an exact STEP
    master, or the profile-corrected layout for STL and 3MF print meshes.
    """
    ext = Path(out_path).suffix.lower()
    if ext not in (".stp", ".step"):
        return _export(layout_to_pipe(layout).encode("utf-8"), out_path, timeout_s, layout)

    start = time.perf_counter()
    try:
        result = _export(_step_source(layout).encode(), out_path, timeout_s, layout)
        result["construction"] = "sequential"
    except _StepGeometryError as exc:
        remaining = timeout_s - (time.perf_counter() - start)
        if remaining <= 0:
            raise
        source = _step_source(layout, grouped=True)
        result = _export(source.encode(), out_path, remaining, layout)
        result["construction"] = "grouped"
        result["retry_reason"] = sanitize_error(str(exc))
    result["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 3)
    return result


def _validate_step_file(path: Path, layout: Any) -> dict | None:
    from build123d import import_step

    raw = Path(path).read_bytes()
    if not raw:
        raise ValueError("Sculta output STEP file is empty.")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Sculta output STEP file is not valid UTF-8.") from exc
    if not text.strip().startswith("ISO-10303-21;") or not text.strip().endswith("END-ISO-10303-21;"):
        raise ValueError("Sculta output STEP file is missing ISO-10303-21 markers.")
    if not re.search(r"DATA;\s*#\d+\s*=", text):
        raise ValueError("Sculta output STEP file has no entities.")
    if layout is not None:
        from ..parts.inspection import step

        try:
            return step(path, layout)
        except ValueError as exc:
            raise _StepGeometryError(str(exc)) from exc
    try:
        shape = import_step(path)
        solids = shape.solids()
        valid = shape.is_valid and solids and all(s.volume > 0 for s in solids)
    except Exception:
        raise ValueError("Sculta output STEP could not be reopened.") from None
    if not valid:
        raise ValueError("Sculta output STEP must contain valid solids with positive volume.")
    return None


def _require_closed_mesh(info: dict[str, Any], label: str) -> None:
    if not info["watertight"] or not info["outward"]:
        raise ValueError(f"Sculta output {label} must be watertight with outward winding.")


def _read_3mf_file(path: Path) -> np.ndarray:
    from ..parts.inspection import triangles_3mf

    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "3D/3dmodel.model" not in zf.namelist():
                raise ValueError("Sculta output 3MF is missing 3D/3dmodel.model.")
            if zf.getinfo("3D/3dmodel.model").file_size <= 0:
                raise ValueError("Sculta output 3MF has an empty 3D/3dmodel.model.")
        return triangles_3mf(path)
    except zipfile.BadZipFile as exc:
        raise ValueError("Sculta output 3MF is not a valid ZIP archive.") from exc
    except (KeyError, OverflowError, ParseError, SyntaxError) as exc:
        raise ValueError("Sculta output 3MF contains an invalid model.") from exc


def export_pipe(
    source: bytes, out_path: Path, *, timeout_s: float = DEFAULT_TIMEOUT_S
) -> dict[str, Any]:
    """Compile bounded generic pipe source. Use export_layout to verify part dimensions."""
    return _export(source, out_path, timeout_s, None)


def _export(source: bytes, out_path: Path, timeout_s: float, layout: Any) -> dict[str, Any]:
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

    base_cmd = cli_command(cli)

    target.parent.mkdir(parents=True, exist_ok=True)
    regular(target.parent, directory=True)
    if target.exists() or target.is_symlink() or target.is_junction():
        regular(target)

    start = time.perf_counter()
    triangles: int | None = None
    with TemporaryDirectory(dir=target.parent) as tmp:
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
                encoding="utf-8",
                errors="replace",
                timeout=float(timeout_s),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Sculta compilation timed out after {timeout_s}s."
            ) from exc
        except OSError as exc:
            raise RuntimeError(
                f"Sculta could not start: {sanitize_error(str(exc))}"
            ) from exc

        if proc.returncode != 0:
            detail = sanitize_error(proc.stderr or proc.stdout)
            if layout is not None and ext in (".step", ".stp") and "invariant violation" in detail:
                raise _StepGeometryError(detail)
            suffix = f": {detail}" if detail else ""
            raise RuntimeError(
                f"Sculta compilation failed with exit code {proc.returncode}{suffix}"
            )

        if not _is_regular_file(staged_out):
            raise RuntimeError(f"Sculta did not produce an output {ext} file.")

        checks = None
        if ext in (".step", ".stp"):
            checks = _validate_step_file(staged_out, layout)
        elif ext == ".stl" and layout is None:
            info = inspect_stl_bytes(staged_out.read_bytes())
            _require_closed_mesh(info, "STL")
            triangles = info["triangles"]
        else:
            from ..parts import inspection

            tris = (
                _read_3mf_file(staged_out)
                if ext == ".3mf"
                else inspection.triangles_stl(staged_out)
            )
            if layout is None:
                _require_closed_mesh(_inspect_triangles(tris, staged_out.stat().st_size), "3MF")
            else:
                checks = inspection.mesh(tris, layout)
                triangles = checks["triangles"]

        size_bytes = staged_out.stat().st_size
        staged_out.replace(target)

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
    if checks is not None:
        result["checks"] = checks
    return result


def compile_pipe(
    source: bytes, out_stl: Path, *, timeout_s: float = DEFAULT_TIMEOUT_S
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
    "export_layout",
    "export_pipe",
    "find_cli",
    "inspect_stl_bytes",
    "layout_to_pipe",
    "validate_binary_stl",
    "validate_source",
]
