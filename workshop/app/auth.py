"""Self-hosted authentication, session cookies, proxy identity, event hub, and project locks."""

import base64
import copy
import getpass
import hashlib
import ipaddress
import json
import os
import queue
import secrets
import threading
import time
import urllib.parse
import warnings
from contextlib import contextmanager
from pathlib import Path

from ..parts.catalog import require
from ..review import records

COOKIE_NAME = "cad_session"
_MIN_PASSPHRASE_LENGTH = 8
_MAX_PASSPHRASE_LENGTH = 4096
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SALT_BYTES = 16
_MAX_EVENT_QUEUE = 64


def _auth_file(root: Path) -> Path:
    return Path(root) / ".cad" / "auth" / "passphrase.json"


def _check_existing_regular(path: Path, *, directory: bool = False) -> bool:
    if path.exists() or path.is_symlink() or path.is_junction():
        records.regular(path, directory=directory)
        return True
    return False


def _ensure_regular_dir(path: Path) -> Path:
    if not _check_existing_regular(path, directory=True):
        path.mkdir(mode=0o700)
    records.regular(path, directory=True)
    return path


def _load_passphrase_record(root: Path) -> tuple[int, int, int, int, bytes, bytes] | None:
    root_path = Path(root)
    if not _check_existing_regular(root_path, directory=True):
        return None
    cad_dir = root_path / ".cad"
    if not _check_existing_regular(cad_dir, directory=True):
        return None
    auth_dir = cad_dir / "auth"
    if not _check_existing_regular(auth_dir, directory=True):
        return None
    target = auth_dir / "passphrase.json"
    if not _check_existing_regular(target, directory=False):
        return None
    try:
        raw = target.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    if (
        data.get("schema") != 1
        or data.get("algorithm") != "scrypt"
        or type(data.get("n")) is not int
        or type(data.get("r")) is not int
        or type(data.get("p")) is not int
        or type(data.get("dklen")) is not int
    ):
        return None
    n, r, p, dklen = data["n"], data["r"], data["p"], data["dklen"]
    if not (1024 <= n <= 262144 and 1 <= r <= 16 and 1 <= p <= 8 and 16 <= dklen <= 128):
        return None
    salt_b64 = data.get("salt")
    hash_b64 = data.get("hash")
    if not isinstance(salt_b64, str) or not isinstance(hash_b64, str):
        return None
    try:
        salt = base64.b64decode(salt_b64.encode("ascii"), validate=True)
        expected = base64.b64decode(hash_b64.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        return None
    if len(salt) != _SALT_BYTES or len(expected) != dklen:
        return None
    return n, r, p, dklen, salt, expected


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


def has_passphrase(root: Path) -> bool:
    """Return True if a valid owner passphrase hash is stored in root."""
    return _load_passphrase_record(root) is not None


def set_passphrase(root: Path, passphrase: str) -> None:
    """Hash and store the owner passphrase in root/.cad/auth/passphrase.json (mode 0600)."""
    require(
        isinstance(passphrase, str)
        and _MIN_PASSPHRASE_LENGTH <= len(passphrase) <= _MAX_PASSPHRASE_LENGTH
        and "\x00" not in passphrase,
        f"Passphrase must be between {_MIN_PASSPHRASE_LENGTH} and {_MAX_PASSPHRASE_LENGTH} characters.",
    )
    root_path = Path(root)
    records.regular(root_path, directory=True)
    cad_dir = _ensure_regular_dir(root_path / ".cad")
    auth_dir = _ensure_regular_dir(cad_dir / "auth")
    target = auth_dir / "passphrase.json"
    _check_existing_regular(target, directory=False)

    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
        maxmem=max(32 * 1024 * 1024, 256 * _SCRYPT_R * _SCRYPT_N),
    )
    record = {
        "schema": 1,
        "algorithm": "scrypt",
        "n": _SCRYPT_N,
        "r": _SCRYPT_R,
        "p": _SCRYPT_P,
        "dklen": _SCRYPT_DKLEN,
        "salt": base64.b64encode(salt).decode("ascii"),
        "hash": base64.b64encode(digest).decode("ascii"),
    }
    _write_atomic_0600(target, (json.dumps(record, indent=2) + "\n").encode("utf-8"))


def verify_passphrase(root: Path, passphrase: str) -> bool:
    """Verify passphrase against the stored scrypt hash in constant time."""
    if (
        not isinstance(passphrase, str)
        or not passphrase
        or len(passphrase) > _MAX_PASSPHRASE_LENGTH
        or "\x00" in passphrase
    ):
        return False
    record = _load_passphrase_record(root)
    if record is None:
        return False
    n, r, p, dklen, salt, expected = record
    derived = hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=dklen,
        maxmem=max(32 * 1024 * 1024, 256 * r * n),
    )
    return secrets.compare_digest(derived, expected)


def clear_passphrase(root: Path) -> bool:
    """Remove the stored passphrase file if present. Returns True if removed."""
    root_path = Path(root)
    if not _check_existing_regular(root_path, directory=True):
        return False
    cad_dir = root_path / ".cad"
    if not _check_existing_regular(cad_dir, directory=True):
        return False
    auth_dir = cad_dir / "auth"
    if not _check_existing_regular(auth_dir, directory=True):
        return False
    target = auth_dir / "passphrase.json"
    if not _check_existing_regular(target, directory=False):
        return False
    target.unlink()
    return True


class SessionCookieStore:
    """In-memory HttpOnly session cookie store with TTL and revocation."""

    def __init__(self, *, ttl_seconds: int = 86400, secure: bool = False) -> None:
        require(
            type(ttl_seconds) is int and ttl_seconds > 0,
            "Session TTL must be a positive integer number of seconds.",
        )
        self.ttl_seconds = ttl_seconds
        self.secure = bool(secure)
        self._lock = threading.Lock()
        self._sessions: dict[str, tuple[str, float]] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [sid for sid, (_, exp) in self._sessions.items() if now >= exp]
        for sid in expired:
            self._sessions.pop(sid, None)

    def _cookie_attributes(self, max_age: int) -> str:
        parts = [f"Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={max_age}"]
        if self.secure:
            parts.append("Secure")
        return "; ".join(parts)

    def issue(self, subject: str = "owner") -> tuple[str, str]:
        require(
            isinstance(subject, str)
            and bool(subject.strip())
            and "\r" not in subject
            and "\n" not in subject
            and "\x00" not in subject,
            "Session subject must be a non-empty single-line string.",
        )
        sid = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            self._sessions[sid] = (subject, now + self.ttl_seconds)
        header = f"{COOKIE_NAME}={sid}; {self._cookie_attributes(self.ttl_seconds)}"
        return sid, header

    def clear_header(self) -> str:
        return f"{COOKIE_NAME}=; {self._cookie_attributes(0)}"

    def parse_cookie(self, cookie_header: str | None) -> str | None:
        if not isinstance(cookie_header, str) or not cookie_header:
            return None
        for part in cookie_header.split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name == COOKIE_NAME:
                cleaned = value.strip().strip('"')
                return cleaned or None
        return None

    def verify(self, cookie_header: str | None) -> str | None:
        sid = self.parse_cookie(cookie_header)
        if not sid:
            return None
        now = time.monotonic()
        with self._lock:
            entry = self._sessions.get(sid)
            if entry is None:
                return None
            subject, expires_at = entry
            if now >= expires_at:
                self._sessions.pop(sid, None)
                return None
            return subject

    def revoke(self, cookie_header: str | None) -> None:
        sid = self.parse_cookie(cookie_header)
        if not sid:
            return
        with self._lock:
            self._sessions.pop(sid, None)


def _peer_is_trusted(
    peer_ip: str, trusted_proxies: tuple[str, ...] | list[str]
) -> bool:
    if not isinstance(peer_ip, str) or not peer_ip.strip() or not trusted_proxies:
        return False
    try:
        peer_addr = ipaddress.ip_address(peer_ip.strip())
    except ValueError:
        return False
    for raw_proxy in trusted_proxies:
        if not isinstance(raw_proxy, str) or not raw_proxy.strip():
            continue
        net = ipaddress.ip_network(raw_proxy.strip(), strict=False)
        if peer_addr.version == net.version and peer_addr in net:
            return True
        if (
            isinstance(peer_addr, ipaddress.IPv6Address)
            and peer_addr.ipv4_mapped is not None
            and net.version == 4
            and peer_addr.ipv4_mapped in net
        ):
            return True
    return False


def trusted_identity(
    headers,
    peer_ip: str,
    trusted_proxies: tuple[str, ...] | list[str],
    identity_header: str = "Tailscale-User-Login",
) -> str | None:
    """Extract an identity header only when peer_ip matches trusted_proxies."""
    if (
        not headers
        or not isinstance(identity_header, str)
        or not identity_header.strip()
    ):
        return None
    if not _peer_is_trusted(peer_ip, trusted_proxies):
        return None

    target = identity_header.strip().lower()
    if hasattr(headers, "get_all"):
        matches = []
        for k, v in headers.items():
            if isinstance(k, str) and k.lower() == target:
                matches.append(v)
        if len(matches) != 1:
            return None
        raw = matches[0]
    elif hasattr(headers, "items"):
        matches = [
            v
            for k, v in headers.items()
            if isinstance(k, str) and k.lower() == target
        ]
        if len(matches) != 1:
            return None
        raw = matches[0]
    elif hasattr(headers, "get"):
        raw = headers.get(identity_header)
    else:
        return None

    if not isinstance(raw, str):
        return None
    if "\r" in raw or "\n" in raw or "\x00" in raw:
        return None
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 256 or not cleaned.isprintable():
        return None
    return cleaned


def parse_public_origin(origin: str) -> tuple[str, str]:
    """Validate an http/https public origin and return (scheme, lowercase_netloc)."""
    require(
        isinstance(origin, str)
        and bool(origin)
        and not any(ch.isspace() for ch in origin)
        and "?" not in origin
        and "#" not in origin,
        "Origin must be a bare http:// or https:// origin without spaces, query, or fragment.",
    )
    parts = urllib.parse.urlsplit(origin)
    scheme = parts.scheme.lower()
    require(
        scheme in ("http", "https"),
        "Origin scheme must be http or https.",
    )
    require(
        parts.username is None
        and parts.password is None
        and "@" not in parts.netloc
        and bool(parts.hostname),
        "Origin must include a host and must not include userinfo.",
    )
    require(
        parts.path == "" and parts.query == "" and parts.fragment == "",
        "Origin must not include a path, query, or fragment.",
    )
    _ = parts.port  # Validates numeric port in 0..65535 when present.
    return scheme, parts.netloc.lower()


class EventHub:
    """Thread-safe pub-sub hub for SSE event delivery."""

    def __init__(self, max_subscribers: int = 32) -> None:
        require(
            type(max_subscribers) is int and max_subscribers >= 1,
            "max_subscribers must be a positive integer.",
        )
        self.max_subscribers = max_subscribers
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue] = set()

    def subscribe(self) -> queue.Queue:
        with self._lock:
            require(
                len(self._subscribers) < self.max_subscribers,
                "Too many event subscribers.",
            )
            q: queue.Queue = queue.Queue(maxsize=_MAX_EVENT_QUEUE)
            self._subscribers.add(q)
            return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish(self, event_type: str, payload: dict) -> int:
        require(
            isinstance(event_type, str)
            and bool(event_type.strip())
            and "\r" not in event_type
            and "\n" not in event_type,
            "event_type must be a non-empty single-line string.",
        )
        require(isinstance(payload, dict), "Event payload must be a dict.")
        event = {"type": event_type, "payload": copy.deepcopy(payload)}
        with self._lock:
            targets = list(self._subscribers)
        delivered = 0
        for q in targets:
            try:
                q.put_nowait(event)
                delivered += 1
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(event)
                    delivered += 1
                except queue.Full:
                    pass
        return delivered


class ProjectLocks:
    """Per-project threading.Lock registry."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    @contextmanager
    def acquire(self, project_name: str):
        require(
            isinstance(project_name, str) and bool(project_name),
            "project_name must be a non-empty string.",
        )
        with self._guard:
            lock = self._locks.get(project_name)
            if lock is None:
                lock = threading.Lock()
                self._locks[project_name] = lock
        with lock:
            yield lock


def register(sub) -> None:
    parser = sub.add_parser("auth", help="manage self-hosted server authentication")
    actions = parser.add_subparsers(dest="action", required=True)
    for name, help_text in (
        ("set-passphrase", "set or replace the owner passphrase using a hidden prompt"),
        ("status", "show whether an owner passphrase is configured"),
        ("clear", "remove the configured owner passphrase"),
    ):
        cmd = actions.add_parser(name, help=help_text, allow_abbrev=False)
        cmd.add_argument("--json", action="store_true", help="print JSON output")


def run(args) -> int:
    import sys

    from .. import core

    root = core.data_root()
    action = args.action
    if action == "set-passphrase":
        require(
            sys.stdin.isatty(),
            "Use an interactive terminal to set the owner passphrase.",
        )
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                passphrase = getpass.getpass("New owner passphrase (hidden): ")
            except (getpass.GetPassWarning, EOFError, OSError):
                raise ValueError("Hidden input unavailable.") from None
        set_passphrase(root, passphrase)
        result = {"ok": True, "configured": True}
        human = "Owner passphrase saved."
    elif action == "status":
        configured = has_passphrase(root)
        result = {"ok": True, "configured": configured}
        human = (
            "Owner passphrase configured."
            if configured
            else "No owner passphrase configured."
        )
    elif action == "clear":
        cleared = clear_passphrase(root)
        result = {"ok": True, "configured": False, "cleared": cleared}
        human = (
            "Owner passphrase cleared."
            if cleared
            else "No owner passphrase configured."
        )
    else:
        raise ValueError("Choose an auth action.")

    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
    else:
        print(human)
    return 0
