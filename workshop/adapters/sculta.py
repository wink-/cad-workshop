"""Passive discovery and bounded pipe compiler adapter for Sculta 3D."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from struct import unpack_from
from tempfile import TemporaryDirectory
from typing import Any

from .solidcraft import sanitize_error
from ..review.records import regular

ENV_CLI = "CAD_WORKSHOP_SCULTA_CLI"
MAX_SOURCE_BYTES = 128 * 1024
DEFAULT_TIMEOUT_S = 60

_UNSAFE_DIRECTIVE = re.compile(r"\b(?:import|include|read)\s*\(", re.IGNORECASE)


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


def compile_pipe(
    source: bytes, out_stl: Path, *, timeout_s: int = DEFAULT_TIMEOUT_S
) -> dict[str, Any]:
    """Compile bounded Sculta pipe source into a verified binary STL file."""
    if not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool) or not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be a positive finite number.")

    validate_source(source)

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

    target = Path(out_stl)
    target.parent.mkdir(parents=True, exist_ok=True)

    start = time.perf_counter()
    with TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        src_path = tmp_dir / "input.sculta"
        staged_stl = tmp_dir / "output.stl"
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
            str(staged_stl),
            str(src_path),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=int(timeout_s),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"Sculta compilation timed out after {int(timeout_s)}s.") from exc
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

        if not _is_regular_file(staged_stl):
            raise RuntimeError("Sculta did not produce an output STL file.")

        triangles = validate_binary_stl(staged_stl)
        shutil.copyfile(staged_stl, target)

    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
    return {
        "backend": "sculta",
        "elapsed_ms": elapsed_ms,
        "triangles": triangles,
        "file": target.name,
    }


__all__ = [
    "DEFAULT_TIMEOUT_S",
    "ENV_CLI",
    "MAX_SOURCE_BYTES",
    "compile_pipe",
    "find_cli",
    "validate_binary_stl",
    "validate_source",
]
