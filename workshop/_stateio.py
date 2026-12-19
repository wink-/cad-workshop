"""Shared regular-file validation, atomic 0600 writes, and strict JSON decoding."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from .review import records


def is_link(path: Path) -> bool:
    """Return True if path is a symlink or Windows junction."""
    return path.is_symlink() or path.is_junction()


def exists_or_link(path: Path) -> bool:
    """Return True if path exists or is a (possibly dangling) symlink/junction."""
    return path.exists() or is_link(path)


def check_existing_regular(path: Path, *, directory: bool = False) -> bool:
    """Validate path as a regular file/dir if it exists or is a link; return whether present."""
    if exists_or_link(path):
        records.regular(path, directory=directory)
        return True
    return False


def ensure_regular_dir(path: Path, *, exist_ok: bool = True) -> Path:
    """Create directory (mode 0700) if absent and verify it is not a link."""
    if not check_existing_regular(path, directory=True):
        path.mkdir(mode=0o700, exist_ok=exist_ok)
    records.regular(path, directory=True)
    return path


def write_atomic_0600(path: Path, data: bytes | str, *, chmod_fn=None) -> None:
    """Atomically write bytes or UTF-8 text to a regular file with mode 0600."""
    target = Path(path)
    payload = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    tmp_path = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
    chmod = os.chmod if chmod_fn is None else chmod_fn
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp_path, flags, 0o600)
    try:
        try:
            view = memoryview(payload)
            written = 0
            while written < len(payload):
                written += os.write(fd, view[written:])
        finally:
            os.close(fd)
        chmod(tmp_path, 0o600)
        check_existing_regular(target, directory=False)
        os.replace(tmp_path, target)
        chmod(target, 0o600)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _no_duplicate_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, val in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON key: {key}")
        obj[key] = val
    return obj


def _reject_constant(token: str) -> None:
    raise ValueError(f"Non-finite JSON constant not permitted: {token}")


def decode_strict_json(raw: str | bytes):
    """Parse JSON rejecting duplicate object keys and NaN/Infinity constants."""
    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    return json.loads(
        text,
        object_pairs_hook=_no_duplicate_pairs,
        parse_constant=_reject_constant,
    )
