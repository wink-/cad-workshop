"""OS keychain and encrypted fallback token storage for Supabase cloud sync."""

from __future__ import annotations

import base64
import ctypes as ct
import hashlib
import hmac
import os
import secrets
import shutil
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

from . import cloud_sync as _cs

SCHEMA_VERSION = _cs.SCHEMA_VERSION
_read_secure_json = _cs._read_secure_json
_write_secure_json = _cs._write_secure_json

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

    target = f"{_cs.KEYCHAIN_SERVICE}/{account}"
    generic, local_machine, missing = 1, 2, 1168
    if action == "put":
        assert token is not None
        if len(token) * ct.sizeof(ct.c_wchar) > 5120:
            raise _cs._KeychainUnavailable("Token exceeds Windows Credential Manager limit.")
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
        args.append(f"--label={_cs.KEYCHAIN_SERVICE} ({account})")
    args.extend(["service", _cs.KEYCHAIN_SERVICE, "account", account])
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
            kSecAttrService=text(_cs.KEYCHAIN_SERVICE),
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
        raise _cs._KeychainUnavailable("OS keychain backend unavailable on this platform.")
    try:
        value = backend(action, account, token)
        if value is not None:
            _cs.validate_token(value)
        return value
    except _cs._KeychainUnavailable:
        raise
    except (
        OSError,
        ValueError,
        AttributeError,
        KeyError,
        ct.ArgumentError,
        subprocess.SubprocessError,
    ) as exc:
        raise _cs._KeychainUnavailable("OS keychain unavailable.") from exc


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
        raise _cs.CloudSyncAuthError("Corrupted encrypted cloud sync token.") from exc
    enc_key, mac_key = _derive_keys(passphrase, salt)
    expected = hmac.new(mac_key, nonce + ct_bytes, "sha256").digest()
    if not hmac.compare_digest(expected, tag):
        raise _cs.CloudSyncAuthError("Invalid passphrase for encrypted cloud sync token.")
    try:
        token = _xor_stream(enc_key, nonce, ct_bytes).decode("ascii")
    except UnicodeDecodeError as exc:
        raise _cs.CloudSyncAuthError("Corrupted encrypted cloud sync token.") from exc
    return _cs.validate_token(token)


def _token_passphrase() -> str | None:
    return os.environ.get("CAD_VAULT_PASSPHRASE") or os.environ.get("CAD_SYNC_PASSPHRASE") or None


def load_token(root: Path, cfg: dict) -> tuple[str | None, str | None]:
    env_tok = os.environ.get("CAD_SUPABASE_TOKEN")
    if env_tok:
        return _cs.validate_token(env_tok), "env"
    account = _keychain_account(cfg["url"], cfg["user_id"])
    try:
        tok = _cs._keychain_access("get", account)
        if tok:
            return tok, "keychain"
    except _cs._KeychainUnavailable:
        pass
    tpath = _cs.token_file_path(root)
    payload = _read_secure_json(tpath, check_mode=True)
    if payload is None:
        return None, None
    _cs._require(payload.get("schema") == SCHEMA_VERSION, "Unsupported cloud_sync.token schema.")
    if payload.get("encrypted"):
        passphrase = _token_passphrase()
        if not passphrase:
            raise _cs.CloudSyncAuthError(
                "Encrypted cloud sync token requires CAD_VAULT_PASSPHRASE or CAD_SYNC_PASSPHRASE."
            )
        return _decrypt_token(payload, passphrase), "encrypted_file"
    tok = payload.get("token")
    if not tok:
        return None, None
    return _cs.validate_token(tok), "file"


def store_token(
    root: Path,
    url: str,
    user_id: str,
    token: str,
    *,
    allow_file_fallback: bool = False,
    from_env: bool = False,
) -> str:
    _cs.validate_token(token)
    _cs._check_not_git_tracked(root, f".cad/{_cs.TOKEN_FILENAME}")
    account = _keychain_account(url, user_id)
    try:
        _cs._keychain_access("put", account, token)
        # Clean up any leftover fallback token file if keychain succeeds.
        tpath = _cs.token_file_path(root)
        if tpath.exists() or tpath.is_symlink() or tpath.is_junction():
            _cs._assert_regular_file(tpath)
            tpath.unlink()
        return "keychain"
    except _cs._KeychainUnavailable:
        pass

    if from_env and not allow_file_fallback:
        return "env"

    passphrase = _token_passphrase()
    tpath = _cs.token_file_path(root)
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

    raise _cs.CloudSyncError(
        "OS keychain is unavailable. Set CAD_SUPABASE_TOKEN, set CAD_VAULT_PASSPHRASE "
        "for an encrypted 0600 store, or pass --allow-token-file for a 0600 token file."
    )


def clear_token(root: Path, cfg: dict | None) -> list[str]:
    cleared: list[str] = []
    if cfg is not None:
        account = _keychain_account(cfg["url"], cfg["user_id"])
        try:
            _cs._keychain_access("remove", account)
            cleared.append("keychain")
        except _cs._KeychainUnavailable:
            pass
    tpath = _cs.token_file_path(root)
    if tpath.exists() or tpath.is_symlink() or tpath.is_junction():
        _cs._assert_regular_file(tpath)
        tpath.unlink()
        cleared.append("file")
    return cleared

