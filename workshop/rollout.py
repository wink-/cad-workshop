"""Persistent 4-stage dual-engine rollout controller with proof guardrails."""

from __future__ import annotations

import copy
import json
import math
import os
import re
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

from ._filelock import state_lock
from .parts.catalog import require
from .review import records

# The workspace whose rollout governs the current request (set per app session).
_ACTIVE_HOME: ContextVar[Path | None] = ContextVar("cad_rollout_home", default=None)


@contextmanager
def active_home(home):
    """Scope rollout reads and proof writes to ``home`` (an app session's workspace)."""
    token = _ACTIVE_HOME.set(Path(home))
    try:
        yield
    finally:
        _ACTIVE_HOME.reset(token)


def home_for(folder) -> Path | None:
    """Return the workspace whose rollout applies to a build of ``folder``.

    An explicit session scope wins (so ``--demo`` sessions use their throwaway
    home). Otherwise only projects inside the active workspace's ``projects/``
    follow its rollout; builds anywhere else (tests, scratch folders) stay on the
    incumbent and record nothing.
    """
    explicit = _ACTIVE_HOME.get()
    if explicit is not None:
        return explicit
    from . import core

    try:
        home = Path(core.data_root())
        Path(folder).resolve().relative_to((home / "projects").resolve())
    except (ValueError, OSError):
        return None
    return home

STAGES: tuple[str, ...] = ("incumbent", "shadow", "canary", "promoted")
REQUIRED_PROOF_PASSES = 3
MAX_PROOF_HISTORY = 50
ROLLOUT_FILE = "stack_rollouts.json"

_SCHEMA_VERSION = 1
_MAX_HISTORY = 50
_MAX_FILE_BYTES = 1_048_576
_MAX_RATIONALE_LEN = 500
_MAX_CASE_NAME_LEN = 128
_MAX_ERROR_LEN = 500
_MAX_TIMESTAMP_LEN = 64

_SLOT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_BACKEND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_RESERVED_DEVICE_RE = re.compile(r"^(?:con|prn|aux|nul|com[0-9]|lpt[0-9])$")

_SLOT_KEYS = frozenset({
    "slot",
    "incumbent_id",
    "backend_id",
    "stage",
    "rationale",
    "updated_at",
    "history",
    "proofs",
})
_HISTORY_KEYS = frozenset({
    "from_stage",
    "to_stage",
    "backend_id",
    "rationale",
    "forced",
    "at",
})
_PROOF_KEYS = frozenset({
    "at",
    "slot",
    "backend_id",
    "stage",
    "passed",
    "fallback_used",
    "max_bbox_delta_mm",
    "volume_delta_pct",
    "incumbent_ms",
    "candidate_ms",
    "case_name",
    "error",
})


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _validate_slot(slot: object) -> str:
    require(
        isinstance(slot, str)
        and _SLOT_RE.fullmatch(slot) is not None
        and ".." not in slot
        and _RESERVED_DEVICE_RE.fullmatch(slot) is None,
        "Invalid rollout slot identifier",
    )
    return slot


def _validate_backend_id(value: object, label: str) -> str:
    require(
        isinstance(value, str)
        and _BACKEND_ID_RE.fullmatch(value) is not None
        and ".." not in value
        and _RESERVED_DEVICE_RE.fullmatch(value.split(".")[0]) is None,
        f"Invalid {label} identifier",
    )
    return value


def _validate_stage(stage: object) -> str:
    require(
        isinstance(stage, str) and stage in STAGES,
        f"stage must be one of: {', '.join(STAGES)}",
    )
    return stage


def _validate_text(value: object, label: str, max_len: int) -> str:
    require(isinstance(value, str), f"{label} must be a string")
    require(value.isprintable(), f"{label} must contain only printable characters")
    require(len(value) <= max_len, f"{label} exceeds maximum length of {max_len}")
    return value


def _validate_bool(value: object, label: str) -> bool:
    require(type(value) is bool, f"{label} must be a boolean")
    return value


def _validate_nonneg_float(
    value: object, label: str, *, allow_none: bool = True
) -> float | None:
    if value is None:
        require(allow_none, f"{label} must be a finite non-negative number")
        return None
    require(
        not isinstance(value, bool) and isinstance(value, (int, float)),
        f"{label} must be a finite non-negative number",
    )
    num = float(value)
    require(
        math.isfinite(num) and num >= 0.0,
        f"{label} must be a finite non-negative number",
    )
    return 0.0 if num == 0.0 else num


def _validate_timestamp(value: object, label: str, *, allow_none: bool = False) -> str | None:
    if value is None:
        require(allow_none, f"{label} must be a timestamp string")
        return None
    text = _validate_text(value, label, _MAX_TIMESTAMP_LEN)
    require(bool(text), f"{label} must be a non-empty timestamp string")
    return text


def _no_duplicate_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, val in pairs:
        require(key not in obj, "Duplicate JSON key in rollout state")
        obj[key] = val
    return obj


def _reject_constant(token: str) -> None:
    raise ValueError(f"Non-finite JSON constant not permitted: {token}")


def _exists_or_link(path: Path) -> bool:
    return path.exists() or path.is_symlink() or path.is_junction()


def _check_existing_regular(path: Path, *, directory: bool = False) -> bool:
    if _exists_or_link(path):
        records.regular(path, directory=directory)
        return True
    return False


def _ensure_regular_dir(path: Path) -> Path:
    if not _check_existing_regular(path, directory=True):
        path.mkdir(mode=0o700, exist_ok=True)
    records.regular(path, directory=True)
    return path


def _write_atomic_0600(target: Path, payload: bytes) -> None:
    tmp_path = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            view = memoryview(payload)
            written = 0
            while written < len(payload):
                written += os.write(fd, view[written:])
        finally:
            os.close(fd)
        os.chmod(tmp_path, 0o600)
        _check_existing_regular(target, directory=False)
        os.replace(tmp_path, target)
        os.chmod(target, 0o600)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _resolve_home(home: Path) -> Path:
    require(home is not None, "Workspace home is required")
    return Path(home)


def _blank_slot_state(slot: str, incumbent_id: str) -> dict:
    return {
        "slot": slot,
        "incumbent_id": incumbent_id,
        "backend_id": incumbent_id,
        "stage": "incumbent",
        "rationale": "",
        "updated_at": None,
        "history": [],
        "proofs": [],
    }


def default_slot_state(slot: str, incumbent_id: str) -> dict:
    """Return a fresh default rollout state dictionary for one slot."""
    clean_slot = _validate_slot(slot)
    clean_incumbent = _validate_backend_id(incumbent_id, "incumbent_id")
    return _blank_slot_state(clean_slot, clean_incumbent)


def _validate_history_entry(entry: object) -> dict:
    require(isinstance(entry, dict), "Invalid rollout history entry")
    require(set(entry) == _HISTORY_KEYS, "Invalid rollout history entry fields")
    return {
        "from_stage": _validate_stage(entry["from_stage"]),
        "to_stage": _validate_stage(entry["to_stage"]),
        "backend_id": _validate_backend_id(entry["backend_id"], "backend_id"),
        "rationale": _validate_text(entry["rationale"], "rationale", _MAX_RATIONALE_LEN),
        "forced": _validate_bool(entry["forced"], "forced"),
        "at": _validate_timestamp(entry["at"], "at"),
    }


def _validate_proof_entry(entry: object, expected_slot: str) -> dict:
    require(isinstance(entry, dict), "Invalid rollout proof entry")
    require(set(entry) == _PROOF_KEYS, "Invalid rollout proof entry fields")
    proof_slot = _validate_slot(entry["slot"])
    require(proof_slot == expected_slot, "Rollout proof slot mismatch")
    return {
        "at": _validate_timestamp(entry["at"], "at"),
        "slot": proof_slot,
        "backend_id": _validate_backend_id(entry["backend_id"], "backend_id"),
        "stage": _validate_stage(entry["stage"]),
        "passed": _validate_bool(entry["passed"], "passed"),
        "fallback_used": _validate_bool(entry["fallback_used"], "fallback_used"),
        "max_bbox_delta_mm": _validate_nonneg_float(
            entry["max_bbox_delta_mm"], "max_bbox_delta_mm"
        ),
        "volume_delta_pct": _validate_nonneg_float(
            entry["volume_delta_pct"], "volume_delta_pct"
        ),
        "incumbent_ms": _validate_nonneg_float(entry["incumbent_ms"], "incumbent_ms"),
        "candidate_ms": _validate_nonneg_float(entry["candidate_ms"], "candidate_ms"),
        "case_name": _validate_text(entry["case_name"], "case_name", _MAX_CASE_NAME_LEN),
        "error": _validate_text(entry["error"], "error", _MAX_ERROR_LEN),
    }


def _validate_slot_state(slot_key: object, raw: object) -> dict:
    clean_slot = _validate_slot(slot_key)
    require(isinstance(raw, dict), "Invalid rollout slot entry")
    require(set(raw) == _SLOT_KEYS, "Invalid rollout slot fields")
    require(raw["slot"] == clean_slot, "Rollout slot key mismatch")
    incumbent_id = _validate_backend_id(raw["incumbent_id"], "incumbent_id")
    backend_id = _validate_backend_id(raw["backend_id"], "backend_id")
    stage = _validate_stage(raw["stage"])
    if stage == "incumbent":
        require(backend_id == incumbent_id, "Incumbent stage must target incumbent_id")
    else:
        require(backend_id != incumbent_id, "Active rollout stage must target a candidate backend")
    history_raw = raw["history"]
    proofs_raw = raw["proofs"]
    require(isinstance(history_raw, list), "Rollout history must be a list")
    require(isinstance(proofs_raw, list), "Rollout proofs must be a list")
    history = [_validate_history_entry(item) for item in history_raw[-_MAX_HISTORY:]]
    proofs = [_validate_proof_entry(item, clean_slot) for item in proofs_raw[-MAX_PROOF_HISTORY:]]
    return {
        "slot": clean_slot,
        "incumbent_id": incumbent_id,
        "backend_id": backend_id,
        "stage": stage,
        "rationale": _validate_text(raw["rationale"], "rationale", _MAX_RATIONALE_LEN),
        "updated_at": _validate_timestamp(raw["updated_at"], "updated_at", allow_none=True),
        "history": history,
        "proofs": proofs,
    }


def _load_slots(home: Path) -> dict[str, dict]:
    home_path = _resolve_home(home)
    try:
        if home_path.is_symlink() or home_path.is_junction():
            raise ValueError("Linked paths are not supported")
        if not home_path.exists():
            return {}
        records.regular(home_path, directory=True)
        cad_dir = home_path / ".cad"
        if not _check_existing_regular(cad_dir, directory=True):
            return {}
        target = cad_dir / ROLLOUT_FILE
        if not _check_existing_regular(target, directory=False):
            return {}
        size = target.stat().st_size
        require(size <= _MAX_FILE_BYTES, "Invalid rollout state file (.cad/stack_rollouts.json)")
        raw_bytes = target.read_bytes()
    except ValueError:
        raise
    except OSError:
        raise ValueError("Invalid rollout state file (.cad/stack_rollouts.json)") from None

    try:
        data = json.loads(
            raw_bytes.decode("utf-8"),
            object_pairs_hook=_no_duplicate_pairs,
            parse_constant=_reject_constant,
        )
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ValueError("Invalid rollout state file (.cad/stack_rollouts.json)") from None

    try:
        require(isinstance(data, dict), "Invalid rollout state root object")
        require(set(data) == {"version", "slots"}, "Invalid rollout state root fields")
        require(
            type(data["version"]) is int and data["version"] == _SCHEMA_VERSION,
            "Unsupported rollout state schema version",
        )
        raw_slots = data["slots"]
        require(isinstance(raw_slots, dict), "Rollout slots must be an object")
        return {
            key: _validate_slot_state(key, value)
            for key, value in raw_slots.items()
        }
    except ValueError:
        raise ValueError("Invalid rollout state file (.cad/stack_rollouts.json)") from None


def _save_slots(home: Path, slots: dict[str, dict]) -> None:
    home_path = _resolve_home(home)
    try:
        records.regular(home_path, directory=True)
        cad_dir = _ensure_regular_dir(home_path / ".cad")
        target = cad_dir / ROLLOUT_FILE
        _check_existing_regular(target, directory=False)
        payload = (
            json.dumps(
                {"version": _SCHEMA_VERSION, "slots": slots},
                indent=2,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")
        require(len(payload) <= _MAX_FILE_BYTES, "Rollout state exceeds maximum size")
        _write_atomic_0600(target, payload)
    except ValueError:
        raise
    except OSError:
        raise ValueError("Failed to write rollout state file (.cad/stack_rollouts.json)") from None


@contextmanager
def _edit_slots(home: Path):
    root = _resolve_home(home)
    records.regular(root, directory=True)
    target = _ensure_regular_dir(root / ".cad") / ROLLOUT_FILE
    with state_lock(target):
        slots = _load_slots(root)
        yield slots
        _save_slots(root, slots)


def _proof_summary_for(proofs: list[dict], backend_id: str | None) -> dict:
    if not backend_id:
        return {
            "passes": 0,
            "failures": 0,
            "fallbacks": 0,
            "consecutive_passes": 0,
            "required_passes": REQUIRED_PROOF_PASSES,
            "ready_to_promote": False,
            "last_proof": None,
        }
    scoped = [p for p in proofs if p["backend_id"] == backend_id]
    passes = sum(1 for p in scoped if p["passed"] is True and not p["fallback_used"])
    failures = sum(1 for p in scoped if p["passed"] is False)
    fallbacks = sum(1 for p in scoped if p["fallback_used"] is True)
    consecutive_passes = 0
    for p in reversed(scoped):
        if p["passed"] is True and not p["fallback_used"]:
            consecutive_passes += 1
        else:
            break
    return {
        "passes": passes,
        "failures": failures,
        "fallbacks": fallbacks,
        "consecutive_passes": consecutive_passes,
        "required_passes": REQUIRED_PROOF_PASSES,
        "ready_to_promote": consecutive_passes >= REQUIRED_PROOF_PASSES,
        "last_proof": copy.deepcopy(scoped[-1]) if scoped else None,
    }


def _enrich(state: dict) -> dict:
    out = copy.deepcopy(state)
    proofs = out["proofs"]
    if out["stage"] != "incumbent":
        scope_backend: str | None = out["backend_id"]
    else:
        incumbent_id = out["incumbent_id"]
        scope_backend = None
        for proof in reversed(proofs):
            if proof["backend_id"] != incumbent_id:
                scope_backend = proof["backend_id"]
                break
    out["proof_summary"] = _proof_summary_for(proofs, scope_backend)
    return out


def status_all(
    home: Path, *, slot_defaults: dict[str, str] | None = None
) -> dict[str, dict]:
    """Return enriched rollout state for all stored and defaulted slots without writing."""
    defaults_clean: dict[str, str] = {}
    if slot_defaults is not None:
        require(isinstance(slot_defaults, dict), "slot_defaults must be a mapping")
        for slot, incumbent_id in slot_defaults.items():
            defaults_clean[_validate_slot(slot)] = _validate_backend_id(
                incumbent_id, "incumbent_id"
            )
    stored = _load_slots(home)
    result: dict[str, dict] = {}
    for slot, incumbent_id in defaults_clean.items():
        state = stored.get(slot)
        result[slot] = _enrich(state if state is not None else _blank_slot_state(slot, incumbent_id))
    for slot, state in stored.items():
        if slot not in result:
            result[slot] = _enrich(state)
    return result


def get_slot(home: Path, slot: str, incumbent_id: str | None = None) -> dict:
    """Return enriched rollout state for one slot without creating files."""
    clean_slot = _validate_slot(slot)
    clean_incumbent = (
        _validate_backend_id(incumbent_id, "incumbent_id")
        if incumbent_id is not None
        else ""
    )
    stored = _load_slots(home)
    state = stored.get(clean_slot)
    if state is None:
        state = _blank_slot_state(clean_slot, clean_incumbent)
    return _enrich(state)


def set_stage(
    home: Path,
    *,
    slot: str,
    incumbent_id: str,
    backend_id: str,
    stage: str,
    rationale: str = "",
    force: bool = False,
) -> dict:
    """Transition a slot to a target rollout stage with proof guardrails."""
    clean_slot = _validate_slot(slot)
    clean_incumbent = _validate_backend_id(incumbent_id, "incumbent_id")
    clean_backend = _validate_backend_id(backend_id, "backend_id")
    clean_stage = _validate_stage(stage)
    clean_rationale = _validate_text(rationale, "rationale", _MAX_RATIONALE_LEN)
    clean_force = _validate_bool(force, "force")

    if clean_stage == "incumbent":
        clean_backend = clean_incumbent
    else:
        require(
            clean_backend != clean_incumbent,
            "Active rollout stage requires a candidate backend different from incumbent_id",
        )

    with _edit_slots(home) as slots:
        state = slots.get(clean_slot)
        if state is None:
            state = _blank_slot_state(clean_slot, clean_incumbent)

        from_stage = state["stage"]
        target_summary = _proof_summary_for(state["proofs"], clean_backend)

        if not clean_force:
            if clean_stage == "canary":
                require(
                    target_summary["passes"] >= 1,
                    "Canary requires at least 1 passing non-fallback proof for the target backend",
                )
            elif clean_stage == "promoted":
                require(
                    target_summary["consecutive_passes"] >= REQUIRED_PROOF_PASSES,
                    (
                        f"Promotion requires {REQUIRED_PROOF_PASSES} consecutive passing "
                        "non-fallback proofs for the target backend"
                    ),
                )

        now = _now_iso()
        state["incumbent_id"] = clean_incumbent
        state["backend_id"] = clean_backend
        state["stage"] = clean_stage
        state["rationale"] = clean_rationale
        state["updated_at"] = now
        state["history"].append({
            "from_stage": from_stage,
            "to_stage": clean_stage,
            "backend_id": clean_backend,
            "rationale": clean_rationale,
            "forced": clean_force,
            "at": now,
        })
        if len(state["history"]) > _MAX_HISTORY:
            state["history"] = state["history"][-_MAX_HISTORY:]

        slots[clean_slot] = state
    return _enrich(state)


def rollback(
    home: Path,
    *,
    slot: str,
    incumbent_id: str,
    rationale: str = "Rolled back to incumbent",
) -> dict:
    """Immediately roll a slot back to its incumbent while preserving proof history."""
    clean_slot = _validate_slot(slot)
    clean_incumbent = _validate_backend_id(incumbent_id, "incumbent_id")
    clean_rationale = _validate_text(rationale, "rationale", _MAX_RATIONALE_LEN)

    with _edit_slots(home) as slots:
        state = slots.get(clean_slot)
        if state is None:
            state = _blank_slot_state(clean_slot, clean_incumbent)

        from_stage = state["stage"]
        now = _now_iso()
        state["incumbent_id"] = clean_incumbent
        state["backend_id"] = clean_incumbent
        state["stage"] = "incumbent"
        state["rationale"] = clean_rationale
        state["updated_at"] = now
        state["history"].append({
            "from_stage": from_stage,
            "to_stage": "incumbent",
            "backend_id": clean_incumbent,
            "rationale": clean_rationale,
            "forced": False,
            "at": now,
        })
        if len(state["history"]) > _MAX_HISTORY:
            state["history"] = state["history"][-_MAX_HISTORY:]

        slots[clean_slot] = state
    return _enrich(state)


def record_proof(
    home: Path,
    *,
    slot: str,
    incumbent_id: str,
    backend_id: str,
    stage: str,
    passed: bool,
    fallback_used: bool = False,
    max_bbox_delta_mm: float | None = None,
    volume_delta_pct: float | None = None,
    incumbent_ms: float | None = None,
    candidate_ms: float | None = None,
    case_name: str = "",
    error: str = "",
) -> dict:
    """Append a measured proof entry for a slot and candidate backend."""
    clean_slot = _validate_slot(slot)
    clean_incumbent = _validate_backend_id(incumbent_id, "incumbent_id")
    clean_backend = _validate_backend_id(backend_id, "backend_id")
    clean_stage = _validate_stage(stage)
    clean_passed = _validate_bool(passed, "passed")
    clean_fallback = _validate_bool(fallback_used, "fallback_used")
    bbox = _validate_nonneg_float(max_bbox_delta_mm, "max_bbox_delta_mm")
    vol = _validate_nonneg_float(volume_delta_pct, "volume_delta_pct")
    inc_ms = _validate_nonneg_float(incumbent_ms, "incumbent_ms")
    cand_ms = _validate_nonneg_float(candidate_ms, "candidate_ms")
    clean_case = _validate_text(case_name, "case_name", _MAX_CASE_NAME_LEN)
    clean_error = _validate_text(error, "error", _MAX_ERROR_LEN)

    with _edit_slots(home) as slots:
        state = slots.get(clean_slot)
        if state is None:
            state = _blank_slot_state(clean_slot, clean_incumbent)

        now = _now_iso()
        state["proofs"].append({
            "at": now,
            "slot": clean_slot,
            "backend_id": clean_backend,
            "stage": clean_stage,
            "passed": clean_passed,
            "fallback_used": clean_fallback,
            "max_bbox_delta_mm": bbox,
            "volume_delta_pct": vol,
            "incumbent_ms": inc_ms,
            "candidate_ms": cand_ms,
            "case_name": clean_case,
            "error": clean_error,
        })
        if len(state["proofs"]) > MAX_PROOF_HISTORY:
            state["proofs"] = state["proofs"][-MAX_PROOF_HISTORY:]
        state["updated_at"] = now

        slots[clean_slot] = state
    return _enrich(state)
