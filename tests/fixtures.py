"""Run-scoped ephemeral fixture cache helpers for independent CAD tests."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import atexit
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from unittest import SkipTest

from workshop import core, cutting

_CACHE_LOCK = threading.Lock()
_PROCESS_CACHE: tempfile.TemporaryDirectory[str] | None = None


def link_path(path: Path, target: Path) -> None:
    """Use real filesystem links in a disposable fixture, including on Windows."""
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except NotImplementedError:
        raise SkipTest("Filesystem links unavailable") from None
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        # Standard Windows accounts can create junctions and file hard links
        # without the separate privilege needed for symbolic links.
        if target.is_dir():
            from _winapi import CreateJunction

            CreateJunction(str(target.resolve()), str(path))
            if not path.is_junction():
                raise AssertionError("Expected a directory junction")
        elif target.is_file():
            path.hardlink_to(target)
        else:
            raise SkipTest("A dangling link requires Windows symlink privilege") from None


def _cleanup_process_cache() -> None:
    global _PROCESS_CACHE
    with _CACHE_LOCK:
        if _PROCESS_CACHE is not None:
            _PROCESS_CACHE.cleanup()
            _PROCESS_CACHE = None


def cache_root() -> Path:
    """Return the active run-scoped cache directory or a process-local temp dir."""
    env = os.environ.get("CAD_TEST_FIXTURE_CACHE")
    if env:
        candidate = Path(env)
        if candidate.is_dir():
            return candidate
    with _CACHE_LOCK:
        global _PROCESS_CACHE
        if _PROCESS_CACHE is None or not Path(_PROCESS_CACHE.name).is_dir():
            _PROCESS_CACHE = tempfile.TemporaryDirectory(prefix="cad-test-cache-")
            atexit.register(_cleanup_process_cache)
        return Path(_PROCESS_CACHE.name)


def _publish_stage(stage: Path, ready: Path) -> None:
    """Atomically promote a staged fixture dir into ready without cross-worker races."""
    for attempt in range(4):
        if ready.is_dir():
            shutil.rmtree(stage, ignore_errors=True)
            return
        try:
            os.rename(stage, ready)
            return
        except OSError:
            if ready.is_dir():
                shutil.rmtree(stage, ignore_errors=True)
                return
            if attempt == 3:
                raise
            time.sleep(0.01)


def copy_built(
    dest_parent,
    kind,
    name,
    *,
    profile="generic-pla",
    cutting_kwargs=None,
    **new_kwargs,
) -> Path:
    """Build (or reuse cached) real project output and copy it into dest_parent / name."""
    base_payload = [
        kind,
        name,
        profile if kind == "part" else None,
        sorted(new_kwargs.items()),
    ]
    base_key = hashlib.sha256(
        json.dumps(base_payload, sort_keys=True, separators=(",", ":")).encode("utf8")
    ).hexdigest()
    root = cache_root()
    base_slot = root / "projects" / base_key
    base_ready = base_slot / "ready"

    if not base_ready.is_dir():
        base_slot.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(dir=base_slot, prefix="build-"))
        try:
            folder = core.new_project(kind, name, base=stage, **new_kwargs)
            if kind == "part":
                core.workflow(kind).build(folder, profile)
            else:
                core.workflow(kind).build(folder)
            _publish_stage(stage, base_ready)
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise

    source_ready = base_ready
    if cutting_kwargs is not None:
        cut_payload = [base_key, cutting_kwargs]
        cut_key = hashlib.sha256(
            json.dumps(cut_payload, sort_keys=True, separators=(",", ":")).encode("utf8")
        ).hexdigest()
        cut_slot = root / "cutting" / cut_key
        cut_ready = cut_slot / "ready"

        if not cut_ready.is_dir():
            cut_slot.mkdir(parents=True, exist_ok=True)
            stage = Path(tempfile.mkdtemp(dir=cut_slot, prefix="cut-"))
            try:
                folder = stage / name
                shutil.copytree(base_ready / name, folder)
                cutting.build(folder, **cutting_kwargs)
                _publish_stage(stage, cut_ready)
            except BaseException:
                shutil.rmtree(stage, ignore_errors=True)
                raise

        source_ready = cut_ready

    dest_parent_path = Path(dest_parent)
    dest_parent_path.mkdir(parents=True, exist_ok=True)
    dest = dest_parent_path / name
    shutil.copytree(source_ready / name, dest)
    return dest


def _unique_revision_name(out_dir: Path, kind: str, preferred: str) -> str:
    dest = out_dir / preferred
    if not dest.exists():
        return preferred
    prefix = "build" if kind == "part" else kind
    existing = sorted(
        p.name
        for p in out_dir.iterdir()
        if re.fullmatch(prefix + r"-\d{8}-\d{6}-\d{6}Z", p.name)
    )
    ts = datetime.now(UTC)
    candidate = ts.strftime(f"{prefix}-%Y%m%d-%H%M%S-%fZ")
    while (out_dir / candidate).exists() or (existing and candidate <= existing[-1]):
        ts += timedelta(microseconds=1)
        candidate = ts.strftime(f"{prefix}-%Y%m%d-%H%M%S-%fZ")
    return candidate


class _CachedWorkflowProxy:
    def __init__(self, real_wf, kind: str) -> None:
        self._real_wf = real_wf
        self._kind = kind

    def __getattr__(self, name: str):
        return getattr(self._real_wf, name)

    def build(self, folder, *args, **kwargs):
        folder_path = Path(folder)
        design_path = folder_path / "design.toml"
        if not design_path.is_file():
            return self._real_wf.build(folder, *args, **kwargs)

        raw = design_path.read_bytes()
        meta = json.dumps(
            [self._kind, list(args), sorted(kwargs.items())],
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf8")
        key = hashlib.sha256(meta + b"\0" + raw).hexdigest()
        slot = cache_root() / "bench" / key
        ready = slot / "ready"

        if ready.is_dir():
            rev_name = (ready / "rev_name.txt").read_text(encoding="utf8").strip()
            out_dir = (
                Path(kwargs["out"])
                if kwargs.get("out") is not None
                else folder_path / "out"
            )
            out_dir.mkdir(parents=True, exist_ok=True)
            target_rev = _unique_revision_name(out_dir, self._kind, rev_name)
            dest = out_dir / target_rev
            shutil.copytree(ready / rev_name, dest)
            report = json.loads((dest / "checks.json").read_text(encoding="utf8"))
            return dest, report

        dest, report = self._real_wf.build(folder, *args, **kwargs)
        slot.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(dir=slot, prefix="stage-"))
        try:
            shutil.copytree(dest, stage / dest.name)
            (stage / "rev_name.txt").write_text(dest.name, encoding="utf8")
            _publish_stage(stage, ready)
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        return dest, report


@contextmanager
def cached_benchmark_builds():
    """Temporarily cache core.workflow(...).build() outputs by kind/design/args hash."""
    real_workflow = core.workflow
    if getattr(real_workflow, "_is_cached_benchmark_proxy", False):
        yield
        return

    def wrapped_workflow(kind):
        return _CachedWorkflowProxy(real_workflow(kind), kind)

    wrapped_workflow._is_cached_benchmark_proxy = True
    core.workflow = wrapped_workflow
    try:
        yield
    finally:
        core.workflow = real_workflow
