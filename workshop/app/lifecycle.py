"""Cross-platform lifecycle state, clean stop, and detached restart helpers for `cad start` / `cad app`."""

import json
import os
import stat
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import psutil

from .. import core, workspace
from .._filelock import state_lock
from ..parts.catalog import require
from ..review import records

READY_ENV = "CAD_WORKSHOP_READY_FILE"
_ALREADY_RUNNING = "Studio is already running for this workspace. Use cad restart to replace it."
_FORBIDDEN_KEYS = frozenset({"secret", "csrf_token", "url", "token"})
_BIRTH_TOL_S = 0.05


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def state_path(home: Path) -> Path:
    """Return the workspace runtime state path without creating directories."""
    return Path(home) / ".cad" / "server.json"


def _same_birth(proc: psutil.Process, birth: float) -> bool:
    return abs(float(proc.create_time()) - float(birth)) < _BIRTH_TOL_S


def is_running(record: dict | None) -> bool:
    """Return True only when the recorded PID still matches its original process birth time."""
    if not isinstance(record, dict):
        return False
    pid = record.get("pid")
    birth = record.get("birth")
    if type(pid) is not int or pid <= 0 or not isinstance(birth, (int, float)) or isinstance(birth, bool):
        return False
    try:
        proc = psutil.Process(pid)
        return _same_birth(proc, float(birth)) and proc.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


def _unlink_regular(path: Path) -> None:
    try:
        if _is_link(path):
            return
        if path.is_file():
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _read_raw_state(path: Path) -> dict | None:
    if _is_link(path):
        raise ValueError("Linked runtime state file is not supported.")
    if not path.exists():
        return None
    records.regular(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_state(home: Path) -> dict | None:
    """Read `.cad/server.json`; clean up and return None if missing or stale."""
    path = state_path(home)
    if not path.exists() and not _is_link(path):
        return None
    with state_lock(path):
        rec = _read_raw_state(path)
        if not is_running(rec):
            _unlink_regular(path)
            return None
        return rec


def write_state(home: Path, record: dict) -> Path:
    """Atomically write non-secret server runtime metadata to `.cad/server.json`."""
    require(isinstance(record, dict), "Expected server state record.")
    for key in _FORBIDDEN_KEYS:
        require(key not in record, f"Server state must never persist '{key}'.")
    pid = record.get("pid")
    birth = record.get("birth")
    port = record.get("port")
    require(type(pid) is int and pid > 0, "Invalid server PID.")
    require(isinstance(birth, (int, float)) and not isinstance(birth, bool) and birth > 0, "Invalid process birth time.")
    require(type(port) is int and 1 <= port <= 65535, "Invalid server port.")

    proxies = record.get("trusted_proxy") or []
    payload = {
        "pid": pid,
        "birth": float(birth),
        "port": port,
        "bind": str(record.get("bind") or "127.0.0.1"),
        "serve": bool(record.get("serve", False)),
        "project": record.get("project") if isinstance(record.get("project"), str) else None,
        "model": record.get("model") if isinstance(record.get("model"), str) else None,
        "public_origin": (
            record.get("public_origin") if isinstance(record.get("public_origin"), str) else None
        ),
        "trusted_proxy": [str(item) for item in proxies if isinstance(item, str) and item],
        "auth_header": (
            record.get("auth_header") if isinstance(record.get("auth_header"), str) else "Tailscale-User-Login"
        ),
        "started_at": str(record.get("started_at") or datetime.now(timezone.utc).isoformat()),
    }

    root = Path(home)
    cad_dir = root / ".cad"
    if _is_link(cad_dir):
        raise ValueError("Linked .cad directory is not supported.")
    if not cad_dir.exists():
        cad_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                cad_dir.chmod(0o700)
            except OSError:
                pass
    records.regular(cad_dir, True)

    target = cad_dir / "server.json"
    if _is_link(target):
        raise ValueError("Linked runtime state file is not supported.")

    tmp_path = None
    try:
        with NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=cad_dir,
            prefix=".server.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        if os.name != "nt":
            os.chmod(tmp_path, stat.S_IRUSR | stat.S_IWUSR)
        with state_lock(target):
            require(not is_running(_read_raw_state(target)), _ALREADY_RUNNING)
            os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return target


def clear_state(home: Path, pid: int, birth: float) -> None:
    """Remove `.cad/server.json` only if it still belongs to `(pid, birth)`."""
    path = state_path(home)
    try:
        if not path.exists():
            return
        with state_lock(path):
            rec = _read_raw_state(path)
            if rec and rec.get("pid") == pid and isinstance(rec.get("birth"), (int, float)):
                if abs(float(rec["birth"]) - float(birth)) < _BIRTH_TOL_S:
                    _unlink_regular(path)
    except ValueError:
        return


def _terminate_children(children: list[psutil.Process], budget_s: float = 1.0) -> None:
    live = []
    for child in children:
        try:
            if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                child.terminate()
                live.append(child)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if not live:
        return
    _, still_alive = psutil.wait_procs(live, timeout=max(0.1, budget_s))
    for child in still_alive:
        try:
            child.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if still_alive:
        psutil.wait_procs(still_alive, timeout=0.5)


def stop_server(home: Path, *, timeout: float = 5.0) -> dict:
    """Stop the running CAD Workshop server recorded in `home/.cad/server.json`."""
    rec = read_state(home)
    if rec is None:
        return {"stopped": False, "reason": "not_running"}

    pid = int(rec["pid"])
    birth = float(rec["birth"])
    graceful = True
    try:
        proc = psutil.Process(pid)
        if not _same_birth(proc, birth):
            clear_state(home, pid, birth)
            return {"stopped": False, "reason": "not_running"}
        try:
            children = proc.children(recursive=True)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            children = []
        proc.terminate()
        try:
            proc.wait(timeout=max(0.2, float(timeout)))
        except psutil.TimeoutExpired:
            graceful = False
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except (psutil.NoSuchProcess, psutil.TimeoutExpired, psutil.AccessDenied):
                pass
        if children:
            _terminate_children(children, budget_s=1.0)
    except psutil.NoSuchProcess:
        clear_state(home, pid, birth)
        return {"stopped": False, "reason": "not_running"}

    clear_state(home, pid, birth)
    return {
        "stopped": True,
        "pid": pid,
        "port": rec.get("port"),
        "bind": rec.get("bind"),
        "serve": bool(rec.get("serve")),
        "graceful": graceful,
        "previous": rec,
    }


def spawn_background(
    options: dict,
    *,
    home: Path | None = None,
    timeout: float = 20.0,
) -> dict:
    """Start `workshop app` detached in the background and wait for its ready handshake."""
    cmd = [sys.executable, "-Es", "-m", "workshop", "app"]
    demo = bool(options.get("demo", False))
    if home is not None and not demo:
        require(read_state(home) is None, _ALREADY_RUNNING)
    serve = bool(options.get("serve", False))
    port = int(options.get("port") or 0)
    prefer_port = bool(options.get("prefer_port", False))

    if demo:
        cmd.append("--demo")
    if port > 0:
        cmd.extend(["--port", str(port)])
        if prefer_port:
            cmd.append("--prefer-port")
    if serve:
        cmd.append("--serve")
        bind = options.get("bind") or "127.0.0.1"
        cmd.extend(["--bind", str(bind)])
        if options.get("public_origin"):
            cmd.extend(["--public-origin", str(options["public_origin"])])
        for proxy in options.get("trusted_proxy") or ():
            if proxy:
                cmd.extend(["--trusted-proxy", str(proxy)])
        if options.get("auth_header"):
            cmd.extend(["--auth-header", str(options["auth_header"])])
    if options.get("project"):
        cmd.extend(["--project", str(options["project"])])
    if options.get("model"):
        cmd.extend(["--model", str(options["model"])])

    with TemporaryDirectory(prefix="cad-ready-") as ready_dir:
        ready_root = Path(ready_dir)
        if os.name != "nt":
            try:
                ready_root.chmod(0o700)
            except OSError:
                pass
        ready_file = ready_root / "ready.json"

        env = os.environ.copy()
        env[READY_ENV] = str(ready_file)
        if home is not None:
            # A checkout-local workspace is discovered without an override.
            # CAD_WORKSPACE deliberately rejects the application directory.
            if Path(home) == core.ROOT:
                env.pop(workspace.ENV_VAR, None)
            else:
                env[workspace.ENV_VAR] = str(Path(home))

        popen_kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "env": env,
            "close_fds": True,
        }
        if os.name == "nt":
            base_flags = (
                subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.DETACHED_PROCESS
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
            try:
                proc = subprocess.Popen(
                    cmd,
                    creationflags=(base_flags | breakaway),
                    **popen_kwargs,
                )
            except PermissionError:
                proc = subprocess.Popen(cmd, creationflags=base_flags, **popen_kwargs)
        else:
            popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(cmd, **popen_kwargs)
        deadline = time.monotonic() + max(1.0, float(timeout))
        while time.monotonic() < deadline:
            if ready_file.is_file():
                try:
                    payload = json.loads(ready_file.read_text(encoding="utf-8"))
                    if isinstance(payload, dict) and payload.get("url") and payload.get("pid"):
                        return payload
                except (OSError, UnicodeDecodeError, ValueError):
                    pass
            code = proc.poll()
            if code is not None:
                if home is not None and not demo:
                    require(read_state(home) is None, _ALREADY_RUNNING)
                raise RuntimeError(
                    f"Background CAD Workshop server exited prematurely with code {code}."
                )
            time.sleep(0.1)

        try:
            if proc.poll() is None:
                proc.terminate()
        except OSError:
            pass
        raise TimeoutError(f"Timed out waiting {timeout:g}s for CAD Workshop server to bind.")
