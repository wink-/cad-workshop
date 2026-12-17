"""Thread-safe content-addressed sub-part and revision mesh cache."""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
import os
import re
import tempfile
import threading
import zlib
from collections import OrderedDict
from importlib import metadata
from math import isfinite
from pathlib import Path

from .. import apps, core
from ..parts.catalog import require
from ..review import records

CACHE_SCHEMA_VERSION = "1"
PART_MEMORY_LIMIT = 512
PART_DISK_LIMIT = 256
PART_DISK_BYTES = 32 * 1024 * 1024
REVISION_MEMORY_LIMIT = 64

_SAFE_KEY = re.compile(r"[A-Za-z0-9._-]+")

# Outward-facing triangle winding matching workshop/cabinet/solids.py and workshop/wood/solids.py.
_BOX_FACES = (
    (0, 3, 2),
    (0, 2, 1),
    (4, 5, 6),
    (4, 6, 7),
    (0, 1, 5),
    (0, 5, 4),
    (2, 3, 7),
    (2, 7, 6),
    (0, 4, 7),
    (0, 7, 3),
    (1, 2, 6),
    (1, 6, 5),
)
_BOX_EDGES = (
    (0, 1),
    (1, 2),
    (2, 3),
    (3, 0),
    (4, 5),
    (5, 6),
    (6, 7),
    (7, 4),
    (0, 4),
    (1, 5),
    (2, 6),
    (3, 7),
)


def _package_version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        if name == "cad-workshop":
            pyproject = apps.ROOT / "pyproject.toml"
            if pyproject.is_file():
                version = core.read_toml(pyproject).get("project", {}).get("version")
                if isinstance(version, str) and version:
                    return version
        return "unknown"


def _engine_fingerprint() -> str:
    parts = [
        f"schema={CACHE_SCHEMA_VERSION}",
        *(
            f"{pkg}={_package_version(pkg)}"
            for pkg in ("cad-workshop", "build123d", "cadquery-ocp")
        ),
    ]
    return "|".join(parts)


ENGINE_FINGERPRINT: str = _engine_fingerprint()

_lock = threading.Lock()
_disk_lock = threading.Lock()
_part_cache: OrderedDict[str, dict] = OrderedDict()
_rev_cache: OrderedDict[tuple[str, bool], list] = OrderedDict()
_stats = {
    "part_hits": 0,
    "part_misses": 0,
    "rev_hits": 0,
    "rev_misses": 0,
}


def _round_coord(value: float) -> float:
    out = round(float(value), 6)
    if not isfinite(out):
        raise ValueError(f"Non-finite coordinate: {value!r}")
    return out + 0.0


def _vec3(values: tuple | list, label: str) -> tuple[float, float, float]:
    require(
        isinstance(values, (tuple, list)) and len(values) == 3,
        f"Expected 3 coordinates for {label}",
    )
    x, y, z = float(values[0]), float(values[1]), float(values[2])
    if not (isfinite(x) and isfinite(y) and isfinite(z)):
        raise ValueError(f"Non-finite coordinate in {label}")
    return x, y, z


def _validate_key(key: str) -> str:
    require(
        isinstance(key, str)
        and key not in (".", "..")
        and _SAFE_KEY.fullmatch(key) is not None,
        "Invalid cache key",
    )
    return key


def _copy_local_mesh(mesh: dict) -> dict:
    require(isinstance(mesh, dict), "Expected mesh dictionary")
    points = mesh.get("points")
    faces = mesh.get("faces")
    edges = mesh.get("edges", [])
    require(
        isinstance(points, (list, tuple))
        and isinstance(faces, (list, tuple))
        and isinstance(edges, (list, tuple)),
        "Invalid mesh geometry arrays",
    )
    return {
        "points": [[float(pt[0]), float(pt[1]), float(pt[2])] for pt in points],
        "faces": [[int(idx) for idx in tri] for tri in faces],
        "edges": [[int(idx) for idx in edge] for edge in edges],
    }


def _copy_mesh_item(entry: dict) -> dict:
    require(isinstance(entry, dict), "Expected mesh item dictionary")
    copied: dict = {}
    for key, value in entry.items():
        if key == "points":
            copied[key] = [[float(pt[0]), float(pt[1]), float(pt[2])] for pt in value]
        elif key in ("faces", "edges"):
            copied[key] = [[int(idx) for idx in item] for item in value]
        elif isinstance(value, (str, int, float, bool)) or value is None:
            copied[key] = value
        else:
            copied[key] = copy.deepcopy(value)
    return copied


def _copy_revision_meshes(meshes: list) -> list:
    require(isinstance(meshes, (list, tuple)), "Expected mesh list")
    return [_copy_mesh_item(item) for item in meshes]


def _is_valid_local_mesh(data: object) -> bool:
    if not isinstance(data, dict):
        return False
    points = data.get("points")
    faces = data.get("faces")
    edges = data.get("edges", [])
    if not (
        isinstance(points, list)
        and isinstance(faces, list)
        and isinstance(edges, list)
    ):
        return False
    return (
        all(isinstance(p, list) and len(p) == 3 for p in points)
        and all(isinstance(f, list) and len(f) == 3 for f in faces)
        and all(isinstance(e, list) and len(e) == 2 for e in edges)
    )


def _path_present(path: Path) -> bool:
    return path.exists() or path.is_symlink() or path.is_junction()


def _validate_cache_dirs(cache_dir: Path, *, create: bool) -> Path:
    base = Path(cache_dir)
    if _path_present(base):
        records.regular(base, directory=True)
    elif create:
        base.mkdir(parents=True, exist_ok=True)
        records.regular(base, directory=True)
    parts_dir = base / "parts"
    if _path_present(parts_dir):
        records.regular(parts_dir, directory=True)
    elif create:
        parts_dir.mkdir(exist_ok=True)
        records.regular(parts_dir, directory=True)
    return parts_dir


def _prune_disk_cache(parts_dir: Path, keep: Path) -> None:
    entries: list[tuple[int, int, str, int, Path]] = []
    total_bytes = 0
    for item in parts_dir.iterdir():
        if not item.name.endswith(".json.gz"):
            continue
        if item.is_symlink() or item.is_junction() or not item.is_file():
            continue
        try:
            st = item.stat()
        except OSError:
            continue
        total_bytes += st.st_size
        entries.append((1 if item == keep else 0, st.st_mtime_ns, item.name, st.st_size, item))
    count = len(entries)
    if count <= PART_DISK_LIMIT and total_bytes <= PART_DISK_BYTES:
        return
    entries.sort(key=lambda row: (row[0], row[1], row[2]))
    for _, _, _, size, item in entries:
        if count <= PART_DISK_LIMIT and total_bytes <= PART_DISK_BYTES:
            break
        try:
            item.unlink(missing_ok=True)
        except OSError:
            continue
        count -= 1
        total_bytes -= size


def part_key(kind: str, spec: dict) -> str:
    """Return lowercase sha256 hex key from canonical JSON and ENGINE_FINGERPRINT."""
    require(isinstance(kind, str) and bool(kind), "Expected part kind string")
    require(isinstance(spec, dict), "Expected spec dictionary")
    payload = json.dumps(
        {"engine": ENGINE_FINGERPRINT, "kind": kind, "spec": spec},
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def get_part_mesh(key: str, cache_dir: Path | None = None) -> dict | None:
    """Fetch a deep-copied local [0,0,0] part mesh from memory or disk cache."""
    _validate_key(key)
    parts_dir: Path | None = None
    if cache_dir is not None:
        with _disk_lock:
            parts_dir = _validate_cache_dirs(cache_dir, create=False)

    with _lock:
        cached = _part_cache.get(key)
        if cached is not None:
            _part_cache.move_to_end(key)
            _stats["part_hits"] += 1
            return _copy_local_mesh(cached)

    if parts_dir is not None:
        with _disk_lock:
            parts_dir = _validate_cache_dirs(cache_dir, create=False)
            if _path_present(parts_dir):
                target = parts_dir / f"{key}.json.gz"
                if _path_present(target):
                    records.regular(target, directory=False)
                    try:
                        raw = gzip.decompress(target.read_bytes())
                        data = json.loads(raw.decode("utf-8"))
                        if not _is_valid_local_mesh(data):
                            raise ValueError("Corrupted cached mesh")
                        normalized = _copy_local_mesh(data)
                    except (
                        OSError,
                        EOFError,
                        zlib.error,
                        json.JSONDecodeError,
                        UnicodeDecodeError,
                        TypeError,
                        ValueError,
                    ):
                        try:
                            target.unlink(missing_ok=True)
                        except OSError:
                            pass
                        with _lock:
                            _stats["part_misses"] += 1
                        return None

                    try:
                        os.utime(target, None)
                    except OSError:
                        pass
                    with _lock:
                        _part_cache[key] = normalized
                        _part_cache.move_to_end(key)
                        while len(_part_cache) > PART_MEMORY_LIMIT:
                            _part_cache.popitem(last=False)
                        _stats["part_hits"] += 1
                    return _copy_local_mesh(normalized)

    with _lock:
        _stats["part_misses"] += 1
    return None


def put_part_mesh(key: str, local_mesh: dict, cache_dir: Path | None = None) -> None:
    """Store a local [0,0,0] part mesh in the LRU cache and optionally persist to disk."""
    _validate_key(key)
    normalized = _copy_local_mesh(local_mesh)

    with _lock:
        _part_cache[key] = normalized
        _part_cache.move_to_end(key)
        while len(_part_cache) > PART_MEMORY_LIMIT:
            _part_cache.popitem(last=False)

    if cache_dir is not None:
        with _disk_lock:
            parts_dir = _validate_cache_dirs(cache_dir, create=True)
            target = parts_dir / f"{key}.json.gz"
            if _path_present(target):
                records.regular(target, directory=False)
                try:
                    os.utime(target, None)
                except OSError:
                    pass
                _prune_disk_cache(parts_dir, target)
                return
            payload = gzip.compress(
                json.dumps(normalized, separators=(",", ":"), allow_nan=False).encode("utf-8"),
                compresslevel=1,
            )
            tmp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    dir=parts_dir,
                    prefix=f".{key}.",
                    suffix=".tmp",
                    delete=False,
                ) as handle:
                    tmp_path = Path(handle.name)
                    handle.write(payload)
                records.regular(tmp_path, directory=False)
                os.replace(tmp_path, target)
                tmp_path = None
            except OSError:
                pass
            finally:
                if tmp_path is not None:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
            _prune_disk_cache(parts_dir, target)


def translate_mesh(local_mesh: dict, origin: tuple | list, **meta) -> dict:
    """Return a fresh mesh translated by origin with copied geometry and merged metadata."""
    ox, oy, oz = _vec3(origin, "origin")
    points = [
        [
            _round_coord(float(pt[0]) + ox),
            _round_coord(float(pt[1]) + oy),
            _round_coord(float(pt[2]) + oz),
        ]
        for pt in local_mesh["points"]
    ]
    result = {
        "points": points,
        "faces": [[int(idx) for idx in tri] for tri in local_mesh["faces"]],
        "edges": [[int(idx) for idx in edge] for edge in local_mesh.get("edges", ())],
    }
    for key, value in meta.items():
        if key not in ("points", "faces", "edges"):
            result[key] = (
                value
                if isinstance(value, (str, int, float, bool)) or value is None
                else copy.deepcopy(value)
            )
    return result


def analytical_box_mesh(size: tuple | list, origin: tuple | list, **meta) -> dict:
    """Build a pure-Python 8-vertex, 12-triangle, 12-edge box mesh at [origin, origin + size]."""
    sx, sy, sz = _vec3(size, "size")
    x0, y0, z0 = _vec3(origin, "origin")
    rx0, ry0, rz0 = _round_coord(x0), _round_coord(y0), _round_coord(z0)
    rx1, ry1, rz1 = _round_coord(x0 + sx), _round_coord(y0 + sy), _round_coord(z0 + sz)
    result = {
        "points": [
            [rx0, ry0, rz0],
            [rx1, ry0, rz0],
            [rx1, ry1, rz0],
            [rx0, ry1, rz0],
            [rx0, ry0, rz1],
            [rx1, ry0, rz1],
            [rx1, ry1, rz1],
            [rx0, ry1, rz1],
        ],
        "faces": [list(tri) for tri in _BOX_FACES],
        "edges": [list(edge) for edge in _BOX_EDGES],
    }
    for key, value in meta.items():
        if key not in ("points", "faces", "edges"):
            result[key] = (
                value
                if isinstance(value, (str, int, float, bool)) or value is None
                else copy.deepcopy(value)
            )
    return result


def get_revision_mesh(digest: str, framing: bool = False) -> list | None:
    """Fetch a deep-copied revision mesh list from the in-memory LRU cache."""
    cache_key = (str(digest), bool(framing))
    with _lock:
        cached = _rev_cache.get(cache_key)
        if cached is not None:
            _rev_cache.move_to_end(cache_key)
            _stats["rev_hits"] += 1
            snapshot = cached
        else:
            _stats["rev_misses"] += 1
            return None
    return _copy_revision_meshes(snapshot)


def put_revision_mesh(digest: str, framing: bool, meshes: list) -> None:
    """Store a revision mesh list in the thread-safe 64-entry LRU cache."""
    cache_key = (str(digest), bool(framing))
    stored = _copy_revision_meshes(meshes)
    with _lock:
        _rev_cache[cache_key] = stored
        _rev_cache.move_to_end(cache_key)
        while len(_rev_cache) > REVISION_MEMORY_LIMIT:
            _rev_cache.popitem(last=False)


def stats() -> dict:
    """Return cache hit/miss counters and current in-memory entry counts."""
    with _lock:
        part_hits = _stats["part_hits"]
        part_misses = _stats["part_misses"]
        rev_hits = _stats["rev_hits"]
        rev_misses = _stats["rev_misses"]
        return {
            "hits": part_hits + rev_hits,
            "misses": part_misses + rev_misses,
            "part_hits": part_hits,
            "part_misses": part_misses,
            "rev_hits": rev_hits,
            "rev_misses": rev_misses,
            "part_entries": len(_part_cache),
            "rev_entries": len(_rev_cache),
        }


def clear() -> None:
    """Clear all in-memory cache entries and reset hit/miss counters."""
    with _lock:
        _part_cache.clear()
        _rev_cache.clear()
        for key in _stats:
            _stats[key] = 0
