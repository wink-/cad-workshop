"""Local project, packet, catalog, and arsenal collection & remote write-back helpers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tomllib
from pathlib import Path

from . import cloud_sync as _cs
from . import core
from .arsenal import schema as arsenal_schema
from .arsenal import store as arsenal_store
from .catalog import ledger as catalog_ledger
from .catalog import records as catalog_records

def _valid_src_rel_path(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    if len(parts) < 2 or parts[0] != "src":
        return False
    if not rel_posix.lower().endswith(".toml"):
        return False
    for part in parts[1:]:
        if (
            not part
            or part.startswith(".")
            or part.endswith((" ", "."))
            or not _cs._SRC_PART_RE.fullmatch(part)
            or _cs._WINDOWS_RESERVED_RE.fullmatch(part.split(".")[0])
        ):
            return False
    return True


def is_portable_path(rel_posix: str) -> bool:
    """Strictly allowlist ONLY portable project, packet, and arsenal paths."""
    if not isinstance(rel_posix, str) or not rel_posix or "\\" in rel_posix:
        return False
    parts = rel_posix.split("/")
    if any(not p or p in (".", "..") or p.startswith(".") for p in parts):
        return False
    if rel_posix in ("arsenal/hardware.toml", "arsenal/patterns.toml"):
        return True
    if len(parts) >= 3 and parts[0] == "projects":
        try:
            core.valid_name(parts[1])
        except ValueError:
            return False
        sub = "/".join(parts[2:])
        if sub == "design.toml":
            return True
        if _valid_src_rel_path(sub):
            return True
        if parts[2] == "out":
            if len(parts) == 4 and _cs._PACKET_KEY_RE.fullmatch(parts[3]):
                return True
            if (
                len(parts) == 5
                and _cs._REV_DIR_RE.fullmatch(parts[3])
                and _cs._PACKET_KEY_RE.fullmatch(parts[4])
            ):
                return True
    return False


def _assert_no_secrets_or_host_paths(text: str, label: str) -> None:
    if _cs._HOST_PATH_RE.search(text):
        raise _cs.CloudSyncError(
            f"Refusing to sync local machine path found in {label}."
        )
    if _cs._SECRET_RE.search(text):
        raise _cs.CloudSyncError(
            f"Refusing to sync credential or API key found in {label}."
        )


def _compute_project_hash(design_bytes: bytes, src_files: dict[str, bytes]) -> str:
    payload = {
        "design_toml": _cs._sha256_bytes(design_bytes),
        "src": {k: _cs._sha256_bytes(src_files[k]) for k in sorted(src_files)},
    }
    return _cs._sha256_json(payload)


def _read_regular_bytes(path: Path, *, max_bytes: int, label: str) -> bytes:
    _cs._require(_cs._assert_regular_file(path), f"Expected regular file for {label}.")
    size = path.stat().st_size
    _cs._require(size <= max_bytes, f"{label} exceeds {max_bytes} byte limit.")
    return path.read_bytes()


def _discover_src_toml(project_dir: Path, project_name: str) -> dict[str, bytes]:
    src_dir = project_dir / "src"
    if not _cs._assert_regular_dir(src_dir, required=False):
        return {}
    collected: dict[str, bytes] = {}

    def walk(directory: Path) -> None:
        for entry in sorted(directory.iterdir(), key=lambda p: p.name):
            _cs._assert_not_linked(entry, "project src entry")
            if entry.is_dir():
                if entry.name.startswith(".") or not _cs._SRC_PART_RE.fullmatch(entry.name):
                    continue
                walk(entry)
                continue
            if not entry.is_file() or entry.suffix.lower() != ".toml":
                continue
            rel_sub = entry.relative_to(project_dir).as_posix()
            full_rel = f"projects/{project_name}/{rel_sub}"
            if not is_portable_path(full_rel):
                raise _cs.CloudSyncError(f"Non-portable project source path: {full_rel}")
            raw = _read_regular_bytes(entry, max_bytes=_cs.MAX_SOURCE_BYTES, label=full_rel)
            try:
                text = raw.decode("utf-8-sig")
                tomllib.loads(text)
            except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
                raise _cs.CloudSyncError(f"Invalid TOML in {full_rel}: {exc}") from exc
            _assert_no_secrets_or_host_paths(text, full_rel)
            collected[rel_sub] = raw

    walk(src_dir)
    return collected


def _discover_project_packets(project_dir: Path, project_name: str) -> tuple[str, dict[str, dict]]:
    out_dir = project_dir / "out"
    if not _cs._assert_regular_dir(out_dir, required=False):
        return "", {}

    rev_dirs = sorted(
        entry
        for entry in out_dir.iterdir()
        if not entry.is_symlink()
        and not entry.is_junction()
        and entry.is_dir()
        and _cs._REV_DIR_RE.fullmatch(entry.name)
    )
    if rev_dirs:
        scan_dir = rev_dirs[-1]
        revision = scan_dir.name
    else:
        scan_dir = out_dir
        revision = ""

    packets: dict[str, dict] = {}
    for entry in sorted(scan_dir.iterdir(), key=lambda p: p.name):
        _cs._assert_not_linked(entry, "packet file")
        if not entry.is_file():
            continue
        if not _cs._PACKET_KEY_RE.fullmatch(entry.name):
            continue
        rel_out = entry.relative_to(project_dir).as_posix()
        full_rel = f"projects/{project_name}/{rel_out}"
        if not is_portable_path(full_rel):
            continue
        raw = _read_regular_bytes(entry, max_bytes=_cs.MAX_PACKET_BYTES, label=full_rel)
        content_type = (
            "image/svg+xml"
            if entry.suffix.lower() == ".svg"
            else "model/gltf-binary"
        )
        if content_type == "image/svg+xml":
            try:
                _assert_no_secrets_or_host_paths(raw.decode("utf-8-sig"), full_rel)
            except UnicodeDecodeError as exc:
                raise _cs.CloudSyncError(f"Invalid UTF-8 in {full_rel}") from exc
        packets[entry.name] = {
            "packet_key": entry.name,
            "path": entry,
            "data": raw,
            "sha256": _cs._sha256_bytes(raw),
            "byte_size": len(raw),
            "content_type": content_type,
        }
    return revision, packets


def collect_local_projects(root: Path, *, project_filter: str | None = None) -> dict[str, dict]:
    root = _cs._assert_safe_workspace_root(root)
    if project_filter is not None:
        core.valid_name(project_filter)
    projects_dir = root / "projects"
    if not _cs._assert_regular_dir(projects_dir, required=False):
        return {}

    found: dict[str, dict] = {}
    for entry in sorted(projects_dir.iterdir(), key=lambda p: p.name):
        _cs._assert_not_linked(entry, "project directory")
        if not entry.is_dir():
            continue
        if project_filter is not None and entry.name != project_filter:
            continue
        try:
            core.valid_name(entry.name)
        except ValueError:
            continue
        design_file = entry / "design.toml"
        if not design_file.exists() and not design_file.is_symlink() and not design_file.is_junction():
            continue
        rel = f"projects/{entry.name}/design.toml"
        design_bytes = _read_regular_bytes(design_file, max_bytes=_cs.MAX_SOURCE_BYTES, label=rel)
        try:
            design_text = design_bytes.decode("utf-8-sig")
            parsed = tomllib.loads(design_text)
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise _cs.CloudSyncError(f"Invalid TOML in {rel}: {exc}") from exc
        _cs._require(
            parsed.get("name") == entry.name and parsed.get("kind") in core.TEMPLATES,
            f"{rel} must match project name {entry.name!r} and a supported template kind.",
        )
        _assert_no_secrets_or_host_paths(design_text, rel)
        src_files = _discover_src_toml(entry, entry.name)
        revision, packets = _discover_project_packets(entry, entry.name)
        design_hash = _compute_project_hash(design_bytes, src_files)
        found[entry.name] = {
            "project_name": entry.name,
            "kind": parsed["kind"],
            "revision": revision,
            "design_hash": design_hash,
            "design_toml": design_text,
            "design_bytes": design_bytes,
            "src_toml": {k: v.decode("utf-8-sig") for k, v in src_files.items()},
            "src_bytes": src_files,
            "packets": packets,
        }
    return found


def _event_id_for(event: dict, seen_counts: dict[str, int]) -> str:
    canonical = {
        "action": event["action"],
        "time": event["time"],
        "data": event["data"],
    }
    digest = _cs._sha256_json(canonical)
    count = seen_counts.get(digest, 0)
    seen_counts[digest] = count + 1
    return digest if count == 0 else f"{digest}:{count}"


def collect_local_catalog(root: Path) -> tuple[list[dict], list[str], str]:
    root = _cs._assert_safe_workspace_root(root)
    db_path = root / ".cad" / "catalog.sqlite3"
    if not db_path.exists() and not db_path.is_symlink() and not db_path.is_junction():
        return [], [], _cs.EMPTY_CATALOG_HASH
    _cs._assert_regular_file(db_path)
    state = catalog_ledger.load(db_path, catalog_records.builtin())
    seen: dict[str, int] = {}
    records: list[dict] = []
    event_ids: list[str] = []
    for ev in state.events:
        eid = _event_id_for(ev, seen)
        serialized = json.dumps(ev, sort_keys=True, allow_nan=False)
        _assert_no_secrets_or_host_paths(serialized, f"catalog event {eid[:12]}")
        records.append(
            {
                "event_id": eid,
                "time": ev["time"],
                "action": ev["action"],
                "data": ev["data"],
            }
        )
        event_ids.append(eid)
    return records, event_ids, _cs._sha256_json(event_ids)


def collect_local_arsenal(root: Path) -> dict[str, dict]:
    root = _cs._assert_safe_workspace_root(root)
    arsenal_dir = arsenal_store.arsenal_dir(root)
    if not _cs._assert_regular_dir(arsenal_dir, required=False):
        return {}
    hardware, patterns = arsenal_store.load_workspace(root)
    items: dict[str, dict] = {}
    for item_id, rec in sorted(hardware.items()):
        payload = {"kind": "hardware", "record": rec}
        _assert_no_secrets_or_host_paths(
            json.dumps(payload, sort_keys=True, allow_nan=False),
            f"arsenal hardware {item_id}",
        )
        items[item_id] = {
            "item_id": item_id,
            "kind": "hardware",
            "payload": payload,
            "hash": _cs._sha256_json(payload),
        }
    for pat_id, rec in sorted(patterns.items()):
        payload = {"kind": "pattern", "record": rec}
        _assert_no_secrets_or_host_paths(
            json.dumps(payload, sort_keys=True, allow_nan=False),
            f"arsenal pattern {pat_id}",
        )
        items[pat_id] = {
            "item_id": pat_id,
            "kind": "pattern",
            "payload": payload,
            "hash": _cs._sha256_json(payload),
        }
    return items


def _write_project_from_remote(
    root: Path,
    name: str,
    design_bytes: bytes,
    src_bytes: dict[str, bytes],
) -> None:
    projects_dir = root / "projects"
    projects_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _cs._assert_regular_dir(projects_dir, required=True)
    project_dir = projects_dir / name
    if project_dir.exists() or project_dir.is_symlink() or project_dir.is_junction():
        _cs._assert_regular_dir(project_dir, required=True)
    else:
        project_dir.mkdir(mode=0o700)

    _cs._write_atomic_bytes(project_dir / "design.toml", design_bytes, mode=0o600)

    src_dir = project_dir / "src"
    if src_bytes:
        src_dir.mkdir(mode=0o700, exist_ok=True)
        _cs._assert_regular_dir(src_dir, required=True)
        for rel_sub, raw in src_bytes.items():
            target = project_dir / rel_sub
            target.parent.mkdir(mode=0o700, exist_ok=True)
            _cs._write_atomic_bytes(target, raw, mode=0o600)
    # Remove old local src/*.toml files that were removed on remote.
    if _cs._assert_regular_dir(src_dir, required=False):
        for existing in list(src_dir.rglob("*.toml")):
            _cs._assert_not_linked(existing, "project src file")
            rel_sub = existing.relative_to(project_dir).as_posix()
            if rel_sub not in src_bytes:
                existing.unlink()


def _delete_local_project_synced_files(root: Path, name: str) -> None:
    project_dir = root / "projects" / name
    if not _cs._assert_regular_dir(project_dir, required=False):
        return
    design_file = project_dir / "design.toml"
    if design_file.exists() or design_file.is_symlink() or design_file.is_junction():
        _cs._assert_regular_file(design_file)
        design_file.unlink()
    src_dir = project_dir / "src"
    if _cs._assert_regular_dir(src_dir, required=False):
        for existing in list(src_dir.rglob("*.toml")):
            _cs._assert_regular_file(existing)
            existing.unlink()
    # Remove directory tree only if completely empty.
    for sub in ("src", "out", "references"):
        subdir = project_dir / sub
        if _cs._assert_regular_dir(subdir, required=False) and not any(subdir.iterdir()):
            subdir.rmdir()
    if not any(project_dir.iterdir()):
        project_dir.rmdir()


def _replace_local_catalog(root: Path, remote_events: list[dict]) -> None:
    cad_dir = root / ".cad"
    cad_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _cs._assert_regular_dir(cad_dir, required=True)
    db_path = cad_dir / "catalog.sqlite3"
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = cad_dir / ("catalog.sqlite3" + suffix)
        if candidate.exists() or candidate.is_symlink() or candidate.is_junction():
            _cs._assert_regular_file(candidate)

    if not remote_events:
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = cad_dir / ("catalog.sqlite3" + suffix)
            if candidate.exists():
                candidate.unlink()
        return

    items = catalog_records.builtin()
    mem_state = catalog_ledger.State(items)
    for ev in remote_events:
        mem_state.apply(ev)
    snapshot = mem_state.snapshot()

    tmp_db = cad_dir / f".catalog.{secrets.token_hex(8)}.sqlite3.tmp"
    try:
        catalog_ledger.load(tmp_db, items, restore=snapshot)
        if os.name == "posix":
            os.chmod(tmp_db, 0o600)
        os.replace(tmp_db, db_path)
        for suffix in ("-wal", "-shm", "-journal"):
            stale = cad_dir / ("catalog.sqlite3" + suffix)
            if stale.exists():
                stale.unlink()
    finally:
        for suffix in ("", "-wal", "-shm", "-journal"):
            leftover = cad_dir / (tmp_db.name + suffix)
            if leftover.exists():
                try:
                    leftover.unlink()
                except OSError:
                    pass

