"""Opt-in Supabase cloud sync for portable CAD Workshop data."""

from __future__ import annotations

import argparse
import base64
import ctypes as ct
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from . import core
from .arsenal import schema as arsenal_schema
from .arsenal import store as arsenal_store
from .catalog import ledger as catalog_ledger
from .catalog import records as catalog_records

SCHEMA_VERSION = 1
BUCKET_NAME = "cad-packets"
KEYCHAIN_SERVICE = "CAD Workshop Cloud Sync"
CONFIG_FILENAME = "cloud_sync.json"
STATE_FILENAME = "cloud_sync_state.json"
TOKEN_FILENAME = "cloud_sync.token"
MAX_CONFIG_BYTES = 262_144
MAX_STATE_BYTES = 16_777_216
MAX_SOURCE_BYTES = 4_194_304
MAX_PACKET_BYTES = 52_428_800  # 50 MiB Supabase standard object limit
HTTP_TIMEOUT_SECONDS = 30

_REV_DIR_RE = re.compile(r"^[a-z]+-\d{8}-\d{6}-\d{6}Z$")
_USER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_PACKET_KEY_RE = re.compile(r"^(?:review\.svg|[A-Za-z0-9][A-Za-z0-9_.-]{0,60}\.glb)$")
_SRC_PART_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_. -]{0,127}$")
_WINDOWS_RESERVED_RE = re.compile(r"^(?:con|prn|aux|nul|com[0-9]|lpt[0-9])$", re.IGNORECASE)

# Reject accidental credentials or machine-specific paths before any network transfer.
_HOST_PATH_RE = re.compile(
    r"(?:[A-Z]:[\\/]+Users[\\/]+|/(?:Users|home|workspace)/)[\w.-]+",
    re.IGNORECASE,
)
_SECRET_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_|github_pat_|sk-proj-|sk-ant-|sk-or-|sbp_|sb_secret_)[\w-]{12,}"
    r"|\bAKIA[A-Z0-9]{16}\b"
    r"|\bAIza[0-9A-Za-z_-]{20,}\b"
)

EMPTY_CATALOG_HASH = hashlib.sha256(b"[]").hexdigest()


class CloudSyncError(ValueError):
    """Base error for opt-in cloud sync failures."""

    def __init__(self, message: str, *, status: str = "error", extra: dict | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra or {}

    def to_dict(self) -> dict:
        return {"ok": False, "status": self.status, "error": self.message, **self.extra}


class CloudSyncConflictError(CloudSyncError):
    """Raised when local and remote state diverged from the synced baseline."""

    def __init__(self, conflicts: list[dict]):
        summary = ", ".join(f"{c['kind']}:{c['id']}" for c in conflicts[:5])
        if len(conflicts) > 5:
            summary += f" (+{len(conflicts) - 5} more)"
        message = (
            f"Sync conflict detected on {len(conflicts)} item(s) ({summary}). "
            "No local or remote data was overwritten. "
            "Re-run with --resolve local or --resolve remote."
        )
        super().__init__(
            message,
            status="conflict",
            extra={"conflicts": conflicts},
        )
        self.conflicts = conflicts


class CloudSyncPausedError(CloudSyncError):
    """Raised on Supabase HTTP 540 / 503 auto-pause or service unavailability."""

    def __init__(self, code: int, detail: str = ""):
        suffix = f" ({detail})" if detail else ""
        message = (
            f"Supabase project appears paused or temporarily unavailable (HTTP {code}){suffix}. "
            "Free-tier Supabase projects auto-pause after inactivity. "
            "Resume the project in your Supabase Dashboard, wait ~30-60 seconds for Postgres to wake, "
            "and retry. Local files and sync state were left untouched."
        )
        super().__init__(
            message,
            status="paused",
            extra={"http_status": code, "action": "resume_supabase_project"},
        )
        self.http_status = code


class CloudSyncOfflineError(CloudSyncError):
    """Raised on connection errors or timeouts without altering local state."""

    def __init__(self, reason: str):
        message = (
            f"Cannot reach Supabase ({reason}). "
            "Check your network connection or verify the project is resumed in the Supabase Dashboard. "
            "Local files and sync state were left untouched."
        )
        super().__init__(
            message,
            status="offline",
            extra={"action": "check_network_or_resume"},
        )


class CloudSyncAuthError(CloudSyncError):
    """Raised when auth credentials are missing, expired, or rejected."""

    def __init__(self, message: str, *, http_status: int | None = None):
        extra = {"http_status": http_status} if http_status is not None else {}
        super().__init__(message, status="unauthorized", extra=extra)


class _KeychainUnavailable(Exception):
    """Internal signal when the OS credential store cannot be used."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise CloudSyncError(message)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_json(obj) -> str:
    encoded = json.dumps(
        obj, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return _sha256_bytes(encoded)


def _assert_not_linked(path: Path, label: str = "path") -> None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode) or path.is_junction():
        raise CloudSyncError(f"Refusing linked {label}: {path.name}")


def _assert_regular_dir(path: Path, *, required: bool = False) -> bool:
    _assert_not_linked(path, "directory")
    try:
        st = path.lstat()
    except FileNotFoundError:
        if required:
            raise CloudSyncError(f"Missing directory: {path.name}")
        return False
    _require(stat.S_ISDIR(st.st_mode), f"Expected a regular directory: {path.name}")
    return True


def _assert_regular_file(path: Path, *, check_mode: bool = False) -> bool:
    _assert_not_linked(path, "file")
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    _require(
        stat.S_ISREG(st.st_mode) and st.st_nlink == 1,
        f"Expected a regular non-linked file: {path.name}",
    )
    if check_mode and os.name == "posix":
        _require(
            (st.st_mode & 0o077) == 0,
            f"Insecure permissions on {path.name}; expected 0600.",
        )
    return True


def _assert_safe_workspace_root(root: Path) -> Path:
    root = Path(root)
    _assert_regular_dir(root, required=True)
    cad_dir = root / ".cad"
    if cad_dir.exists() or cad_dir.is_symlink() or cad_dir.is_junction():
        _assert_regular_dir(cad_dir, required=True)
    return root


def _write_atomic_bytes(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    parent = path.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _assert_regular_dir(parent, required=True)
    if path.exists() or path.is_symlink() or path.is_junction():
        _assert_regular_file(path)
    fd = None
    tmp_path = None
    try:
        for _ in range(16):
            candidate = parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
            try:
                fd = os.open(
                    candidate,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                    mode,
                )
                tmp_path = candidate
                break
            except FileExistsError:
                continue
        if fd is None or tmp_path is None:
            raise CloudSyncError(f"Could not create temporary file for {path.name}")
        view = memoryview(data)
        written = 0
        while written < len(data):
            written += os.write(fd, view[written:])
        os.fsync(fd)
        os.close(fd)
        fd = None
        if os.name == "posix":
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
        if os.name == "posix":
            os.chmod(path, mode)
        tmp_path = None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _write_secure_json(path: Path, data: dict, *, mode: int = 0o600) -> None:
    raw = (
        json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8")
    _write_atomic_bytes(path, raw, mode=mode)


def _read_secure_json(
    path: Path, *, max_bytes: int = MAX_CONFIG_BYTES, check_mode: bool = False
) -> dict | None:
    if not _assert_regular_file(path, check_mode=check_mode):
        return None
    size = path.stat().st_size
    _require(size <= max_bytes, f"{path.name} exceeds maximum allowed size.")
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError, RecursionError) as exc:
        raise CloudSyncError(f"Invalid JSON in {path.name}: {exc}") from exc
    _require(isinstance(parsed, dict), f"Expected JSON object in {path.name}.")
    return parsed


def _check_not_git_tracked(root: Path, rel_path: str) -> None:
    """Refuse storing config or token files if tracked by a Git repository."""
    git_dir = root / ".git"
    if not git_dir.exists() and not git_dir.is_symlink():
        return
    try:
        proc = subprocess.run(
            ["git", "ls-files", "-z", "--", rel_path],
            cwd=root,
            env=os.environ.copy(),
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise CloudSyncError("Could not verify Git tracking for local sync metadata.") from None
    if proc.returncode != 0:
        raise CloudSyncError("Could not verify Git tracking for local sync metadata.")
    if proc.stdout:
        raise CloudSyncError(
            f"Refusing to store cloud sync metadata in tracked Git file {rel_path}."
        )


def validate_supabase_url(url: str) -> str:
    """Validate and normalize a Supabase project URL (HTTPS or loopback HTTP)."""
    _require(isinstance(url, str) and bool(url.strip()), "Supabase URL is required.")
    raw = url.strip().rstrip("/")
    parsed = urllib.parse.urlsplit(raw)
    _require(parsed.scheme in ("https", "http"), "Supabase URL must use https:// (or loopback http://).")
    _require(bool(parsed.netloc) and parsed.username is None and parsed.password is None, "Invalid Supabase URL.")
    _require(not parsed.query and not parsed.fragment, "Supabase URL must not include query parameters or fragments.")
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "http":
        _require(
            host in ("127.0.0.1", "localhost", "::1"),
            "Plain http:// is only allowed for loopback testing; use https:// for Supabase.",
        )
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


def validate_anon_key(key: str) -> str:
    _require(
        isinstance(key, str)
        and 8 <= len(key) <= 2048
        and key.isascii()
        and key.isprintable()
        and not any(ch.isspace() for ch in key),
        "Valid Supabase anon/publishable key is required.",
    )
    return key


def validate_user_id(user_id: str) -> str:
    _require(
        isinstance(user_id, str) and bool(_USER_ID_RE.fullmatch(user_id)),
        "Valid Supabase user_id is required.",
    )
    return user_id


def validate_token(token: str) -> str:
    _require(
        isinstance(token, str)
        and 8 <= len(token) <= 4096
        and token.isascii()
        and token.isprintable()
        and not any(ch.isspace() for ch in token),
        "Valid Supabase auth token is required (ASCII without whitespace).",
    )
    return token


def extract_jwt_sub(token: str) -> str | None:
    """Best-effort extraction of `sub` claim from an unencrypted JWT payload."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload_b64 = parts[1]
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        claims = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    sub = claims.get("sub") if isinstance(claims, dict) else None
    if isinstance(sub, str) and _USER_ID_RE.fullmatch(sub):
        return sub
    return None


def _keychain_account(url: str, user_id: str) -> str:
    return hashlib.sha256(f"{url}|{user_id}".encode("utf-8")).hexdigest()[:32]


def _keychain_windows(action: str, account: str, token: str | None) -> str | None:
    from ctypes.wintypes import BOOL, DWORD, FILETIME, LPWSTR

    class Credential(ct.Structure):
        _fields_ = [
            ("Flags", DWORD),
            ("Type", DWORD),
            ("TargetName", LPWSTR),
            ("Comment", LPWSTR),
            ("LastWritten", FILETIME),
            ("CredentialBlobSize", DWORD),
            ("CredentialBlob", ct.c_void_p),
            ("Persist", DWORD),
            ("AttributeCount", DWORD),
            ("Attributes", ct.c_void_p),
            ("TargetAlias", LPWSTR),
            ("UserName", LPWSTR),
        ]

    api = ct.WinDLL("Advapi32.dll", use_last_error=True)
    ptr = ct.POINTER(Credential)
    api.CredWriteW.argtypes = [ptr, DWORD]
    api.CredReadW.argtypes = [LPWSTR, DWORD, DWORD, ct.POINTER(ptr)]
    api.CredDeleteW.argtypes = [LPWSTR, DWORD, DWORD]
    api.CredWriteW.restype = api.CredReadW.restype = api.CredDeleteW.restype = BOOL
    api.CredFree.argtypes = [ct.c_void_p]
    api.CredFree.restype = None

    target = f"{KEYCHAIN_SERVICE}/{account}"
    generic, local_machine, missing = 1, 2, 1168
    if action == "put":
        assert token is not None
        if len(token) * ct.sizeof(ct.c_wchar) > 5120:
            raise _KeychainUnavailable("Token exceeds Windows Credential Manager limit.")
        blob = ct.create_unicode_buffer(token)
        entry = Credential(
            Type=generic,
            TargetName=target,
            UserName=account,
            Persist=local_machine,
            CredentialBlob=ct.addressof(blob),
            CredentialBlobSize=len(token) * ct.sizeof(ct.c_wchar),
        )
        try:
            if not api.CredWriteW(ct.byref(entry), 0):
                raise OSError("CredWriteW failed")
        finally:
            ct.memset(ct.addressof(blob), 0, ct.sizeof(blob))
        return None
    if action == "remove":
        if not api.CredDeleteW(target, generic, 0) and ct.get_last_error() != missing:
            raise OSError("CredDeleteW failed")
        return None
    result = ptr()
    if not api.CredReadW(target, generic, 0, ct.byref(result)):
        if ct.get_last_error() == missing:
            return None
        raise OSError("CredReadW failed")
    try:
        entry = result.contents
        if not entry.CredentialBlob or not 0 < entry.CredentialBlobSize <= 8192:
            raise ValueError("Invalid stored credential size")
        return ct.string_at(entry.CredentialBlob, entry.CredentialBlobSize).decode(
            "utf-16-le"
        )
    finally:
        api.CredFree(result)


def _keychain_linux(action: str, account: str, token: str | None) -> str | None:
    command = {"get": "lookup", "put": "store", "remove": "clear"}[action]
    args = ["/usr/bin/secret-tool", command]
    if action == "put":
        args.append(f"--label={KEYCHAIN_SERVICE} ({account})")
    args.extend(["service", KEYCHAIN_SERVICE, "account", account])
    env = {k: os.environ[k] for k in ("HOME", "XDG_RUNTIME_DIR") if k in os.environ}
    bus = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    if bus:
        if not bus.startswith("unix:") or ";" in bus:
            raise OSError("Unsupported D-Bus session bus")
        env["DBUS_SESSION_BUS_ADDRESS"] = bus
    result = subprocess.run(
        args,
        input=token.encode("ascii") if token is not None else b"",
        cwd="/",
        env=env,
        capture_output=True,
        timeout=15,
        check=False,
    )
    if result.returncode == 1 and not (result.stderr or result.stdout):
        if action == "get" or (
            action == "remove" and _keychain_linux("get", account, None) is None
        ):
            return None
    if result.returncode:
        raise OSError("secret-tool failed")
    if action == "get":
        return result.stdout.decode("ascii")
    return None


def _keychain_mac(action: str, account: str, token: str | None) -> str | None:
    cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    sec = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
    ref = ct.c_void_p
    index = ct.c_long
    cf.CFRelease.argtypes = [ref]
    cf.CFRelease.restype = None
    cf.CFStringCreateWithCString.argtypes = [ref, ct.c_char_p, ct.c_uint32]
    cf.CFStringCreateWithCString.restype = ref
    cf.CFDictionaryCreate.argtypes = [
        ref,
        ct.POINTER(ref),
        ct.POINTER(ref),
        index,
        ref,
        ref,
    ]
    cf.CFDictionaryCreate.restype = ref
    cf.CFDataCreate.argtypes = [ref, ct.c_char_p, index]
    cf.CFDataCreate.restype = ref
    cf.CFDataGetLength.argtypes = [ref]
    cf.CFDataGetLength.restype = index
    cf.CFDataGetBytePtr.argtypes = [ref]
    cf.CFDataGetBytePtr.restype = ref
    sec.SecItemCopyMatching.argtypes = [ref, ct.POINTER(ref)]
    sec.SecItemAdd.argtypes = [ref, ct.POINTER(ref)]
    sec.SecItemUpdate.argtypes = [ref, ref]
    sec.SecItemDelete.argtypes = [ref]
    missing = -25300
    with ExitStack() as stack:

        def own(obj):
            if not obj:
                raise OSError
            stack.callback(cf.CFRelease, obj)
            return obj

        def text(value: str):
            return own(cf.CFStringCreateWithCString(None, value.encode(), 0x08000100))

        def query(**items):
            array = ref * len(items)
            keys = array(*(ref.in_dll(sec, k) for k in items))
            values = array(*items.values())
            return own(
                cf.CFDictionaryCreate(
                    None,
                    keys,
                    values,
                    len(items),
                    ct.byref(ct.c_byte.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")),
                    ct.byref(ct.c_byte.in_dll(cf, "kCFTypeDictionaryValueCallBacks")),
                )
            )

        identity = dict(
            kSecClass=ref.in_dll(sec, "kSecClassGenericPassword"),
            kSecAttrService=text(KEYCHAIN_SERVICE),
            kSecAttrAccount=text(account),
        )
        if action == "put":
            assert token is not None
            data = own(cf.CFDataCreate(None, token.encode("ascii"), len(token)))
            code = sec.SecItemUpdate(query(**identity), query(kSecValueData=data))
            if code == missing:
                code = sec.SecItemAdd(query(**identity, kSecValueData=data), None)
        elif action == "remove":
            code = sec.SecItemDelete(query(**identity))
            if code == missing:
                return None
        else:
            result = ref()
            lookup = query(**identity, kSecReturnData=ref.in_dll(cf, "kCFBooleanTrue"))
            code = sec.SecItemCopyMatching(lookup, ct.byref(result))
            if code == missing:
                return None
            if not code:
                size = cf.CFDataGetLength(own(result))
                data = cf.CFDataGetBytePtr(result)
                if not data or not 0 < size <= 4096:
                    raise ValueError
                return ct.string_at(data, size).decode("ascii")
        if code:
            raise OSError
        return None


def _keychain_access(action: str, account: str, token: str | None = None) -> str | None:
    backends = {
        "win32": _keychain_windows,
        "darwin": _keychain_mac,
        "linux": _keychain_linux,
    }
    backend = backends.get(sys.platform)
    if backend is None:
        raise _KeychainUnavailable("OS keychain backend unavailable on this platform.")
    try:
        value = backend(action, account, token)
        if value is not None:
            validate_token(value)
        return value
    except _KeychainUnavailable:
        raise
    except (
        OSError,
        ValueError,
        AttributeError,
        KeyError,
        ct.ArgumentError,
        subprocess.SubprocessError,
    ) as exc:
        raise _KeychainUnavailable("OS keychain unavailable.") from exc


def _derive_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    dk = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 200_000, dklen=64)
    return dk[:32], dk[32:]


def _xor_stream(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        take = min(len(block), len(data) - offset)
        for i in range(take):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += take
        counter += 1
    return bytes(out)


def _encrypt_token(token: str, passphrase: str) -> dict:
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(passphrase, salt)
    ct_bytes = _xor_stream(enc_key, nonce, token.encode("ascii"))
    tag = hmac.new(mac_key, nonce + ct_bytes, "sha256").digest()
    return {
        "schema": SCHEMA_VERSION,
        "encrypted": True,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ct_bytes).decode("ascii"),
        "tag": base64.b64encode(tag).decode("ascii"),
    }


def _decrypt_token(payload: dict, passphrase: str) -> str:
    try:
        salt = base64.b64decode(payload["salt"])
        nonce = base64.b64decode(payload["nonce"])
        ct_bytes = base64.b64decode(payload["ciphertext"])
        tag = base64.b64decode(payload["tag"])
    except (KeyError, ValueError, TypeError) as exc:
        raise CloudSyncAuthError("Corrupted encrypted cloud sync token.") from exc
    enc_key, mac_key = _derive_keys(passphrase, salt)
    expected = hmac.new(mac_key, nonce + ct_bytes, "sha256").digest()
    if not hmac.compare_digest(expected, tag):
        raise CloudSyncAuthError("Invalid passphrase for encrypted cloud sync token.")
    try:
        token = _xor_stream(enc_key, nonce, ct_bytes).decode("ascii")
    except UnicodeDecodeError as exc:
        raise CloudSyncAuthError("Corrupted encrypted cloud sync token.") from exc
    return validate_token(token)


def _token_passphrase() -> str | None:
    return os.environ.get("CAD_VAULT_PASSPHRASE") or os.environ.get("CAD_SYNC_PASSPHRASE") or None


def config_path(root: Path) -> Path:
    return root / ".cad" / CONFIG_FILENAME


def state_path(root: Path) -> Path:
    return root / ".cad" / STATE_FILENAME


def token_file_path(root: Path) -> Path:
    return root / ".cad" / TOKEN_FILENAME


def load_config(root: Path) -> dict | None:
    root = _assert_safe_workspace_root(root)
    cfg = _read_secure_json(config_path(root), check_mode=True)
    if cfg is None:
        return None
    _require(cfg.get("schema") == SCHEMA_VERSION, "Unsupported cloud_sync.json schema.")
    # Enforce strictly non-secret config in cloud_sync.json.
    forbidden = {"token", "access_token", "refresh_token", "password", "secret", "service_role_key"}
    _require(not (forbidden & set(cfg)), "Secret fields are not allowed in cloud_sync.json.")
    url = validate_supabase_url(cfg.get("url", ""))
    anon_key = validate_anon_key(cfg.get("anon_key", ""))
    user_id = validate_user_id(cfg.get("user_id", ""))
    return {
        "schema": SCHEMA_VERSION,
        "url": url,
        "anon_key": anon_key,
        "user_id": user_id,
        "token_storage": cfg.get("token_storage", "keychain"),
    }


def load_token(root: Path, cfg: dict) -> tuple[str | None, str | None]:
    env_tok = os.environ.get("CAD_SUPABASE_TOKEN")
    if env_tok:
        return validate_token(env_tok), "env"
    account = _keychain_account(cfg["url"], cfg["user_id"])
    try:
        tok = _keychain_access("get", account)
        if tok:
            return tok, "keychain"
    except _KeychainUnavailable:
        pass
    tpath = token_file_path(root)
    payload = _read_secure_json(tpath, check_mode=True)
    if payload is None:
        return None, None
    _require(payload.get("schema") == SCHEMA_VERSION, "Unsupported cloud_sync.token schema.")
    if payload.get("encrypted"):
        passphrase = _token_passphrase()
        if not passphrase:
            raise CloudSyncAuthError(
                "Encrypted cloud sync token requires CAD_VAULT_PASSPHRASE or CAD_SYNC_PASSPHRASE."
            )
        return _decrypt_token(payload, passphrase), "encrypted_file"
    tok = payload.get("token")
    if not tok:
        return None, None
    return validate_token(tok), "file"


def store_token(
    root: Path,
    url: str,
    user_id: str,
    token: str,
    *,
    allow_file_fallback: bool = False,
    from_env: bool = False,
) -> str:
    validate_token(token)
    _check_not_git_tracked(root, f".cad/{TOKEN_FILENAME}")
    account = _keychain_account(url, user_id)
    try:
        _keychain_access("put", account, token)
        # Clean up any leftover fallback token file if keychain succeeds.
        tpath = token_file_path(root)
        if tpath.exists() or tpath.is_symlink() or tpath.is_junction():
            _assert_regular_file(tpath)
            tpath.unlink()
        return "keychain"
    except _KeychainUnavailable:
        pass

    if from_env and not allow_file_fallback:
        return "env"

    passphrase = _token_passphrase()
    tpath = token_file_path(root)
    if passphrase:
        _write_secure_json(tpath, _encrypt_token(token, passphrase), mode=0o600)
        return "encrypted_file"

    env_opt_in = os.environ.get("CAD_CLOUD_SYNC_ALLOW_TOKEN_FILE") == "1"
    if allow_file_fallback or env_opt_in:
        _write_secure_json(
            tpath,
            {"schema": SCHEMA_VERSION, "encrypted": False, "token": token},
            mode=0o600,
        )
        return "file"

    raise CloudSyncError(
        "OS keychain is unavailable. Set CAD_SUPABASE_TOKEN, set CAD_VAULT_PASSPHRASE "
        "for an encrypted 0600 store, or pass --allow-token-file for a 0600 token file."
    )


def clear_token(root: Path, cfg: dict | None) -> list[str]:
    cleared: list[str] = []
    if cfg is not None:
        account = _keychain_account(cfg["url"], cfg["user_id"])
        try:
            _keychain_access("remove", account)
            cleared.append("keychain")
        except _KeychainUnavailable:
            pass
    tpath = token_file_path(root)
    if tpath.exists() or tpath.is_symlink() or tpath.is_junction():
        _assert_regular_file(tpath)
        tpath.unlink()
        cleared.append("file")
    return cleared


def _default_state() -> dict:
    return {
        "schema": SCHEMA_VERSION,
        "last_sync_utc": None,
        "projects": {},
        "catalog_hash": None,
        "catalog_event_ids": [],
        "arsenal": {},
        "uploaded_sha256s": [],
    }


def load_state(root: Path) -> dict:
    root = _assert_safe_workspace_root(root)
    data = _read_secure_json(state_path(root), max_bytes=MAX_STATE_BYTES)
    if data is None:
        return _default_state()
    _require(data.get("schema") == SCHEMA_VERSION, "Unsupported cloud_sync_state.json schema.")
    base = _default_state()
    base.update(
        {
            "last_sync_utc": data.get("last_sync_utc"),
            "projects": dict(data.get("projects") or {}),
            "catalog_hash": data.get("catalog_hash"),
            "catalog_event_ids": list(data.get("catalog_event_ids") or []),
            "arsenal": dict(data.get("arsenal") or {}),
            "uploaded_sha256s": list(data.get("uploaded_sha256s") or []),
        }
    )
    return base


def save_state(root: Path, state: dict) -> None:
    _check_not_git_tracked(root, f".cad/{STATE_FILENAME}")
    _write_secure_json(state_path(root), state, mode=0o600)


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
            or not _SRC_PART_RE.fullmatch(part)
            or _WINDOWS_RESERVED_RE.fullmatch(part.split(".")[0])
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
            if len(parts) == 4 and _PACKET_KEY_RE.fullmatch(parts[3]):
                return True
            if (
                len(parts) == 5
                and _REV_DIR_RE.fullmatch(parts[3])
                and _PACKET_KEY_RE.fullmatch(parts[4])
            ):
                return True
    return False


def _assert_no_secrets_or_host_paths(text: str, label: str) -> None:
    if _HOST_PATH_RE.search(text):
        raise CloudSyncError(
            f"Refusing to sync local machine path found in {label}."
        )
    if _SECRET_RE.search(text):
        raise CloudSyncError(
            f"Refusing to sync credential or API key found in {label}."
        )


def _compute_project_hash(design_bytes: bytes, src_files: dict[str, bytes]) -> str:
    payload = {
        "design_toml": _sha256_bytes(design_bytes),
        "src": {k: _sha256_bytes(src_files[k]) for k in sorted(src_files)},
    }
    return _sha256_json(payload)


def _read_regular_bytes(path: Path, *, max_bytes: int, label: str) -> bytes:
    _require(_assert_regular_file(path), f"Expected regular file for {label}.")
    size = path.stat().st_size
    _require(size <= max_bytes, f"{label} exceeds {max_bytes} byte limit.")
    return path.read_bytes()


def _discover_src_toml(project_dir: Path, project_name: str) -> dict[str, bytes]:
    src_dir = project_dir / "src"
    if not _assert_regular_dir(src_dir, required=False):
        return {}
    collected: dict[str, bytes] = {}

    def walk(directory: Path) -> None:
        for entry in sorted(directory.iterdir(), key=lambda p: p.name):
            _assert_not_linked(entry, "project src entry")
            if entry.is_dir():
                if entry.name.startswith(".") or not _SRC_PART_RE.fullmatch(entry.name):
                    continue
                walk(entry)
                continue
            if not entry.is_file() or entry.suffix.lower() != ".toml":
                continue
            rel_sub = entry.relative_to(project_dir).as_posix()
            full_rel = f"projects/{project_name}/{rel_sub}"
            if not is_portable_path(full_rel):
                raise CloudSyncError(f"Non-portable project source path: {full_rel}")
            raw = _read_regular_bytes(entry, max_bytes=MAX_SOURCE_BYTES, label=full_rel)
            try:
                text = raw.decode("utf-8-sig")
                tomllib.loads(text)
            except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
                raise CloudSyncError(f"Invalid TOML in {full_rel}: {exc}") from exc
            _assert_no_secrets_or_host_paths(text, full_rel)
            collected[rel_sub] = raw

    walk(src_dir)
    return collected


def _discover_project_packets(project_dir: Path, project_name: str) -> tuple[str, dict[str, dict]]:
    out_dir = project_dir / "out"
    if not _assert_regular_dir(out_dir, required=False):
        return "", {}

    rev_dirs = sorted(
        entry
        for entry in out_dir.iterdir()
        if not entry.is_symlink()
        and not entry.is_junction()
        and entry.is_dir()
        and _REV_DIR_RE.fullmatch(entry.name)
    )
    if rev_dirs:
        scan_dir = rev_dirs[-1]
        revision = scan_dir.name
    else:
        scan_dir = out_dir
        revision = ""

    packets: dict[str, dict] = {}
    for entry in sorted(scan_dir.iterdir(), key=lambda p: p.name):
        _assert_not_linked(entry, "packet file")
        if not entry.is_file():
            continue
        if not _PACKET_KEY_RE.fullmatch(entry.name):
            continue
        rel_out = entry.relative_to(project_dir).as_posix()
        full_rel = f"projects/{project_name}/{rel_out}"
        if not is_portable_path(full_rel):
            continue
        raw = _read_regular_bytes(entry, max_bytes=MAX_PACKET_BYTES, label=full_rel)
        content_type = (
            "image/svg+xml"
            if entry.suffix.lower() == ".svg"
            else "model/gltf-binary"
        )
        if content_type == "image/svg+xml":
            try:
                _assert_no_secrets_or_host_paths(raw.decode("utf-8-sig"), full_rel)
            except UnicodeDecodeError as exc:
                raise CloudSyncError(f"Invalid UTF-8 in {full_rel}") from exc
        packets[entry.name] = {
            "packet_key": entry.name,
            "path": entry,
            "data": raw,
            "sha256": _sha256_bytes(raw),
            "byte_size": len(raw),
            "content_type": content_type,
        }
    return revision, packets


def collect_local_projects(root: Path, *, project_filter: str | None = None) -> dict[str, dict]:
    root = _assert_safe_workspace_root(root)
    if project_filter is not None:
        core.valid_name(project_filter)
    projects_dir = root / "projects"
    if not _assert_regular_dir(projects_dir, required=False):
        return {}

    found: dict[str, dict] = {}
    for entry in sorted(projects_dir.iterdir(), key=lambda p: p.name):
        _assert_not_linked(entry, "project directory")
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
        design_bytes = _read_regular_bytes(design_file, max_bytes=MAX_SOURCE_BYTES, label=rel)
        try:
            design_text = design_bytes.decode("utf-8-sig")
            parsed = tomllib.loads(design_text)
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise CloudSyncError(f"Invalid TOML in {rel}: {exc}") from exc
        _require(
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
    digest = _sha256_json(canonical)
    count = seen_counts.get(digest, 0)
    seen_counts[digest] = count + 1
    return digest if count == 0 else f"{digest}:{count}"


def collect_local_catalog(root: Path) -> tuple[list[dict], list[str], str]:
    root = _assert_safe_workspace_root(root)
    db_path = root / ".cad" / "catalog.sqlite3"
    if not db_path.exists() and not db_path.is_symlink() and not db_path.is_junction():
        return [], [], EMPTY_CATALOG_HASH
    _assert_regular_file(db_path)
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
    return records, event_ids, _sha256_json(event_ids)


def collect_local_arsenal(root: Path) -> dict[str, dict]:
    root = _assert_safe_workspace_root(root)
    arsenal_dir = arsenal_store.arsenal_dir(root)
    if not _assert_regular_dir(arsenal_dir, required=False):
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
            "hash": _sha256_json(payload),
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
            "hash": _sha256_json(payload),
        }
    return items


class _NoCrossOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, f"Unexpected HTTP redirect ({code})", headers, fp
        )


class _SupabaseClient:
    """Minimal stdlib-only Supabase PostgREST + Storage HTTP client."""

    def __init__(self, url: str, anon_key: str, user_id: str, token: str):
        self.url = validate_supabase_url(url)
        self.anon_key = validate_anon_key(anon_key)
        self.user_id = validate_user_id(user_id)
        self.token = validate_token(token)
        self._opener = urllib.request.build_opener(_NoCrossOriginRedirect())

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "apikey": self.anon_key,
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
            "User-Agent": "CAD-Workshop-CloudSync/1.0",
        }
        if extra:
            headers.update(extra)
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        expect_json: bool = True,
    ):
        req = urllib.request.Request(
            f"{self.url}{path}",
            data=body,
            headers=self._headers(headers),
            method=method,
        )
        try:
            with self._opener.open(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
                raw = resp.read(MAX_PACKET_BYTES + 1)
                if len(raw) > MAX_PACKET_BYTES:
                    raise CloudSyncError("Remote response exceeds maximum allowed size.")
                if not expect_json:
                    return raw
                if not raw:
                    return None
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                err_bytes = exc.read(4096)
                detail_text = err_bytes.decode("utf-8", errors="replace").strip()
                try:
                    parsed = json.loads(detail_text)
                    if isinstance(parsed, dict):
                        detail = str(
                            parsed.get("message")
                            or parsed.get("error_description")
                            or parsed.get("error")
                            or parsed.get("hint")
                            or ""
                        )
                except ValueError:
                    detail = detail_text[:200]
            except OSError:
                pass
            if exc.code in (503, 540) or (
                exc.code in (502, 504) and "pause" in detail.lower()
            ):
                raise CloudSyncPausedError(exc.code, detail) from None
            if exc.code in (401, 403):
                raise CloudSyncAuthError(
                    f"Supabase authentication failed (HTTP {exc.code}). "
                    "Re-authenticate with 'cad cloud-sync init' or update CAD_SUPABASE_TOKEN.",
                    http_status=exc.code,
                ) from None
            raise CloudSyncError(
                f"Supabase request failed (HTTP {exc.code}): {detail or exc.reason}"
            ) from None
        except urllib.error.URLError as exc:
            raise CloudSyncOfflineError(str(exc.reason)) from None
        except (TimeoutError, ConnectionError, OSError) as exc:
            raise CloudSyncOfflineError(str(exc) or type(exc).__name__) from None

    def fetch_projects(self, project_name: str | None = None) -> dict[str, dict]:
        query = f"/rest/v1/cad_projects?select=*&user_id=eq.{urllib.parse.quote(self.user_id, safe='')}"
        if project_name is not None:
            query += f"&project_name=eq.{urllib.parse.quote(project_name, safe='')}"
        rows = self._request("GET", query) or []
        return {row["project_name"]: row for row in rows}

    def upsert_projects(self, rows: list[dict]) -> None:
        if not rows:
            return
        body = json.dumps(rows, allow_nan=False).encode("utf-8")
        self._request(
            "POST",
            "/rest/v1/cad_projects?on_conflict=user_id,project_name",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
        )

    def fetch_catalog_events(self) -> list[dict]:
        query = (
            "/rest/v1/cad_catalog_events?select=*"
            f"&user_id=eq.{urllib.parse.quote(self.user_id, safe='')}"
            "&order=created_at.asc,event_id.asc"
        )
        return self._request("GET", query) or []

    def upsert_catalog_events(self, rows: list[dict]) -> None:
        if not rows:
            return
        body = json.dumps(rows, allow_nan=False).encode("utf-8")
        self._request(
            "POST",
            "/rest/v1/cad_catalog_events?on_conflict=user_id,event_id",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Prefer": "resolution=ignore-duplicates,return=minimal",
            },
        )

    def delete_catalog_events(self, event_ids: list[str]) -> None:
        if not event_ids:
            return
        uid = urllib.parse.quote(self.user_id, safe="")
        for chunk_start in range(0, len(event_ids), 50):
            chunk = event_ids[chunk_start : chunk_start + 50]
            joined = ",".join(urllib.parse.quote(eid, safe=":") for eid in chunk)
            self._request(
                "DELETE",
                f"/rest/v1/cad_catalog_events?user_id=eq.{uid}&event_id=in.({joined})",
            )

    def fetch_arsenal_items(self) -> dict[str, dict]:
        query = (
            "/rest/v1/cad_arsenal_items?select=*"
            f"&user_id=eq.{urllib.parse.quote(self.user_id, safe='')}"
        )
        rows = self._request("GET", query) or []
        return {row["item_id"]: row for row in rows}

    def upsert_arsenal_items(self, rows: list[dict]) -> None:
        if not rows:
            return
        body = json.dumps(rows, allow_nan=False).encode("utf-8")
        self._request(
            "POST",
            "/rest/v1/cad_arsenal_items?on_conflict=user_id,item_id",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
        )

    def fetch_packets(self, project_name: str | None = None) -> list[dict]:
        query = f"/rest/v1/cad_packets?select=*&user_id=eq.{urllib.parse.quote(self.user_id, safe='')}"
        if project_name is not None:
            query += f"&project_name=eq.{urllib.parse.quote(project_name, safe='')}"
        return self._request("GET", query) or []

    def upsert_packets(self, rows: list[dict]) -> None:
        if not rows:
            return
        body = json.dumps(rows, allow_nan=False).encode("utf-8")
        self._request(
            "POST",
            "/rest/v1/cad_packets?on_conflict=user_id,project_name,packet_key",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
        )

    def upload_blob(self, sha256: str, data: bytes, content_type: str) -> None:
        uid = urllib.parse.quote(self.user_id, safe="")
        digest = urllib.parse.quote(sha256, safe="")
        self._request(
            "POST",
            f"/storage/v1/object/{BUCKET_NAME}/{uid}/blobs/{digest}",
            body=data,
            headers={
                "Content-Type": content_type,
                "x-upsert": "true",
            },
        )

    def download_blob(self, sha256: str) -> bytes:
        uid = urllib.parse.quote(self.user_id, safe="")
        digest = urllib.parse.quote(sha256, safe="")
        data = self._request(
            "GET",
            f"/storage/v1/object/{BUCKET_NAME}/{uid}/blobs/{digest}",
            headers={"Accept": "application/octet-stream"},
            expect_json=False,
        )
        assert isinstance(data, bytes)
        actual = _sha256_bytes(data)
        if actual != sha256:
            raise CloudSyncError(
                f"Downloaded packet blob failed SHA-256 verification (expected {sha256[:12]}, got {actual[:12]})."
            )
        return data


def _password_login(url: str, anon_key: str, email: str, password: str) -> tuple[str, str]:
    url = validate_supabase_url(url)
    anon_key = validate_anon_key(anon_key)
    body = json.dumps({"email": email, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/auth/v1/token?grant_type=password",
        data=body,
        headers={
            "apikey": anon_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "CAD-Workshop-CloudSync/1.0",
        },
        method="POST",
    )
    opener = urllib.request.build_opener(_NoCrossOriginRedirect())
    try:
        with opener.open(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
            payload = json.loads(resp.read(MAX_CONFIG_BYTES).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (503, 540):
            raise CloudSyncPausedError(exc.code) from None
        raise CloudSyncAuthError(
            f"Supabase login failed (HTTP {exc.code}).", http_status=exc.code
        ) from None
    except urllib.error.URLError as exc:
        raise CloudSyncOfflineError(str(exc.reason)) from None
    except (TimeoutError, ConnectionError, OSError) as exc:
        raise CloudSyncOfflineError(str(exc) or type(exc).__name__) from None
    token = validate_token(payload.get("access_token", ""))
    user_id = validate_user_id((payload.get("user") or {}).get("id", ""))
    return token, user_id


def _lookup_user_id(url: str, anon_key: str, token: str) -> str:
    url = validate_supabase_url(url)
    anon_key = validate_anon_key(anon_key)
    token = validate_token(token)
    req = urllib.request.Request(
        f"{url}/auth/v1/user",
        headers={
            "apikey": anon_key,
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "CAD-Workshop-CloudSync/1.0",
        },
        method="GET",
    )
    opener = urllib.request.build_opener(_NoCrossOriginRedirect())
    try:
        with opener.open(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
            payload = json.loads(resp.read(MAX_CONFIG_BYTES).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (503, 540):
            raise CloudSyncPausedError(exc.code) from None
        raise CloudSyncAuthError(
            f"Could not verify Supabase user (HTTP {exc.code}).", http_status=exc.code
        ) from None
    except urllib.error.URLError as exc:
        raise CloudSyncOfflineError(str(exc.reason)) from None
    except (TimeoutError, ConnectionError, OSError) as exc:
        raise CloudSyncOfflineError(str(exc) or type(exc).__name__) from None
    return validate_user_id(payload.get("id", ""))


def init_sync(
    root: Path,
    *,
    url: str,
    anon_key: str,
    user_id: str | None = None,
    token: str | None = None,
    email: str | None = None,
    password: str | None = None,
    allow_file_fallback: bool = False,
    dry_run: bool = False,
) -> dict:
    root = _assert_safe_workspace_root(root)
    norm_url = validate_supabase_url(url)
    norm_key = validate_anon_key(anon_key)
    from_env = False

    if email is not None:
        _require(password is not None, "Password is required when signing in with --email.")
        resolved_token, resolved_uid = _password_login(norm_url, norm_key, email, password)
        if user_id:
            resolved_uid = validate_user_id(user_id)
    else:
        if token is None:
            env_tok = os.environ.get("CAD_SUPABASE_TOKEN")
            if env_tok:
                token = env_tok
                from_env = True
        _require(
            token is not None,
            "Provide an auth token via CAD_SUPABASE_TOKEN, --stdin-token, interactive prompt, or --email.",
        )
        resolved_token = validate_token(token)
        if user_id:
            resolved_uid = validate_user_id(user_id)
        else:
            sub = extract_jwt_sub(resolved_token)
            resolved_uid = sub if sub else _lookup_user_id(norm_url, norm_key, resolved_token)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "action": "init",
            "url": norm_url,
            "user_id": resolved_uid,
            "configured": False,
        }

    _check_not_git_tracked(root, f".cad/{CONFIG_FILENAME}")
    storage_kind = store_token(
        root,
        norm_url,
        resolved_uid,
        resolved_token,
        allow_file_fallback=allow_file_fallback,
        from_env=from_env,
    )
    cfg = {
        "schema": SCHEMA_VERSION,
        "url": norm_url,
        "anon_key": norm_key,
        "user_id": resolved_uid,
        "token_storage": storage_kind,
    }
    _write_secure_json(config_path(root), cfg, mode=0o600)
    return {
        "ok": True,
        "action": "init",
        "configured": True,
        "url": norm_url,
        "user_id": resolved_uid,
        "token_storage": storage_kind,
    }


def logout(root: Path, *, clear_config: bool = False, dry_run: bool = False) -> dict:
    root = _assert_safe_workspace_root(root)
    cfg = load_config(root)
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "action": "logout",
            "configured": cfg is not None,
            "clear_config": clear_config,
        }
    cleared = clear_token(root, cfg)
    cpath = config_path(root)
    config_removed = False
    if clear_config and (cpath.exists() or cpath.is_symlink() or cpath.is_junction()):
        _assert_regular_file(cpath)
        cpath.unlink()
        config_removed = True
    env_still_set = bool(os.environ.get("CAD_SUPABASE_TOKEN"))
    return {
        "ok": True,
        "action": "logout",
        "cleared": cleared,
        "config_removed": config_removed,
        "env_token_present": env_still_set,
        "message": (
            "Cleared stored auth token."
            + (" Note: CAD_SUPABASE_TOKEN is still set in the environment." if env_still_set else "")
        ),
    }


def status(root: Path, *, project_filter: str | None = None) -> dict:
    """Inspect local sync status offline. Never performs network I/O when unconfigured."""
    root = _assert_safe_workspace_root(root)
    cfg = load_config(root)
    local_projects = collect_local_projects(root, project_filter=project_filter)
    _, local_event_ids, local_catalog_hash = collect_local_catalog(root)
    local_arsenal = collect_local_arsenal(root)
    baseline = load_state(root)

    base_projects = baseline.get("projects", {})
    changed_projects = []
    for name, info in sorted(local_projects.items()):
        b_hash = (base_projects.get(name) or {}).get("design_hash")
        if info["design_hash"] != b_hash:
            changed_projects.append(name)
    deleted_projects = sorted(
        name
        for name in base_projects
        if (project_filter is None or name == project_filter) and name not in local_projects
    )

    if cfg is None:
        return {
            "ok": True,
            "configured": False,
            "authenticated": False,
            "status": "unconfigured",
            "local": {
                "projects": sorted(local_projects),
                "catalog_events": len(local_event_ids),
                "arsenal_items": len(local_arsenal),
            },
            "message": "Cloud sync is not configured. Run 'cad cloud-sync init' to opt in.",
        }

    tok, tok_source = load_token(root, cfg)
    base_cat = baseline.get("catalog_hash") or EMPTY_CATALOG_HASH
    base_arsenal = baseline.get("arsenal", {})
    changed_arsenal = sorted(
        k for k, v in local_arsenal.items() if v["hash"] != base_arsenal.get(k)
    )
    deleted_arsenal = sorted(k for k in base_arsenal if k not in local_arsenal)

    return {
        "ok": True,
        "configured": True,
        "authenticated": tok is not None,
        "token_source": tok_source,
        "status": "ready" if tok is not None else "unauthenticated",
        "url": cfg["url"],
        "user_id": cfg["user_id"],
        "last_sync_utc": baseline.get("last_sync_utc"),
        "local": {
            "projects": sorted(local_projects),
            "changed_projects": changed_projects,
            "deleted_projects": deleted_projects,
            "catalog_events": len(local_event_ids),
            "catalog_changed": local_catalog_hash != base_cat,
            "arsenal_items": len(local_arsenal),
            "changed_arsenal": changed_arsenal,
            "deleted_arsenal": deleted_arsenal,
        },
    }


def _client_from_workspace(root: Path) -> tuple[dict, _SupabaseClient]:
    cfg = load_config(root)
    if cfg is None:
        raise CloudSyncError(
            "Cloud sync is not configured. Run 'cad cloud-sync init' first.",
            status="unconfigured",
        )
    token, _ = load_token(root, cfg)
    if token is None:
        raise CloudSyncAuthError(
            "Cloud sync auth token is missing. Run 'cad cloud-sync init' or set CAD_SUPABASE_TOKEN."
        )
    return cfg, _SupabaseClient(cfg["url"], cfg["anon_key"], cfg["user_id"], token)


def _remote_project_hash(row: dict | None) -> str | None:
    if row is None or row.get("deleted_at"):
        return None
    return row.get("design_hash")


def _remote_arsenal_hash(row: dict | None) -> str | None:
    if row is None or row.get("deleted_at"):
        return None
    return _sha256_json(row.get("payload"))


def _remote_catalog_ids_and_hash(rows: list[dict]) -> tuple[list[str], str]:
    ids = [r["event_id"] for r in rows]
    return ids, _sha256_json(ids)


def _validate_remote_project_row(name: str, row: dict) -> tuple[bytes, dict[str, bytes], str]:
    core.valid_name(name)
    design_toml = row.get("design_toml")
    _require(isinstance(design_toml, str), f"Remote project {name!r} missing design.toml.")
    _assert_no_secrets_or_host_paths(design_toml, f"remote project {name}/design.toml")
    try:
        parsed = tomllib.loads(design_toml.lstrip("\ufeff"))
    except tomllib.TOMLDecodeError as exc:
        raise CloudSyncError(f"Invalid remote design.toml for {name!r}: {exc}") from exc
    _require(
        parsed.get("name") == name and parsed.get("kind") in core.TEMPLATES,
        f"Remote design.toml name/kind mismatch for {name!r}.",
    )
    meta = row.get("metadata") or {}
    _require(isinstance(meta, dict), f"Invalid metadata on remote project {name!r}.")
    src_raw = meta.get("src_toml") or {}
    _require(isinstance(src_raw, dict), f"Invalid src_toml on remote project {name!r}.")
    src_bytes: dict[str, bytes] = {}
    for rel_sub, text in src_raw.items():
        _require(
            isinstance(rel_sub, str)
            and isinstance(text, str)
            and is_portable_path(f"projects/{name}/{rel_sub}"),
            f"Unsafe remote source path {rel_sub!r} in project {name!r}.",
        )
        _assert_no_secrets_or_host_paths(text, f"remote project {name}/{rel_sub}")
        try:
            tomllib.loads(text.lstrip("\ufeff"))
        except tomllib.TOMLDecodeError as exc:
            raise CloudSyncError(f"Invalid TOML in remote {name}/{rel_sub}: {exc}") from exc
        src_bytes[rel_sub] = text.encode("utf-8")

    design_bytes = design_toml.encode("utf-8")
    expected_hash = _compute_project_hash(design_bytes, src_bytes)
    if row.get("design_hash") and row["design_hash"] != expected_hash:
        raise CloudSyncError(f"Hash mismatch on remote project {name!r}.")
    revision = str(row.get("revision") or "")
    if revision and not _REV_DIR_RE.fullmatch(revision):
        raise CloudSyncError(f"Unsafe revision name {revision!r} on remote project {name!r}.")
    return design_bytes, src_bytes, revision


def _validate_remote_catalog_events(rows: list[dict]) -> list[dict]:
    events: list[dict] = []
    seen_counts: dict[str, int] = {}
    state = catalog_ledger.State(catalog_records.builtin())
    for row in rows:
        ev = {
            "time": row.get("time"),
            "action": row.get("action"),
            "data": row.get("data"),
        }
        _assert_no_secrets_or_host_paths(
            json.dumps(ev, sort_keys=True, allow_nan=False),
            "remote catalog event",
        )
        state.apply(ev)
        expected_id = _event_id_for(ev, seen_counts)
        if row.get("event_id") and row["event_id"] != expected_id:
            raise CloudSyncError("Remote catalog event failed event_id integrity check.")
        events.append(ev)
    return events


def _validate_remote_arsenal_item(item_id: str, row: dict) -> tuple[str, dict]:
    payload = row.get("payload")
    _require(isinstance(payload, dict), f"Invalid payload for remote arsenal item {item_id!r}.")
    _assert_no_secrets_or_host_paths(
        json.dumps(payload, sort_keys=True, allow_nan=False),
        f"remote arsenal item {item_id}",
    )
    kind = payload.get("kind")
    rec = payload.get("record")
    if kind == "hardware":
        validated = arsenal_schema.validate_hardware(rec)
    elif kind == "pattern":
        validated = arsenal_schema.validate_pattern(rec)
    else:
        raise CloudSyncError(f"Unknown remote arsenal kind {kind!r} for {item_id!r}.")
    _require(validated["id"] == item_id, f"Arsenal ID mismatch for {item_id!r}.")
    return kind, validated


def push(
    root: Path,
    *,
    project: str | None = None,
    resolve: str | None = None,
    dry_run: bool = False,
) -> dict:
    if resolve is not None and resolve not in ("local", "remote"):
        raise CloudSyncError("--resolve must be 'local' or 'remote'.")
    if project is not None:
        core.valid_name(project)

    root = _assert_safe_workspace_root(root)
    cfg, client = _client_from_workspace(root)
    user_id = cfg["user_id"]

    local_projects = collect_local_projects(root, project_filter=project)
    baseline = load_state(root)

    if project is None:
        local_events, local_event_ids, local_cat_hash = collect_local_catalog(root)
        local_arsenal = collect_local_arsenal(root)
    else:
        local_events, local_event_ids, local_cat_hash = [], [], EMPTY_CATALOG_HASH
        local_arsenal = {}

    # Read remote state first before making any writes.
    remote_projects = client.fetch_projects(project)
    remote_packets = client.fetch_packets(project)
    if project is None:
        remote_cat_rows = client.fetch_catalog_events()
        remote_arsenal_rows = client.fetch_arsenal_items()
    else:
        remote_cat_rows = []
        remote_arsenal_rows = {}

    base_projects = baseline.get("projects", {})
    all_proj_names = sorted(
        (set(local_projects) | set(remote_projects) | set(base_projects))
        if project is None
        else ({project} & (set(local_projects) | set(remote_projects) | set(base_projects)))
    )

    conflicts: list[dict] = []
    projects_to_push: list[str] = []
    projects_to_delete: list[str] = []
    projects_skipped_remote_ahead: list[str] = []
    projects_in_sync: list[str] = []

    for name in all_proj_names:
        base_h = (base_projects.get(name) or {}).get("design_hash")
        loc_h = local_projects[name]["design_hash"] if name in local_projects else None
        rem_h = _remote_project_hash(remote_projects.get(name))
        if loc_h == rem_h:
            if loc_h is not None:
                projects_in_sync.append(name)
            continue
        if rem_h == base_h:
            if loc_h is not None:
                projects_to_push.append(name)
            else:
                projects_to_delete.append(name)
        elif loc_h == base_h:
            projects_skipped_remote_ahead.append(name)
        else:
            if resolve == "local":
                if loc_h is not None:
                    projects_to_push.append(name)
                else:
                    projects_to_delete.append(name)
            elif resolve == "remote":
                projects_skipped_remote_ahead.append(name)
            else:
                conflicts.append(
                    {
                        "kind": "project",
                        "id": name,
                        "baseline_hash": base_h,
                        "local_hash": loc_h,
                        "remote_hash": rem_h,
                    }
                )

    # Catalog 3-way check
    push_cat_events: list[dict] = []
    delete_remote_cat_ids: list[str] = []
    cat_skipped_remote_ahead = False
    cat_synced = False
    if project is None:
        base_cat_h = baseline.get("catalog_hash") or EMPTY_CATALOG_HASH
        rem_cat_ids, rem_cat_h = _remote_catalog_ids_and_hash(remote_cat_rows)
        rem_cat_set = set(rem_cat_ids)
        loc_cat_set = set(local_event_ids)
        if local_cat_hash == rem_cat_h:
            cat_synced = True
        elif rem_cat_h == base_cat_h:
            push_cat_events = [e for e in local_events if e["event_id"] not in rem_cat_set]
            delete_remote_cat_ids = [eid for eid in rem_cat_ids if eid not in loc_cat_set]
            cat_synced = True
        elif local_cat_hash == base_cat_h:
            cat_skipped_remote_ahead = True
        else:
            if resolve == "local":
                push_cat_events = [e for e in local_events if e["event_id"] not in rem_cat_set]
                delete_remote_cat_ids = [eid for eid in rem_cat_ids if eid not in loc_cat_set]
                cat_synced = True
            elif resolve == "remote":
                cat_skipped_remote_ahead = True
            else:
                conflicts.append(
                    {
                        "kind": "catalog",
                        "id": "catalog_events",
                        "baseline_hash": base_cat_h,
                        "local_hash": local_cat_hash,
                        "remote_hash": rem_cat_h,
                    }
                )

    # Arsenal 3-way check
    arsenal_to_push: list[str] = []
    arsenal_to_delete: list[str] = []
    arsenal_skipped_remote_ahead: list[str] = []
    arsenal_in_sync: list[str] = []
    if project is None:
        base_arsenal = baseline.get("arsenal", {})
        all_arsenal_ids = sorted(set(local_arsenal) | set(remote_arsenal_rows) | set(base_arsenal))
        for item_id in all_arsenal_ids:
            base_h = base_arsenal.get(item_id)
            loc_h = local_arsenal[item_id]["hash"] if item_id in local_arsenal else None
            rem_h = _remote_arsenal_hash(remote_arsenal_rows.get(item_id))
            if loc_h == rem_h:
                if loc_h is not None:
                    arsenal_in_sync.append(item_id)
                continue
            if rem_h == base_h:
                if loc_h is not None:
                    arsenal_to_push.append(item_id)
                else:
                    arsenal_to_delete.append(item_id)
            elif loc_h == base_h:
                arsenal_skipped_remote_ahead.append(item_id)
            else:
                if resolve == "local":
                    if loc_h is not None:
                        arsenal_to_push.append(item_id)
                    else:
                        arsenal_to_delete.append(item_id)
                elif resolve == "remote":
                    arsenal_skipped_remote_ahead.append(item_id)
                else:
                    conflicts.append(
                        {
                            "kind": "arsenal",
                            "id": item_id,
                            "baseline_hash": base_h,
                            "local_hash": loc_h,
                            "remote_hash": rem_h,
                        }
                    )

    if conflicts:
        raise CloudSyncConflictError(conflicts)

    # Plan packet uploads & sha256 deduplication across user's remote packets.
    remote_packet_map = {
        (r["project_name"], r["packet_key"]): r for r in remote_packets
    }
    known_remote_sha256s = {r["sha256"] for r in remote_packets if r.get("sha256")}
    blob_uploads: list[dict] = []
    packet_meta_upserts: list[dict] = []
    deduplicated_packets = 0
    seen_new_sha256s: set[str] = set()

    for name in sorted(set(projects_to_push) | set(projects_in_sync)):
        if name not in local_projects:
            continue
        proj_has_packet_updates = False
        for pkt_key, pkt in sorted(local_projects[name]["packets"].items()):
            sha = pkt["sha256"]
            existing = remote_packet_map.get((name, pkt_key))
            if existing and existing.get("sha256") == sha:
                deduplicated_packets += 1
                continue
            if sha in known_remote_sha256s or sha in seen_new_sha256s:
                deduplicated_packets += 1
            else:
                blob_uploads.append(pkt)
                seen_new_sha256s.add(sha)
            proj_has_packet_updates = True
            packet_meta_upserts.append(
                {
                    "user_id": user_id,
                    "project_name": name,
                    "packet_key": pkt_key,
                    "sha256": sha,
                    "byte_size": pkt["byte_size"],
                    "content_type": pkt["content_type"],
                    "updated_at": datetime.now(UTC).isoformat(),
                }
            )
        if name in projects_in_sync and proj_has_packet_updates:
            rem_rev = (remote_projects.get(name) or {}).get("revision") or ""
            if local_projects[name]["revision"] and local_projects[name]["revision"] != rem_rev:
                projects_to_push.append(name)

    summary = {
        "ok": True,
        "action": "push",
        "dry_run": dry_run,
        "pushed_projects": projects_to_push,
        "deleted_projects": projects_to_delete,
        "skipped_remote_ahead_projects": projects_skipped_remote_ahead,
        "uploaded_packets": len(blob_uploads),
        "packet_records_updated": len(packet_meta_upserts),
        "deduplicated_packets": deduplicated_packets,
        "pushed_catalog_events": len(push_cat_events),
        "deleted_catalog_events": len(delete_remote_cat_ids),
        "catalog_skipped_remote_ahead": cat_skipped_remote_ahead,
        "pushed_arsenal_items": arsenal_to_push,
        "deleted_arsenal_items": arsenal_to_delete,
        "skipped_remote_ahead_arsenal": arsenal_skipped_remote_ahead,
    }
    if dry_run:
        return summary

    now_iso = datetime.now(UTC).isoformat()

    proj_rows = []
    for name in projects_to_push:
        proj = local_projects[name]
        proj_rows.append(
            {
                "user_id": user_id,
                "project_name": name,
                "revision": proj["revision"],
                "design_hash": proj["design_hash"],
                "design_toml": proj["design_toml"],
                "metadata": {
                    "kind": proj["kind"],
                    "src_toml": proj["src_toml"],
                },
                "updated_at": now_iso,
                "deleted_at": None,
            }
        )
    for name in projects_to_delete:
        proj_rows.append(
            {
                "user_id": user_id,
                "project_name": name,
                "revision": "",
                "design_hash": "",
                "design_toml": "",
                "metadata": {},
                "updated_at": now_iso,
                "deleted_at": now_iso,
            }
        )
    client.upsert_projects(proj_rows)

    for pkt in blob_uploads:
        client.upload_blob(pkt["sha256"], pkt["data"], pkt["content_type"])
    client.upsert_packets(packet_meta_upserts)

    if project is None:
        if delete_remote_cat_ids:
            client.delete_catalog_events(delete_remote_cat_ids)
        if push_cat_events:
            client.upsert_catalog_events(
                [
                    {
                        "user_id": user_id,
                        "event_id": ev["event_id"],
                        "time": ev["time"],
                        "action": ev["action"],
                        "data": ev["data"],
                    }
                    for ev in push_cat_events
                ]
            )
        arsenal_rows = []
        for item_id in arsenal_to_push:
            arsenal_rows.append(
                {
                    "user_id": user_id,
                    "item_id": item_id,
                    "payload": local_arsenal[item_id]["payload"],
                    "updated_at": now_iso,
                    "deleted_at": None,
                }
            )
        for item_id in arsenal_to_delete:
            arsenal_rows.append(
                {
                    "user_id": user_id,
                    "item_id": item_id,
                    "payload": {},
                    "updated_at": now_iso,
                    "deleted_at": now_iso,
                }
            )
        client.upsert_arsenal_items(arsenal_rows)

    # Update local baseline only for items now confirmed in sync.
    new_projects_base = dict(baseline.get("projects", {}))
    for name in set(projects_to_push) | set(projects_in_sync):
        if name in local_projects:
            proj = local_projects[name]
            new_projects_base[name] = {
                "design_hash": proj["design_hash"],
                "revision": proj["revision"],
                "packets": {
                    k: v["sha256"] for k, v in sorted(proj["packets"].items())
                },
            }
    for name in projects_to_delete:
        new_projects_base.pop(name, None)

    if project is None:
        if cat_synced:
            baseline["catalog_hash"] = local_cat_hash
            baseline["catalog_event_ids"] = local_event_ids
        new_arsenal_base = dict(baseline.get("arsenal", {}))
        for item_id in set(arsenal_to_push) | set(arsenal_in_sync):
            if item_id in local_arsenal:
                new_arsenal_base[item_id] = local_arsenal[item_id]["hash"]
        for item_id in arsenal_to_delete:
            new_arsenal_base.pop(item_id, None)
        baseline["arsenal"] = new_arsenal_base

    uploaded_set = set(baseline.get("uploaded_sha256s", []))
    uploaded_set.update(known_remote_sha256s)
    uploaded_set.update(seen_new_sha256s)
    baseline["projects"] = new_projects_base
    baseline["uploaded_sha256s"] = sorted(uploaded_set)
    baseline["last_sync_utc"] = now_iso
    save_state(root, baseline)
    return summary


def _write_project_from_remote(
    root: Path,
    name: str,
    design_bytes: bytes,
    src_bytes: dict[str, bytes],
) -> None:
    projects_dir = root / "projects"
    projects_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _assert_regular_dir(projects_dir, required=True)
    project_dir = projects_dir / name
    if project_dir.exists() or project_dir.is_symlink() or project_dir.is_junction():
        _assert_regular_dir(project_dir, required=True)
    else:
        project_dir.mkdir(mode=0o700)

    _write_atomic_bytes(project_dir / "design.toml", design_bytes, mode=0o600)

    src_dir = project_dir / "src"
    if src_bytes:
        src_dir.mkdir(mode=0o700, exist_ok=True)
        _assert_regular_dir(src_dir, required=True)
        for rel_sub, raw in src_bytes.items():
            target = project_dir / rel_sub
            target.parent.mkdir(mode=0o700, exist_ok=True)
            _write_atomic_bytes(target, raw, mode=0o600)
    # Remove old local src/*.toml files that were removed on remote.
    if _assert_regular_dir(src_dir, required=False):
        for existing in list(src_dir.rglob("*.toml")):
            _assert_not_linked(existing, "project src file")
            rel_sub = existing.relative_to(project_dir).as_posix()
            if rel_sub not in src_bytes:
                existing.unlink()


def _delete_local_project_synced_files(root: Path, name: str) -> None:
    project_dir = root / "projects" / name
    if not _assert_regular_dir(project_dir, required=False):
        return
    design_file = project_dir / "design.toml"
    if design_file.exists() or design_file.is_symlink() or design_file.is_junction():
        _assert_regular_file(design_file)
        design_file.unlink()
    src_dir = project_dir / "src"
    if _assert_regular_dir(src_dir, required=False):
        for existing in list(src_dir.rglob("*.toml")):
            _assert_regular_file(existing)
            existing.unlink()
    # Remove directory tree only if completely empty.
    for sub in ("src", "out", "references"):
        subdir = project_dir / sub
        if _assert_regular_dir(subdir, required=False) and not any(subdir.iterdir()):
            subdir.rmdir()
    if not any(project_dir.iterdir()):
        project_dir.rmdir()


def _replace_local_catalog(root: Path, remote_events: list[dict]) -> None:
    cad_dir = root / ".cad"
    cad_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    _assert_regular_dir(cad_dir, required=True)
    db_path = cad_dir / "catalog.sqlite3"
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = cad_dir / ("catalog.sqlite3" + suffix)
        if candidate.exists() or candidate.is_symlink() or candidate.is_junction():
            _assert_regular_file(candidate)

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


def pull(
    root: Path,
    *,
    project: str | None = None,
    resolve: str | None = None,
    dry_run: bool = False,
) -> dict:
    if resolve is not None and resolve not in ("local", "remote"):
        raise CloudSyncError("--resolve must be 'local' or 'remote'.")
    if project is not None:
        core.valid_name(project)

    root = _assert_safe_workspace_root(root)
    cfg, client = _client_from_workspace(root)

    local_projects = collect_local_projects(root, project_filter=project)
    baseline = load_state(root)

    if project is None:
        local_events, local_event_ids, local_cat_hash = collect_local_catalog(root)
        local_arsenal = collect_local_arsenal(root)
    else:
        local_events, local_event_ids, local_cat_hash = [], [], EMPTY_CATALOG_HASH
        local_arsenal = {}

    remote_projects = client.fetch_projects(project)
    remote_packets = client.fetch_packets(project)
    if project is None:
        remote_cat_rows = client.fetch_catalog_events()
        remote_arsenal_rows = client.fetch_arsenal_items()
    else:
        remote_cat_rows = []
        remote_arsenal_rows = {}

    base_projects = baseline.get("projects", {})
    all_proj_names = sorted(
        (set(local_projects) | set(remote_projects) | set(base_projects))
        if project is None
        else ({project} & (set(local_projects) | set(remote_projects) | set(base_projects)))
    )

    conflicts: list[dict] = []
    projects_to_pull: list[str] = []
    projects_to_delete_local: list[str] = []
    projects_skipped_local_ahead: list[str] = []
    projects_in_sync: list[str] = []

    for name in all_proj_names:
        base_h = (base_projects.get(name) or {}).get("design_hash")
        loc_h = local_projects[name]["design_hash"] if name in local_projects else None
        rem_h = _remote_project_hash(remote_projects.get(name))
        if loc_h == rem_h:
            if rem_h is not None:
                projects_in_sync.append(name)
            continue
        if loc_h == base_h:
            if rem_h is not None:
                projects_to_pull.append(name)
            else:
                projects_to_delete_local.append(name)
        elif rem_h == base_h:
            projects_skipped_local_ahead.append(name)
        else:
            if resolve == "remote":
                if rem_h is not None:
                    projects_to_pull.append(name)
                else:
                    projects_to_delete_local.append(name)
            elif resolve == "local":
                projects_skipped_local_ahead.append(name)
            else:
                conflicts.append(
                    {
                        "kind": "project",
                        "id": name,
                        "baseline_hash": base_h,
                        "local_hash": loc_h,
                        "remote_hash": rem_h,
                    }
                )

    # Catalog 3-way check
    cat_action = "none"
    validated_remote_events: list[dict] = []
    rem_cat_ids: list[str] = []
    rem_cat_h = EMPTY_CATALOG_HASH
    if project is None:
        base_cat_h = baseline.get("catalog_hash") or EMPTY_CATALOG_HASH
        rem_cat_ids, rem_cat_h = _remote_catalog_ids_and_hash(remote_cat_rows)
        if local_cat_hash == rem_cat_h:
            cat_action = "in_sync"
        elif local_cat_hash == base_cat_h:
            cat_action = "apply_remote"
        elif rem_cat_h == base_cat_h:
            cat_action = "skipped_local_ahead"
        else:
            if resolve == "remote":
                cat_action = "apply_remote"
            elif resolve == "local":
                cat_action = "skipped_local_ahead"
            else:
                conflicts.append(
                    {
                        "kind": "catalog",
                        "id": "catalog_events",
                        "baseline_hash": base_cat_h,
                        "local_hash": local_cat_hash,
                        "remote_hash": rem_cat_h,
                    }
                )

    # Arsenal 3-way check
    arsenal_to_pull: list[str] = []
    arsenal_to_delete_local: list[str] = []
    arsenal_skipped_local_ahead: list[str] = []
    arsenal_in_sync: list[str] = []
    if project is None:
        base_arsenal = baseline.get("arsenal", {})
        all_arsenal_ids = sorted(set(local_arsenal) | set(remote_arsenal_rows) | set(base_arsenal))
        for item_id in all_arsenal_ids:
            base_h = base_arsenal.get(item_id)
            loc_h = local_arsenal[item_id]["hash"] if item_id in local_arsenal else None
            rem_h = _remote_arsenal_hash(remote_arsenal_rows.get(item_id))
            if loc_h == rem_h:
                if rem_h is not None:
                    arsenal_in_sync.append(item_id)
                continue
            if loc_h == base_h:
                if rem_h is not None:
                    arsenal_to_pull.append(item_id)
                else:
                    arsenal_to_delete_local.append(item_id)
            elif rem_h == base_h:
                arsenal_skipped_local_ahead.append(item_id)
            else:
                if resolve == "remote":
                    if rem_h is not None:
                        arsenal_to_pull.append(item_id)
                    else:
                        arsenal_to_delete_local.append(item_id)
                elif resolve == "local":
                    arsenal_skipped_local_ahead.append(item_id)
                else:
                    conflicts.append(
                        {
                            "kind": "arsenal",
                            "id": item_id,
                            "baseline_hash": base_h,
                            "local_hash": loc_h,
                            "remote_hash": rem_h,
                        }
                    )

    if conflicts:
        raise CloudSyncConflictError(conflicts)

    # Pre-validate ALL remote content before downloading packets or writing disk.
    staged_projects: dict[str, tuple[bytes, dict[str, bytes], str]] = {}
    for name in projects_to_pull:
        staged_projects[name] = _validate_remote_project_row(name, remote_projects[name])

    if project is None and cat_action == "apply_remote":
        validated_remote_events = _validate_remote_catalog_events(remote_cat_rows)

    staged_arsenal: dict[str, tuple[str, dict]] = {}
    if project is None and (arsenal_to_pull or arsenal_to_delete_local):
        # Build full resulting hardware/pattern collections and validate every item.
        for item_id in arsenal_to_pull:
            staged_arsenal[item_id] = _validate_remote_arsenal_item(
                item_id, remote_arsenal_rows[item_id]
            )

    # Plan packet downloads with sha256 dedup against existing local files.
    active_remote_projects = set(projects_to_pull) | set(projects_in_sync)
    packets_to_download: list[tuple[str, str, str, str]] = []  # (proj, key, rev, sha256)
    deduplicated_packets = 0

    for pkt_row in remote_packets:
        pname = pkt_row.get("project_name", "")
        pkey = pkt_row.get("packet_key", "")
        sha = pkt_row.get("sha256", "")
        if pname not in active_remote_projects:
            continue
        _require(_PACKET_KEY_RE.fullmatch(pkey), f"Unsafe remote packet key {pkey!r}.")
        _require(re.fullmatch(r"[0-9a-f]{64}", sha) is not None, f"Invalid packet sha256 for {pname}/{pkey}.")
        rev = (
            staged_projects[pname][2]
            if pname in staged_projects
            else str(remote_projects[pname].get("revision") or "")
        )
        if rev and not _REV_DIR_RE.fullmatch(rev):
            raise CloudSyncError(f"Unsafe revision name {rev!r} on remote project {pname!r}.")

        local_pkt = (
            local_projects.get(pname, {}).get("packets", {}).get(pkey)
        )
        if local_pkt and local_pkt["sha256"] == sha:
            deduplicated_packets += 1
            continue
        # Also check exact destination file if already present on disk.
        dest_dir = root / "projects" / pname / "out" / rev if rev else root / "projects" / pname / "out"
        dest_file = dest_dir / pkey
        if dest_file.exists() and not dest_file.is_symlink() and not dest_file.is_junction():
            if _sha256_bytes(dest_file.read_bytes()) == sha:
                deduplicated_packets += 1
                continue
        packets_to_download.append((pname, pkey, rev, sha))

    summary = {
        "ok": True,
        "action": "pull",
        "dry_run": dry_run,
        "pulled_projects": projects_to_pull,
        "deleted_local_projects": projects_to_delete_local,
        "skipped_local_ahead_projects": projects_skipped_local_ahead,
        "downloaded_packets": len(packets_to_download),
        "deduplicated_packets": deduplicated_packets,
        "catalog_action": cat_action,
        "pulled_catalog_events": len(validated_remote_events) if cat_action == "apply_remote" else 0,
        "pulled_arsenal_items": arsenal_to_pull,
        "deleted_local_arsenal_items": arsenal_to_delete_local,
        "skipped_local_ahead_arsenal": arsenal_skipped_local_ahead,
    }
    if dry_run:
        return summary

    # Download all needed blobs into memory (deduplicating identical sha256 downloads) BEFORE mutating disk!
    downloaded_blobs: dict[str, bytes] = {}
    for _, _, _, sha in packets_to_download:
        if sha not in downloaded_blobs:
            downloaded_blobs[sha] = client.download_blob(sha)

    # Apply all local changes atomically now that network & validation succeeded.
    for name in projects_to_pull:
        design_bytes, src_bytes, _ = staged_projects[name]
        _write_project_from_remote(root, name, design_bytes, src_bytes)
    for name in projects_to_delete_local:
        _delete_local_project_synced_files(root, name)

    for pname, pkey, rev, sha in packets_to_download:
        proj_dir = root / "projects" / pname
        out_dir = proj_dir / "out"
        out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        _assert_regular_dir(out_dir, required=True)
        target_dir = (out_dir / rev) if rev else out_dir
        target_dir.mkdir(mode=0o700, exist_ok=True)
        _assert_regular_dir(target_dir, required=True)
        _write_atomic_bytes(target_dir / pkey, downloaded_blobs[sha], mode=0o600)

    if project is None:
        if cat_action == "apply_remote":
            if (
                local_event_ids
                and len(rem_cat_ids) >= len(local_event_ids)
                and rem_cat_ids[: len(local_event_ids)] == local_event_ids
            ):
                delta = validated_remote_events[len(local_event_ids) :]
                if delta:
                    catalog_ledger.load(
                        root / ".cad" / "catalog.sqlite3",
                        catalog_records.builtin(),
                        delta,
                    )
            else:
                _replace_local_catalog(root, validated_remote_events)

        if arsenal_to_pull or arsenal_to_delete_local:
            hw_map: dict[str, dict] = {
                k: v["payload"]["record"]
                for k, v in local_arsenal.items()
                if v["kind"] == "hardware"
            }
            pat_map: dict[str, dict] = {
                k: v["payload"]["record"]
                for k, v in local_arsenal.items()
                if v["kind"] == "pattern"
            }
            for item_id in arsenal_to_delete_local:
                hw_map.pop(item_id, None)
                pat_map.pop(item_id, None)
            for item_id, (kind, rec) in staged_arsenal.items():
                if kind == "hardware":
                    pat_map.pop(item_id, None)
                    hw_map[item_id] = rec
                else:
                    hw_map.pop(item_id, None)
                    pat_map[item_id] = rec
            if hw_map or arsenal_store.hardware_path(root).exists():
                arsenal_store._save_hardware_map(root, hw_map)
            if pat_map or arsenal_store.patterns_path(root).exists():
                arsenal_store._save_patterns_map(root, pat_map)

    # Update baseline state.
    now_iso = datetime.now(UTC).isoformat()
    new_projects_base = dict(baseline.get("projects", {}))
    refreshed_projects = collect_local_projects(root, project_filter=project)
    for name in set(projects_to_pull) | set(projects_in_sync):
        if name in refreshed_projects:
            proj = refreshed_projects[name]
            new_projects_base[name] = {
                "design_hash": proj["design_hash"],
                "revision": proj["revision"],
                "packets": {k: v["sha256"] for k, v in sorted(proj["packets"].items())},
            }
    for name in projects_to_delete_local:
        new_projects_base.pop(name, None)

    if project is None:
        if cat_action in ("in_sync", "apply_remote"):
            baseline["catalog_hash"] = rem_cat_h
            baseline["catalog_event_ids"] = rem_cat_ids
        new_arsenal_base = dict(baseline.get("arsenal", {}))
        for item_id in set(arsenal_to_pull) | set(arsenal_in_sync):
            new_arsenal_base[item_id] = _remote_arsenal_hash(remote_arsenal_rows[item_id])
        for item_id in arsenal_to_delete_local:
            new_arsenal_base.pop(item_id, None)
        baseline["arsenal"] = new_arsenal_base

    baseline["projects"] = new_projects_base
    baseline["last_sync_utc"] = now_iso
    save_state(root, baseline)
    return summary


def register(sub) -> None:
    parser = sub.add_parser(
        "cloud-sync",
        help="opt-in Supabase cloud sync for portable projects, catalog events, arsenal items, and packets",
    )
    actions = parser.add_subparsers(dest="action", required=True)

    p_status = actions.add_parser("status", help="show cloud sync configuration and local diff offline")
    p_status.add_argument("--project", help="filter status to a single project name")
    p_status.add_argument("--json", action="store_true", help="machine-readable JSON output")

    p_init = actions.add_parser("init", help="configure opt-in Supabase cloud sync")
    p_init.add_argument("--url", required=True, help="Supabase project URL (https://...)")
    p_init.add_argument("--anon-key", required=True, help="Supabase anon/publishable key")
    p_init.add_argument("--user-id", help="Supabase user UUID (inferred from token if omitted)")
    p_init.add_argument("--email", help="sign in with Supabase email + hidden password prompt")
    p_init.add_argument(
        "--stdin-token",
        action="store_true",
        help="read auth token from stdin instead of CAD_SUPABASE_TOKEN or prompt",
    )
    p_init.add_argument(
        "--allow-token-file",
        action="store_true",
        help="allow 0600 fallback file if OS keychain is unavailable",
    )
    p_init.add_argument("--dry-run", action="store_true")
    p_init.add_argument("--json", action="store_true")

    for name, help_text in (
        ("push", "upload portable local changes to Supabase"),
        ("pull", "download portable remote changes from Supabase"),
    ):
        p = actions.add_parser(name, help=help_text)
        p.add_argument("--project", help="sync only a single named project")
        p.add_argument(
            "--resolve",
            choices=("local", "remote"),
            help="resolve 3-way conflicts in favor of local or remote",
        )
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--json", action="store_true")

    p_logout = actions.add_parser("logout", help="remove stored cloud sync credentials")
    p_logout.add_argument(
        "--clear-config",
        action="store_true",
        help="also remove .cad/cloud_sync.json",
    )
    p_logout.add_argument("--dry-run", action="store_true")
    p_logout.add_argument("--json", action="store_true")


def _emit(payload: dict, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
        return
    if not payload.get("ok"):
        print(payload.get("error") or "Cloud sync failed.", file=sys.stderr)
        return
    act = payload.get("action") or payload.get("status")
    if payload.get("status") == "unconfigured":
        print(payload["message"])
    elif "local" in payload:
        print(f"Cloud sync ({payload['status']}): {payload.get('url', '')}")
        loc = payload["local"]
        print(
            f"  Projects: {len(loc['projects'])} total, "
            f"{len(loc['changed_projects'])} changed, "
            f"{len(loc['deleted_projects'])} deleted"
        )
        print(
            f"  Catalog events: {loc['catalog_events']} "
            f"({'changed' if loc['catalog_changed'] else 'synced'})"
        )
        print(
            f"  Arsenal items: {loc['arsenal_items']} "
            f"({len(loc['changed_arsenal'])} changed, {len(loc['deleted_arsenal'])} deleted)"
        )
    elif act == "init":
        prefix = "[dry-run] " if payload.get("dry_run") else ""
        print(f"{prefix}Configured cloud sync for {payload['url']} (user {payload['user_id']}).")
    elif act == "logout":
        print(payload.get("message", "Logged out."))
    elif act in ("push", "pull"):
        prefix = "[dry-run] " if payload.get("dry_run") else ""
        print(
            f"{prefix}Cloud sync {act} complete: "
            f"projects={len(payload.get('pushed_projects', payload.get('pulled_projects', [])))}, "
            f"packets_dedup={payload.get('deduplicated_packets', 0)}."
        )
    else:
        print(json.dumps(payload, indent=2))


def run(args, *, root: Path | None = None) -> int:
    target_root = root if root is not None else core.data_root()
    as_json = bool(getattr(args, "json", False))
    try:
        if args.action == "status":
            result = status(target_root, project_filter=getattr(args, "project", None))
        elif args.action == "init":
            token = None
            password = None
            if getattr(args, "email", None):
                _require(sys.stdin.isatty(), "Interactive terminal required for password login.")
                password = getpass.getpass("Supabase password (hidden): ")
            elif getattr(args, "stdin_token", False):
                token = sys.stdin.readline().strip()
            elif not os.environ.get("CAD_SUPABASE_TOKEN") and sys.stdin.isatty():
                token = getpass.getpass("Supabase access token (hidden): ").strip()
            result = init_sync(
                target_root,
                url=args.url,
                anon_key=args.anon_key,
                user_id=getattr(args, "user_id", None),
                token=token,
                email=getattr(args, "email", None),
                password=password,
                allow_file_fallback=bool(getattr(args, "allow_token_file", False)),
                dry_run=bool(getattr(args, "dry_run", False)),
            )
        elif args.action == "push":
            result = push(
                target_root,
                project=getattr(args, "project", None),
                resolve=getattr(args, "resolve", None),
                dry_run=bool(getattr(args, "dry_run", False)),
            )
        elif args.action == "pull":
            result = pull(
                target_root,
                project=getattr(args, "project", None),
                resolve=getattr(args, "resolve", None),
                dry_run=bool(getattr(args, "dry_run", False)),
            )
        elif args.action == "logout":
            result = logout(
                target_root,
                clear_config=bool(getattr(args, "clear_config", False)),
                dry_run=bool(getattr(args, "dry_run", False)),
            )
        else:
            raise CloudSyncError(f"Unknown cloud-sync action: {args.action}")
    except CloudSyncError as exc:
        _emit(exc.to_dict(), as_json=as_json)
        return 1

    _emit(result, as_json=as_json)
    return 0
