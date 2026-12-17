"""Current user's local API credentials. No project files or plaintext fallback by default."""

import base64
import ctypes as ct
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
from contextlib import ExitStack
from os import (
    O_CREAT,
    O_EXCL,
    O_WRONLY,
)
from os import chmod as _chmod
from os import close as _close
from os import open as _open
from os import replace as _replace
from os import write as _write
from pathlib import Path

PROVIDERS = ("openai", "gemini", "openrouter", "anthropic")
_ENV_KEYS = {
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}
_SERVICE = "CAD Workshop API"
_VAULT_SCRYPT_N = 16384
_VAULT_SCRYPT_R = 8
_VAULT_SCRYPT_P = 1
_VAULT_SALT_BYTES = 16
_VAULT_NONCE_BYTES = 16
_ENC_LOCK = threading.Lock()


class Unavailable(ValueError):
    """The OS key store could not complete an operation."""


def _vault_passphrase():
    value = os.environ.get("CAD_VAULT_PASSPHRASE")
    return value if isinstance(value, str) and value else None


def _allow_env_keys():
    return os.environ.get("CAD_ALLOW_ENV_KEYS") == "1"


def name():
    if _vault_passphrase() is not None:
        return "Encrypted workspace vault"
    return {
        "win32": "Windows Credential Manager",
        "darwin": "macOS Keychain",
        "linux": "Linux Secret Service",
    }.get(sys.platform, "System credential store")


def _valid(key):
    return (
        isinstance(key, str)
        and 1 <= len(key) <= 1024
        and key.isascii()
        and key.isprintable()
        and " " not in key
    )


def _keystream(enc_key, nonce, length):
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(
            hmac.new(
                enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256
            ).digest()
        )
        counter += 1
    return bytes(out[:length])


def _xor_bytes(data, stream):
    return bytes(a ^ b for a, b in zip(data, stream, strict=True))


def _derive_vault_keys(passphrase, salt, n, r, p):
    master = hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=64,
        maxmem=max(32 * 1024 * 1024, 256 * r * n),
    )
    return master[:32], master[32:]


def _vault_aad(n, r, p):
    return f"cad-vault-v1:scrypt:{n}:{r}:{p}".encode("ascii")


def _encrypted_vault_paths():
    from .. import core
    from ..review import records

    root = Path(core.data_root())
    records.regular(root, directory=True)
    cad_dir = root / ".cad"
    if cad_dir.exists() or cad_dir.is_symlink() or cad_dir.is_junction():
        records.regular(cad_dir, directory=True)
    target = cad_dir / "vault.enc.json"
    if target.exists() or target.is_symlink() or target.is_junction():
        records.regular(target, directory=False)
    return cad_dir, target


def _decrypt_vault_file(target, passphrase):
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError
    if (
        data.get("schema") != 1
        or data.get("cipher") != "hmac-sha256-ctr"
        or data.get("kdf") != "scrypt"
        or type(data.get("n")) is not int
        or type(data.get("r")) is not int
        or type(data.get("p")) is not int
    ):
        raise ValueError
    n, r, p = data["n"], data["r"], data["p"]
    if not (1024 <= n <= 262144 and 1 <= r <= 16 and 1 <= p <= 8):
        raise ValueError
    for field in ("salt", "nonce", "ciphertext", "hmac"):
        if not isinstance(data.get(field), str):
            raise ValueError
    salt = base64.b64decode(data["salt"].encode("ascii"), validate=True)
    nonce = base64.b64decode(data["nonce"].encode("ascii"), validate=True)
    ciphertext = base64.b64decode(data["ciphertext"].encode("ascii"), validate=True)
    tag = base64.b64decode(data["hmac"].encode("ascii"), validate=True)
    if (
        len(salt) != _VAULT_SALT_BYTES
        or len(nonce) != _VAULT_NONCE_BYTES
        or len(tag) != 32
    ):
        raise ValueError
    enc_key, mac_key = _derive_vault_keys(passphrase, salt, n, r, p)
    expected_tag = hmac.new(
        mac_key, _vault_aad(n, r, p) + salt + nonce + ciphertext, hashlib.sha256
    ).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError
    plaintext = _xor_bytes(ciphertext, _keystream(enc_key, nonce, len(ciphertext)))
    store = json.loads(plaintext.decode("utf-8"))
    if not isinstance(store, dict):
        raise ValueError
    for k, v in store.items():
        if k not in PROVIDERS or not _valid(v):
            raise ValueError
    return dict(store)


def _write_encrypted_vault_file(cad_dir, target, store, passphrase):
    from ..review import records

    if not (cad_dir.exists() or cad_dir.is_symlink() or cad_dir.is_junction()):
        cad_dir.mkdir(mode=0o700)
    records.regular(cad_dir, directory=True)
    if target.exists() or target.is_symlink() or target.is_junction():
        records.regular(target, directory=False)

    salt = secrets.token_bytes(_VAULT_SALT_BYTES)
    nonce = secrets.token_bytes(_VAULT_NONCE_BYTES)
    enc_key, mac_key = _derive_vault_keys(
        passphrase, salt, _VAULT_SCRYPT_N, _VAULT_SCRYPT_R, _VAULT_SCRYPT_P
    )
    plaintext = json.dumps(store, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ciphertext = _xor_bytes(plaintext, _keystream(enc_key, nonce, len(plaintext)))
    aad = _vault_aad(_VAULT_SCRYPT_N, _VAULT_SCRYPT_R, _VAULT_SCRYPT_P)
    tag = hmac.new(mac_key, aad + salt + nonce + ciphertext, hashlib.sha256).digest()
    payload = {
        "schema": 1,
        "cipher": "hmac-sha256-ctr",
        "kdf": "scrypt",
        "n": _VAULT_SCRYPT_N,
        "r": _VAULT_SCRYPT_R,
        "p": _VAULT_SCRYPT_P,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "hmac": base64.b64encode(tag).decode("ascii"),
    }
    raw = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    tmp_path = target.with_name(f".{target.name}.{secrets.token_hex(8)}.tmp")
    fd = _open(tmp_path, O_WRONLY | O_CREAT | O_EXCL, 0o600)
    try:
        try:
            view = memoryview(raw)
            written = 0
            while written < len(raw):
                written += _write(fd, view[written:])
        finally:
            _close(fd)
        _chmod(tmp_path, 0o600)
        if target.exists() or target.is_symlink() or target.is_junction():
            records.regular(target, directory=False)
        _replace(tmp_path, target)
        _chmod(target, 0o600)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _encrypted_vault(action, provider, key, passphrase):
    with _ENC_LOCK:
        cad_dir, target = _encrypted_vault_paths()
        exists = target.exists()
        if action == "get":
            if not exists:
                return None
            return _decrypt_vault_file(target, passphrase).get(provider)
        if action == "remove":
            if not exists:
                return None
            store = _decrypt_vault_file(target, passphrase)
            if provider in store:
                store.pop(provider, None)
                _write_encrypted_vault_file(cad_dir, target, store, passphrase)
            return None
        store = _decrypt_vault_file(target, passphrase) if exists else {}
        store[provider] = key
        _write_encrypted_vault_file(cad_dir, target, store, passphrase)
        return None


def _env_fallback(provider):
    value = os.environ.get(_ENV_KEYS[provider])
    if not value:
        return None, True
    if _valid(value):
        return value, True
    return None, False


def _access(action, provider, key=None):
    if provider not in PROVIDERS:
        raise ValueError("Choose a supported API provider.")
    if action == "put" and not _valid(key):
        raise ValueError("Expected one API key without whitespace.")

    passphrase = _vault_passphrase()
    allow_env = _allow_env_keys()

    if passphrase is not None:
        enc_ok = True
        value = None
        try:
            value = _encrypted_vault(action, provider, key, passphrase)
        except (OSError, ValueError, RecursionError):
            enc_ok = False
        if enc_ok:
            if action != "get":
                return value
            if value is not None:
                if _valid(value):
                    return value
            elif allow_env:
                env_val, env_ok = _env_fallback(provider)
                if env_ok:
                    return env_val
            else:
                return None
        raise Unavailable(f"{name()} unavailable. Check access and unlock the store.")

    os_ok = True
    value = None
    try:
        backend = {"win32": _windows, "darwin": _mac, "linux": _linux}[sys.platform]
        value = backend(action, provider, key)
    except (
        OSError,
        ValueError,
        AttributeError,
        KeyError,
        ct.ArgumentError,
        subprocess.SubprocessError,
    ):
        # Neither decode errors nor helper output should be exposed to callers.
        os_ok = False

    if os_ok:
        if action != "get":
            return value
        if value is not None:
            if _valid(value):
                return value
        elif allow_env:
            env_val, env_ok = _env_fallback(provider)
            if env_ok:
                return env_val
        else:
            return None
    elif action == "get" and allow_env:
        env_val, env_ok = _env_fallback(provider)
        if env_ok:
            return env_val

    raise Unavailable(f"{name()} unavailable. Check access and unlock the store.")


def get(provider):
    return _access("get", provider)


def put(provider, key):
    _access("put", provider, key)


def remove(provider):
    _access("remove", provider)


def _windows(action, provider, key):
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
    target = f"{_SERVICE}/{provider}"
    generic, local_machine, missing = 1, 2, 1168
    if action == "put":
        blob = ct.create_unicode_buffer(key)
        entry = Credential(
            Type=generic,
            TargetName=target,
            UserName=provider,
            Persist=local_machine,
            CredentialBlob=ct.addressof(blob),
            CredentialBlobSize=len(key) * ct.sizeof(ct.c_wchar),
        )
        try:
            if not api.CredWriteW(ct.byref(entry), 0):
                raise OSError
        finally:
            ct.memset(ct.addressof(blob), 0, ct.sizeof(blob))
    elif action == "remove":
        if not api.CredDeleteW(target, generic, 0) and ct.get_last_error() != missing:
            raise OSError
    else:
        result = ptr()
        if not api.CredReadW(target, generic, 0, ct.byref(result)):
            if ct.get_last_error() == missing:
                return None
            raise OSError
        try:
            entry = result.contents
            if not entry.CredentialBlob or not 0 < entry.CredentialBlobSize <= 2048:
                raise ValueError
            return ct.string_at(entry.CredentialBlob, entry.CredentialBlobSize).decode(
                "utf-16-le"
            )
        finally:
            api.CredFree(result)


def _linux(action, provider, key):
    command = {"get": "lookup", "put": "store", "remove": "clear"}[action]
    args = ["/usr/bin/secret-tool", command]
    if action == "put":
        args.append(f"--label={_SERVICE} ({provider})")
    args.extend(["service", _SERVICE, "provider", provider])
    # Only use the local desktop bus. Do not pass other API keys to the helper.
    env = {k: os.environ[k] for k in ("HOME", "XDG_RUNTIME_DIR") if k in os.environ}
    bus = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    if bus:
        if not bus.startswith("unix:") or ";" in bus:
            raise OSError
        env["DBUS_SESSION_BUS_ADDRESS"] = bus
    result = subprocess.run(
        args,
        input=key.encode("ascii") if key is not None else b"",
        cwd="/",
        env=env,
        capture_output=True,
        timeout=15,
        check=False,
    )
    # Clear can also miss a locked item. Confirm absence before reporting success.
    if result.returncode == 1 and not (result.stderr or result.stdout):
        if action == "get" or (
            action == "remove" and _linux("get", provider, None) is None
        ):
            return None
    if result.returncode:
        raise OSError
    if action == "get":
        return result.stdout.decode("ascii")


def _mac(action, provider, key):
    """Use SecItem APIs in-process so secrets never enter a command line."""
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
    missing = -25300  # errSecItemNotFound
    with ExitStack() as stack:

        def own(obj):
            if not obj:
                raise OSError
            stack.callback(cf.CFRelease, obj)
            return obj

        def text(value):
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
            kSecAttrService=text(_SERVICE),
            kSecAttrAccount=text(provider),
        )
        if action == "put":
            data = own(cf.CFDataCreate(None, key.encode(), len(key)))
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
                if not data or not 0 < size <= 1024:
                    raise ValueError
                return ct.string_at(data, size).decode("ascii")
        if code:
            raise OSError
