"""Workspace-local immutable CAD drafts, with one atomic pointer per draft."""

import hashlib
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..core import valid_name
from ..parts.catalog import require
from ..review.records import regular


def encode(obj):
    return json.dumps(
        obj, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf8")


def directory(path, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    return regular(path, True)


def storage(home, create=False):
    cad = directory(regular(home, True) / ".cad", create)
    return directory(cad / "zen", create)


def stamp(home):
    try:
        info = regular(storage(home) / ".signal").stat()
        return (info.st_mtime_ns, info.st_ino)
    except (ValueError, OSError):
        return None


def folder(home, name, create=False):
    require(type(name) is str, "Supply a draft name.")
    valid_name(name)
    return directory(storage(home, create) / name, create)


def atomic(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def lock(path):
    marker = path / ".busy"
    try:
        marker.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise ValueError("Draft busy. Wait for the active edit and reload.") from exc
    try:
        yield
    finally:
        marker.rmdir()


def read(path):
    require(regular(path).stat().st_size <= 2000000, "Oversized draft.")
    return json.loads(path.read_bytes())


def revision(path, digest):
    require(
        isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest),
        "Choose a draft digest.",
    )
    item = read(path / (digest + ".json"))
    require(
        hashlib.sha256(encode(item)).hexdigest() == digest
        and item["name"] == path.name,
        "Draft record changed.",
    )
    return item


def head(path, expected=None):
    state = read(path / "head.json")
    if expected is not None:
        require(expected == state["digest"], "Stale draft. Reload before editing.")
    return state, revision(path, state["digest"])


def publish(path, state):
    atomic(path / "head.json", encode(state))
    atomic(path.parent / ".signal", os.urandom(16))


def save(path, item, previous, action):
    item["parent"] = previous
    item["change"] = action
    body = encode(item)
    require(len(body) <= 2000000, "Draft too large.")
    digest = hashlib.sha256(body).hexdigest()
    atomic(path / (digest + ".json"), body)
    state = dict(digest=digest, position=0.5, prepared=False)
    publish(path, state)
    return state


def listing(home):
    try:
        base = storage(home)
    except (ValueError, OSError):
        return []
    result = []
    for path in base.iterdir():
        try:
            valid_name(path.name)
            regular(path, True)
            h = read(path / "head.json")
            result.append(
                (
                    regular(path / "head.json").stat().st_mtime_ns,
                    dict(name=path.name, **h),
                )
            )
        except (ValueError, OSError, TypeError):
            continue
    return [entry for _, entry in sorted(result, key=lambda pair: -pair[0])]
