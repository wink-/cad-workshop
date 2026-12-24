"""Engine discovery, process tree management, stdio JSON-RPC transport, and turn lifecycle."""

from __future__ import annotations

import json
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Callable, Sequence

from ..parts.catalog import require
from ._sanitize import clean_text

SUBSCRIPTION_ENGINES = ("opencode", "codex")
CLIENT_INFO = {"name": "cad-workshop", "version": "0.19.0"}
CANCEL_GRACE_SECONDS = 1.5
TOOL_REFUSAL_ERROR: dict[str, Any] = {
    "error": {
        "code": -32000,
        "message": "Tool execution disabled in CAD Workshop.",
    }
}
ENGINE_ORDER = (
    "offline",
    "opencode",
    "codex",
    "openai",
    "gemini",
    "anthropic",
    "openrouter",
    "ollama",
)

MAX_TURN_EVENTS = 512
MAX_TURN_TEXT_BYTES = 256 * 1024
TURN_EXPIRY_SECONDS = 180.0
MAX_RESPONSE_TEXT_BYTES = 64 * 1024
MAX_LINE_BYTES = 1024 * 1024
# An inline reference can be echoed in a notification. Allow for the base64
# representation of Studio's 12 MiB upload only when the exact image matches.
MAX_IMAGE_ECHO_BYTES = 16 * 1024 * 1024
VERSION_TIMEOUT_SECONDS = 5.0

_VERSION_RE = re.compile(r"(?<![0-9.])(\d+\.\d+(?:\.\d+)*(?:[-+][A-Za-z0-9.-]+)?)\b")

_SAFE_ENV_KEYS = (
    "HOME",
    "USERPROFILE",
    "SystemRoot",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "ComSpec",
    "PATHEXT",
    "LOCALAPPDATA",
    "APPDATA",
    "PROGRAMDATA",
    "ProgramData",
    "OS",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
    "XDG_CACHE_HOME",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "CODEX_HOME",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "PYTHONPATH",
    "TERM",
    "USER",
    "LOGNAME",
)

_CACHE_LOCK = threading.Lock()
_VERSION_CACHE: dict[tuple[str, str, int | None, int | None], str | None] = {}
_MODEL_CACHE: dict[str, dict[str, Any]] = {}
_SCRIPTED_ADAPTERS: dict[str, Any] = {}


def _clear_caches() -> None:
    """Clear in-memory version/model caches and scripted test adapters."""
    with _CACHE_LOCK:
        _VERSION_CACHE.clear()
        _MODEL_CACHE.clear()
        _SCRIPTED_ADAPTERS.clear()


def locate_executable(name: str) -> str | None:
    """Passively find an executable on PATH without spawning it."""
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        for ext in (".exe", ".cmd", ".bat", ".ps1"):
            candidate = shutil.which(f"{name}{ext}")
            if candidate:
                return candidate
    return None


def resolve_command(
    binary: str | Sequence[str], *, extra_args: Sequence[str] = ()
) -> list[str]:
    """Build an argv list without shell=True, handling Windows .ps1/.cmd/.bat wrappers."""
    tail = [str(arg) for arg in extra_args]
    if isinstance(binary, (list, tuple)):
        cmd = [str(part) for part in binary if str(part)]
        require(bool(cmd), "Executable command is empty.")
        return [*cmd, *tail]
    require(isinstance(binary, str) and bool(binary.strip()), "Executable unavailable.")
    if os.name == "nt":
        suffix = Path(binary).suffix.lower()
        if suffix == ".ps1":
            shell = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
            return [
                shell,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                binary,
                *tail,
            ]
        if suffix in (".cmd", ".bat"):
            comspec = os.environ.get("ComSpec") or shutil.which("cmd") or "cmd"
            return [comspec, "/c", binary, *tail]
    return [binary, *tail]


def sanitized_env(
    scratch_dir: str, extra: dict[str, str] | None = None
) -> dict[str, str]:
    """Create a minimal subprocess environment excluding Workshop API keys."""
    env: dict[str, str] = {}
    for key in _SAFE_ENV_KEYS:
        if key in os.environ:
            env[key] = os.environ[key]
    env["TEMP"] = scratch_dir
    env["TMP"] = scratch_dir
    env["TMPDIR"] = scratch_dir
    if extra:
        for k, v in extra.items():
            if isinstance(k, str) and isinstance(v, str):
                env[k] = v
    return env


def terminate_process_tree(proc: subprocess.Popen[Any] | None) -> None:
    """Forcefully terminate a child process and its descendants cleanly."""
    if proc is None:
        return
    pid = getattr(proc, "pid", None)
    if os.name == "nt":
        # Cancellation and context cleanup can both reach this point. A finished
        # Windows process no longer owns its PID, so never target it again.
        if proc.poll() is not None:
            return
        if isinstance(pid, int) and pid > 0:
            try:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(pid)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
        try:
            proc.kill()
        except OSError:
            pass
    else:
        if isinstance(pid, int) and pid > 0:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def append_bounded_utf8(
    chunks: list[str], total_bytes: int, addition: str, max_bytes: int
) -> tuple[str, int]:
    """Append up to max_bytes UTF-8 without splitting multibyte characters."""
    if not addition or total_bytes >= max_bytes:
        return "", total_bytes
    remaining = max_bytes - total_bytes
    encoded = addition.encode("utf-8", errors="replace")
    if len(encoded) <= remaining:
        chunks.append(addition)
        return addition, total_bytes + len(encoded)
    clipped = encoded[:remaining].decode("utf-8", errors="ignore")
    if clipped:
        chunks.append(clipped)
        total_bytes += len(clipped.encode("utf-8"))
    else:
        total_bytes = max_bytes
    return clipped, total_bytes


class JsonRpcError(RuntimeError):
    """Error returned by a JSON-RPC 2.0 peer."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        self.code = code
        self.message = clean_text(message, limit=600)
        self.data = data
        super().__init__(f"JSON-RPC error {code}: {self.message}")


class VisionUnavailable(ValueError):
    """A local capability or sign-in check failed before any image was sent."""


class CancelledError(RuntimeError):
    """Raised when an operation is cancelled via cancel_event."""


def _is_unsupported_rpc_error(exc: JsonRpcError) -> bool:
    msg_low = exc.message.lower()
    return exc.code == -32601 or any(
        tok in msg_low
        for tok in ("not supported", "unsupported", "unknown method", "method not found")
    )


class _TurnStreamState:
    """Shared bounded-chunk streaming, cancellation grace, and deadline tracking."""

    def __init__(self, on_delta: Callable[[str], None] | None = None) -> None:
        self.on_delta = on_delta
        self.chunks: list[str] = []
        self.total_bytes = 0
        self.usage: dict[str, Any] | None = None
        self.cancelled = False
        self.cancel_sent_at: float | None = None
        self.eof_seen = False

    def add_text(self, text: str) -> None:
        if not text:
            return
        kept, self.total_bytes = append_bounded_utf8(
            self.chunks, self.total_bytes, text, MAX_RESPONSE_TEXT_BYTES
        )
        if kept and self.on_delta is not None:
            self.on_delta(kept)

    def check_control(
        self,
        rpc: JsonRpcStdioClient,
        cancel_event: threading.Event | None,
        deadline: float,
        send_cancel: Callable[[], None],
        timeout_msg: str,
        *,
        on_grace_expire: Callable[[], None] | None = None,
    ) -> bool:
        """Return True when the loop should terminate after cancel grace expiry."""
        now = time.monotonic()
        if cancel_event is not None and cancel_event.is_set() and self.cancel_sent_at is None:
            self.cancelled = True
            self.cancel_sent_at = now
            send_cancel()

        if (
            self.cancel_sent_at is not None
            and (now - self.cancel_sent_at) >= CANCEL_GRACE_SECONDS
        ):
            rpc.terminate()
            if on_grace_expire is not None:
                on_grace_expire()
            return True

        if self.cancel_sent_at is None and now >= deadline:
            send_cancel()
            rpc.terminate()
            raise TimeoutError(timeout_msg)
        return False

    def wait_slice(self) -> float:
        wait = 0.05
        if self.cancel_sent_at is not None:
            elapsed = time.monotonic() - self.cancel_sent_at
            wait = min(wait, max(0.01, CANCEL_GRACE_SECONDS - elapsed))
        return wait

    def finish(
        self, rpc: JsonRpcStdioClient, engine_id: str, model: str | None
    ) -> dict[str, Any]:
        if self.cancelled:
            rpc.terminate()
        return {
            "text": "".join(self.chunks),
            "model": model,
            "engine": engine_id,
            "cancelled": self.cancelled,
            "usage": self.usage,
        }


class _BaseStdioEngineClient:
    """Shared lifecycle base for isolated stdio JSON-RPC subscription engines."""

    _engine_id: str = ""
    _display_name: str = ""
    _binary_name: str = ""
    _extra_args: tuple[str, ...] = ()
    _temp_prefix: str = "cad-engine-"

    def __init__(
        self,
        binary: str | Sequence[str] | None = None,
        *,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        self._binary = binary
        self._extra_env = dict(extra_env or {})
        self._rpc: JsonRpcStdioClient | None = None

    def _locate_binary(self) -> str | Sequence[str] | None:
        return locate_executable(self._binary_name)

    def _reverse_handler(
        self, _req_id: int | str, _method: str, _params: Any
    ) -> dict[str, Any]:
        return TOOL_REFUSAL_ERROR

    def _reset_state(self) -> None:
        pass

    def _cancelled_result(self, model: str | None) -> dict[str, Any]:
        return {
            "text": "",
            "model": model,
            "engine": self._engine_id,
            "cancelled": True,
            "usage": None,
        }

    def __enter__(self) -> _BaseStdioEngineClient:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def start(self) -> None:
        if self._rpc is not None:
            return
        resolved = self._binary if self._binary is not None else self._locate_binary()
        require(resolved is not None, f"{self._display_name} executable unavailable.")
        cmd = resolve_command(resolved, extra_args=self._extra_args)
        self._rpc = JsonRpcStdioClient(
            cmd,
            temp_prefix=self._temp_prefix,
            reverse_handler=self._reverse_handler,
            extra_env=self._extra_env,
        )
        self._rpc.start()

    def close(self) -> None:
        if self._rpc is not None:
            self._rpc.close()
            self._rpc = None
        self._reset_state()

    @property
    def malformed_lines(self) -> int:
        return self._rpc.malformed_lines if self._rpc is not None else 0

    @property
    def refused_requests(self) -> list[str]:
        return list(self._rpc.refused_requests) if self._rpc is not None else []


def _make_client(engine_id: str) -> _BaseStdioEngineClient:
    if engine_id == "opencode":
        from .acp import AcpClient

        return AcpClient()
    if engine_id == "codex":
        from .codex_engine import CodexAppServerClient

        return CodexAppServerClient()
    raise ValueError(f"Unsupported subscription engine: {engine_id}")


class JsonRpcStdioClient:
    """Thread-safe newline-delimited JSON-RPC 2.0 stdio subprocess client."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        temp_prefix: str = "cad-engine-",
        reverse_handler: Callable[[int | str, str, Any], dict[str, Any]] | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        self._command = list(command)
        self._temp_prefix = temp_prefix
        self._reverse_handler = reverse_handler
        self._extra_env = dict(extra_env or {})
        self._temp_dir: TemporaryDirectory[str] | None = None
        self.cwd: str = ""
        self._proc: subprocess.Popen[bytes] | None = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._notifications: queue.Queue[tuple[str, str | None, Any]] = queue.Queue()
        self._next_id = 1
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stderr_lines: deque[str] = deque(maxlen=32)
        self._closed = False
        self._image_echo = b""
        self.malformed_lines = 0
        self.refused_requests: list[str] = []

    @property
    def proc(self) -> subprocess.Popen[bytes] | None:
        return self._proc

    def __enter__(self) -> JsonRpcStdioClient:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def start(self) -> None:
        if self._proc is not None:
            return
        self._temp_dir = TemporaryDirectory(prefix=self._temp_prefix)
        self.cwd = self._temp_dir.name
        kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "cwd": self.cwd,
            "env": sanitized_env(self.cwd, self._extra_env),
        }
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        try:
            self._proc = subprocess.Popen(self._command, **kwargs)
        except Exception:
            self._cleanup_temp()
            raise
        self._stdout_thread = threading.Thread(
            target=self._read_stdout, name=f"{self._temp_prefix}stdout", daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr, name=f"{self._temp_prefix}stderr", daemon=True
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            while True:
                raw = proc.stderr.readline(MAX_LINE_BYTES)
                if not raw:
                    break
                text = clean_text(raw.decode("utf-8", errors="replace").strip(), limit=400)
                if text:
                    self._stderr_lines.append(text)
        except (OSError, ValueError):
            pass

    def expect_image_echo(self, encoded: str) -> None:
        """Allow the submitted image once per line, without widening the JSON limit."""
        self._image_echo = encoded.encode("ascii") if len(encoded) <= MAX_IMAGE_ECHO_BYTES else b""

    def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        try:
            while True:
                raw = proc.stdout.readline(MAX_LINE_BYTES + 1)
                if not raw:
                    break
                if len(raw) > MAX_LINE_BYTES:
                    # The first read can already be pending when the image is
                    # submitted. Read the allowance after that read completes.
                    echo = self._image_echo
                    if echo:
                        if not raw.endswith(b"\n"):
                            raw += proc.stdout.readline(len(echo))
                        raw = raw.replace(echo, b"", 1)
                    if len(raw) > MAX_LINE_BYTES:
                        # Drain the rest as one record. A suffix is never an
                        # independent response, even if it looks like JSON.
                        while raw and not raw.endswith(b"\n"):
                            raw = proc.stdout.readline(MAX_LINE_BYTES)
                        self.malformed_lines += 1
                        continue
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    self.malformed_lines += 1
                    continue
                if not isinstance(msg, dict):
                    self.malformed_lines += 1
                    continue
                msg_id = msg.get("id")
                method = msg.get("method")
                if msg_id is not None and isinstance(method, str):
                    self._handle_reverse_request(msg_id, method, msg.get("params"))
                elif msg_id is not None and "method" not in msg:
                    with self._pending_lock:
                        waiter = self._pending.pop(msg_id, None)
                    if waiter is not None:
                        waiter.put(msg)
                elif isinstance(method, str):
                    self._notifications.put(("notification", method, msg.get("params")))
        except (OSError, ValueError):
            pass
        finally:
            self._notifications.put(("eof", None, None))
            with self._pending_lock:
                waiters = list(self._pending.values())
                self._pending.clear()
            for waiter in waiters:
                waiter.put({"_eof": True})

    def _handle_reverse_request(
        self, req_id: int | str, method: str, params: Any
    ) -> None:
        self.refused_requests.append(method)
        if self._reverse_handler is not None:
            body = self._reverse_handler(req_id, method, params)
        else:
            body = TOOL_REFUSAL_ERROR
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id}
        if "error" in body:
            reply["error"] = body["error"]
        else:
            reply["result"] = body.get("result")
        self._write_json(reply)

    def _write_json(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or self._closed:
            return
        data = (
            json.dumps(payload, allow_nan=False, ensure_ascii=False) + "\n"
        ).encode("utf-8")
        with self._write_lock:
            if proc.stdin.closed:
                return
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass

    def send_request(
        self, method: str, params: dict[str, Any] | None = None
    ) -> tuple[int, queue.Queue[dict[str, Any]]]:
        """Send a JSON-RPC request asynchronously and return (id, response_queue)."""
        if self._proc is None:
            self.start()
        waiter: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        with self._pending_lock:
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = waiter
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        self._write_json(payload)
        return req_id, waiter

    def wait_response(
        self,
        req_id: int,
        waiter: queue.Queue[dict[str, Any]],
        *,
        timeout: float = 30.0,
        cancel_event: threading.Event | None = None,
    ) -> Any:
        """Wait for a response on an already-sent request."""
        deadline = time.monotonic() + max(0.1, float(timeout))
        while True:
            if cancel_event is not None and cancel_event.is_set():
                with self._pending_lock:
                    self._pending.pop(req_id, None)
                raise CancelledError("Turn cancelled.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                with self._pending_lock:
                    self._pending.pop(req_id, None)
                raise TimeoutError(f"Timed out waiting for JSON-RPC response ({req_id}).")
            try:
                msg = waiter.get(timeout=min(0.05, remaining))
                break
            except queue.Empty:
                continue
        if msg.get("_eof"):
            detail = self.stderr_summary()
            raise ValueError(
                f"Engine subprocess closed stdout unexpectedly.{f' {detail}' if detail else ''}"
            )
        if "error" in msg and msg["error"] is not None:
            err = msg["error"]
            if isinstance(err, dict):
                raise JsonRpcError(
                    int(err.get("code", -32000)),
                    str(err.get("message", "JSON-RPC error")),
                    err.get("data"),
                )
            raise JsonRpcError(-32000, str(err))
        return msg.get("result")

    def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
        cancel_event: threading.Event | None = None,
    ) -> Any:
        req_id, waiter = self.send_request(method, params)
        return self.wait_response(
            req_id, waiter, timeout=timeout, cancel_event=cancel_event
        )

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if self._proc is None:
            self.start()
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        self._write_json(payload)

    def poll_notification(
        self, timeout: float = 0.05
    ) -> tuple[str, str | None, Any] | None:
        try:
            return self._notifications.get(timeout=timeout)
        except queue.Empty:
            return None

    def stderr_summary(self) -> str:
        if not self._stderr_lines:
            return ""
        return clean_text(" | ".join(list(self._stderr_lines)[-4:]), limit=400)

    def terminate(self) -> None:
        """Immediately terminate the underlying process tree."""
        terminate_process_tree(self._proc)

    def _cleanup_temp(self) -> None:
        if self._temp_dir is not None:
            try:
                self._temp_dir.cleanup()
            except OSError:
                pass
            self._temp_dir = None

    def close(self) -> None:
        self._closed = True
        proc = self._proc
        if proc is not None:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            terminate_process_tree(proc)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self._proc = None
        for thread in (self._stdout_thread, self._stderr_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=1.0)
        self._stdout_thread = None
        self._stderr_thread = None
        self._image_echo = b""
        self._cleanup_temp()


def _probe_binary_version(engine_id: str, binary: str) -> str | None:
    """Run a passive, cached, bounded `--version` check (never starts acp/app-server)."""
    try:
        st = Path(binary).stat()
        key = (engine_id, binary, int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        key = (engine_id, binary, None, None)

    with _CACHE_LOCK:
        if key in _VERSION_CACHE:
            return _VERSION_CACHE[key]

    version_str: str | None = None
    try:
        cmd = resolve_command(binary, extra_args=("--version",))
        with TemporaryDirectory(prefix=f"cad-ver-{engine_id}-") as tmp:
            kwargs: dict[str, Any] = {
                "cwd": tmp,
                "env": sanitized_env(tmp),
                "stdin": subprocess.DEVNULL,
                "capture_output": True,
                "timeout": VERSION_TIMEOUT_SECONDS,
                "check": False,
            }
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                kwargs["start_new_session"] = True
            proc = subprocess.run(cmd, **kwargs)
        raw = (proc.stdout or proc.stderr or b"").decode("utf-8", errors="replace").strip()
        if proc.returncode == 0 and raw:
            first = raw.splitlines()[0].strip()
            match = _VERSION_RE.search(first)
            version_str = match[1] if match else clean_text(first, limit=64)
    except (OSError, subprocess.SubprocessError, ValueError):
        version_str = None

    with _CACHE_LOCK:
        _VERSION_CACHE[key] = version_str
    return version_str


def discover_engines(
    *,
    demo: bool = False,
    default_ollama: str | None = None,
    providers: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Passive discovery ONLY (shutil.which + cached --version; never starts servers)."""
    if providers is None:
        from . import agent

        providers = agent._legacy_options(demo=demo, default_ollama=default_ollama)[
            "providers"
        ]
    legacy_by_id = {
        row["id"]: row for row in providers if isinstance(row, dict) and "id" in row
    }
    with _CACHE_LOCK:
        cached_models = {k: dict(v) for k, v in _MODEL_CACHE.items()}

    rows: dict[str, dict[str, Any]] = {}

    off = legacy_by_id["offline"]
    rows["offline"] = {
        "id": "offline",
        "name": off["name"],
        "category": "local",
        "auth_route": "Local",
        "installed": True,
        "ready": True,
        "remote": False,
        "version": None,
        "models": [],
        "default_model": "",
        "detail": off["detail"],
        "setup_hint": "",
    }

    sub_meta = {
        "opencode": (
            "OpenCode",
            "Runs OpenCode ACP over isolated stdio using your configured OpenCode providers or ChatGPT subscription.",
            "Install OpenCode (`opencode`) and sign in locally before probing models.",
        ),
        "codex": (
            "Codex CLI",
            "Runs native Codex app-server over isolated stdio using your local Codex ChatGPT sign-in.",
            "Install Codex CLI (`codex`) and sign in with ChatGPT before probing models.",
        ),
    }
    for eid in SUBSCRIPTION_ENGINES:
        display_name, ready_detail, missing_hint = sub_meta[eid]
        binary = locate_executable(eid)
        installed = bool(binary)
        version = _probe_binary_version(eid, binary) if binary else None
        ready = (not demo) and installed
        cached = cached_models.get(eid) if not demo else None
        models = list(cached.get("models", [])) if cached else []
        default_model = str(cached.get("default_model") or "") if cached else ""
        if demo:
            detail = (
                f"{display_name} subscription engines are disabled in --demo sessions. "
                "Start without --demo to connect."
            )
            setup_hint = "Start Studio without --demo."
        elif not installed:
            detail = f"{display_name} executable was not found on PATH."
            setup_hint = missing_hint
        else:
            detail = ready_detail
            setup_hint = ""
        auth_route = (
            str(cached.get("auth_route"))
            if cached and cached.get("auth_route") in ("Subscription", "Unknown")
            else ("Subscription" if installed else "Unknown")
        )
        rows[eid] = {
            "id": eid,
            "name": display_name,
            "category": "subscription",
            "auth_route": auth_route,
            "installed": installed,
            "ready": ready,
            "remote": True,
            "version": version,
            "models": models,
            "default_model": default_model,
            "detail": detail,
            "setup_hint": setup_hint,
        }

    for eid in ("openai", "gemini", "anthropic", "openrouter"):
        info = legacy_by_id[eid]
        ready = bool(info["ready"])
        rows[eid] = {
            "id": eid,
            "name": info["name"],
            "category": "api_key",
            "auth_route": "API key",
            "installed": True,
            "ready": ready,
            "remote": True,
            "version": None,
            "models": list(info.get("models") or []),
            "default_model": str(info.get("default_model") or ""),
            "detail": info["detail"],
            "setup_hint": (
                "Start Studio without --demo and save an API key in Settings → API keys."
                if demo
                else ("" if ready else "Save an API key in Settings → API keys.")
            ),
        }

    ol = legacy_by_id["ollama"]
    ol_bin = locate_executable("ollama")
    ol_installed = bool(ol_bin)
    ol_version = _probe_binary_version("ollama", ol_bin) if ol_bin else None
    rows["ollama"] = {
        "id": "ollama",
        "name": ol["name"],
        "category": "local_model",
        "auth_route": "Local",
        "installed": ol_installed,
        "ready": bool(ol["ready"]),
        "remote": False,
        "version": ol_version,
        "models": list(ol.get("models") or []),
        "default_model": str(ol.get("default_model") or ""),
        "detail": ol["detail"],
        "setup_hint": (
            "" if ol_installed else "Install Ollama and pull a local model:tag."
        ),
    }

    return [rows[eid] for eid in ENGINE_ORDER]


def probe_engine_models(engine_id: str, *, demo: bool = False) -> dict[str, Any]:
    """Actively probe available models for a subscription engine in an empty temp dir."""
    require(not demo, "Probing subscription engines is disabled in demo mode.")
    require(
        engine_id in SUBSCRIPTION_ENGINES,
        f"Unsupported subscription engine: {engine_id}",
    )
    try:
        with _make_client(engine_id) as client:
            info = client.list_models()
        models = [str(m) for m in info.get("models", []) if isinstance(m, str) and m]
        compatible = info.get("vision_models")
        vision_models = (
            [m for m in models if m in compatible] if isinstance(compatible, list) else None
        )
        raw_labels = info.get("model_labels")
        model_labels: dict[str, str] = {}
        if isinstance(raw_labels, dict):
            for k, v in raw_labels.items():
                if isinstance(k, str) and k and isinstance(v, str) and v.strip():
                    model_labels[k] = clean_text(v.strip(), limit=120)
        default_model = str(info.get("default_model") or (models[0] if models else ""))
        auth_route = (
            info.get("auth_route")
            if info.get("auth_route") in ("Subscription", "Unknown")
            else "Subscription"
        )
        ok = bool(info.get("ok", True))
        detail = clean_text(info.get("detail") or "Connected.", limit=400)
        if ok:
            with _CACHE_LOCK:
                _MODEL_CACHE[engine_id] = {
                    "models": list(models),
                    "model_labels": dict(model_labels),
                    "default_model": default_model,
                    "auth_route": auth_route,
                }
        return {
            "engine": engine_id,
            "ok": ok,
            "models": models,
            "vision_models": vision_models,
            "model_labels": model_labels,
            "default_model": default_model,
            "auth_route": auth_route if ok else "Unknown",
            "detail": detail,
        }
    except (OSError, ValueError, RuntimeError, TimeoutError, subprocess.SubprocessError) as exc:
        return {
            "engine": engine_id,
            "ok": False,
            "models": [],
            "model_labels": {},
            "default_model": "",
            "auth_route": "Unknown",
            "detail": clean_text(str(exc), limit=400),
        }


def register_scripted_adapter(engine_id: str, adapter: Any) -> None:
    """Register (or clear when None) a test-only scripted adapter for an engine_id."""
    require(
        isinstance(engine_id, str) and bool(engine_id.strip()),
        "Provide a valid engine_id.",
    )
    with _CACHE_LOCK:
        if adapter is None:
            _SCRIPTED_ADAPTERS.pop(engine_id, None)
        else:
            _SCRIPTED_ADAPTERS[engine_id] = adapter


def _normalize_turn_result(
    engine_id: str, raw: Any, *, model: str | None = None
) -> dict[str, Any]:
    if isinstance(raw, str):
        return {
            "text": raw,
            "model": model,
            "engine": engine_id,
            "cancelled": False,
            "usage": None,
        }
    require(isinstance(raw, dict), "Engine adapter must return a dict or string.")
    usage = raw.get("usage")
    return {
        "text": str(raw.get("text") or ""),
        "model": raw.get("model") if raw.get("model") is not None else model,
        "engine": str(raw.get("engine") or engine_id),
        "cancelled": bool(raw.get("cancelled", False)),
        "usage": usage if isinstance(usage, dict) else None,
    }


def run_engine_turn(
    engine_id: str,
    prompt: str,
    *,
    image_png: bytes | None = None,
    model: str | None = None,
    on_delta: Callable[[str], None] | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Execute one isolated turn against a subscription engine or scripted adapter."""
    with _CACHE_LOCK:
        adapter = _SCRIPTED_ADAPTERS.get(engine_id)

    if cancel_event is not None and cancel_event.is_set():
        return {
            "text": "",
            "model": model,
            "engine": engine_id,
            "cancelled": True,
            "usage": None,
        }

    options: dict[str, Any] = {
        "model": model,
        "on_delta": on_delta,
        "cancel_event": cancel_event,
        "timeout": timeout,
    }
    if image_png is not None:
        options["image_png"] = image_png

    if adapter is not None:
        raw = getattr(adapter, "run_turn", adapter)(prompt, **options)
    else:
        with _make_client(engine_id) as client:
            raw = client.run_turn(prompt, **options)
    return _normalize_turn_result(engine_id, raw, model=model)


class _TurnRecord:
    def __init__(self, turn_id: str, scope_key: str) -> None:
        self.turn_id = turn_id
        self.scope_key = scope_key
        self.cancel_event = threading.Event()
        self.status = "running"
        self.events: list[dict[str, Any]] = []
        self.base_offset = 0
        self.text_bytes = 0
        self.result: dict[str, Any] | None = None
        self.error: str | None = None
        self.expires_at = time.monotonic() + TURN_EXPIRY_SECONDS
        self.thread: threading.Thread | None = None


class TurnManager:
    """Manage background engine turns with bounded cursor-polled events and cancellation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._turns: dict[str, _TurnRecord] = {}

    def _prune_expired_locked(self) -> None:
        now = time.monotonic()
        expired = [
            tid
            for tid, rec in self._turns.items()
            if rec.status != "running" and rec.expires_at <= now
        ]
        for tid in expired:
            self._turns.pop(tid, None)

    def _append_event_locked(self, rec: _TurnRecord, raw_ev: Any) -> None:
        if isinstance(raw_ev, str):
            ev: dict[str, Any] = {"type": "delta", "text": raw_ev}
        elif isinstance(raw_ev, dict):
            ev = dict(raw_ev)
        else:
            ev = {"type": "status", "detail": str(raw_ev)}

        kind = ev.pop("kind", None)
        ev_type = str(ev.get("type") or kind or "status")
        if ev_type not in ("delta", "status", "done", "error", "cancelled"):
            ev_type = "status"

        normalized: dict[str, Any] = {"type": ev_type, "ts": time.time()}
        if "text" in ev and ev["text"] is not None:
            text_val = str(ev["text"])
            if ev_type == "delta":
                kept_chunks: list[str] = []
                text_val, rec.text_bytes = append_bounded_utf8(
                    kept_chunks, rec.text_bytes, text_val, MAX_TURN_TEXT_BYTES
                )
                if not text_val:
                    return
            normalized["text"] = text_val
        for key in ("detail", "message", "phase", "engine", "model", "error"):
            if key in ev and ev[key] is not None:
                normalized[key] = clean_text(ev[key], limit=1000)
        for key in ("result", "usage", "cancelled"):
            if key in ev and ev[key] is not None:
                normalized[key] = ev[key]

        if ev_type == "done":
            if isinstance(ev.get("result"), dict):
                rec.result = ev["result"]
            rec.status = "done"
        elif ev_type == "error":
            rec.error = str(
                normalized.get("error") or normalized.get("message") or "Turn failed."
            )
            rec.status = "error"
        elif ev_type == "cancelled":
            rec.status = "cancelled"

        if len(rec.events) >= MAX_TURN_EVENTS:
            rec.events.pop(0)
            rec.base_offset += 1
        rec.events.append(normalized)
        rec.expires_at = time.monotonic() + TURN_EXPIRY_SECONDS

    def start_turn(
        self,
        scope_key: str,
        fn: Callable[[Callable[[Any], None], threading.Event], Any],
    ) -> str:
        """Start an isolated background turn calling fn(emit, cancel_event)."""
        turn_id = secrets.token_urlsafe(18)
        rec = _TurnRecord(turn_id, str(scope_key or "default"))

        def emit(ev: Any) -> None:
            with self._lock:
                self._append_event_locked(rec, ev)

        def runner() -> None:
            try:
                res = fn(emit, rec.cancel_event)
                with self._lock:
                    if rec.status == "running":
                        cancelled = rec.cancel_event.is_set() or (
                            isinstance(res, dict) and bool(res.get("cancelled"))
                        )
                        rec.result = (
                            res
                            if isinstance(res, dict)
                            else ({"text": str(res)} if res is not None else None)
                        )
                        if cancelled:
                            self._append_event_locked(
                                rec, {"type": "cancelled", "result": rec.result}
                            )
                        else:
                            self._append_event_locked(
                                rec, {"type": "done", "result": rec.result}
                            )
                    rec.expires_at = time.monotonic() + TURN_EXPIRY_SECONDS
            except Exception as exc:
                err_msg = clean_text(str(exc) or exc.__class__.__name__, limit=600)
                with self._lock:
                    if rec.cancel_event.is_set():
                        rec.status = "cancelled"
                        rec.error = err_msg
                        if not any(e["type"] == "cancelled" for e in rec.events):
                            self._append_event_locked(
                                rec, {"type": "cancelled", "detail": err_msg}
                            )
                    else:
                        rec.status = "error"
                        rec.error = err_msg
                        if not any(e["type"] == "error" for e in rec.events):
                            self._append_event_locked(
                                rec, {"type": "error", "message": err_msg}
                            )
                    rec.expires_at = time.monotonic() + TURN_EXPIRY_SECONDS

        thread = threading.Thread(
            target=runner, name=f"cad-turn-{turn_id[:8]}", daemon=True
        )
        rec.thread = thread
        with self._lock:
            self._prune_expired_locked()
            self._turns[turn_id] = rec
        thread.start()
        return turn_id

    def poll_events(self, turn_id: str, cursor: int = 0) -> dict[str, Any]:
        """Return events since cursor and current status/result for turn_id."""
        with self._lock:
            self._prune_expired_locked()
            rec = self._turns.get(turn_id)
            require(rec is not None, "Unknown or expired turn.")
            idx = max(0, int(cursor) - rec.base_offset)
            slice_events = [dict(ev) for ev in rec.events[idx:]]
            next_cursor = rec.base_offset + len(rec.events)
            return {
                "turn_id": rec.turn_id,
                "status": rec.status,
                "events": slice_events,
                "cursor": next_cursor,
                "result": dict(rec.result) if isinstance(rec.result, dict) else rec.result,
                "error": rec.error,
            }

    def interrupt_turn(self, turn_id: str) -> dict[str, Any]:
        """Signal cancel_event on a running turn."""
        with self._lock:
            self._prune_expired_locked()
            rec = self._turns.get(turn_id)
            require(rec is not None, "Unknown or expired turn.")
            was_running = rec.status == "running"
            rec.cancel_event.set()
            return {
                "turn_id": rec.turn_id,
                "status": rec.status,
                "interrupted": was_running or rec.status == "cancelled",
            }

    def close_all(self, timeout: float = 6.0) -> None:
        """Signal cancellation on all running turns and wait for cleanup."""
        with self._lock:
            threads: list[threading.Thread] = []
            for rec in self._turns.values():
                rec.cancel_event.set()
                if rec.thread is not None and rec.thread.is_alive():
                    threads.append(rec.thread)
        deadline = time.monotonic() + max(0.0, float(timeout))
        for thread in threads:
            remaining = max(0.0, deadline - time.monotonic())
            thread.join(timeout=remaining)
