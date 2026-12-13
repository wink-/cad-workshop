"""Current user's local API credentials. No project files or plaintext fallback."""

import ctypes as ct
import os
import subprocess
import sys
from contextlib import ExitStack

PROVIDERS = ("openai", "gemini", "openrouter", "anthropic")
_SERVICE = "CAD Workshop API"


class Unavailable(ValueError):
    """The OS key store could not complete an operation."""


def name():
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


def _access(action, provider, key=None):
    if provider not in PROVIDERS:
        raise ValueError("Choose a supported API provider.")
    if action == "put" and not _valid(key):
        raise ValueError("Expected one API key without whitespace.")
    try:
        backend = {"win32": _windows, "darwin": _mac, "linux": _linux}[sys.platform]
        value = backend(action, provider, key)
        if value is None or _valid(value):
            return value
    except (
        OSError,
        ValueError,
        AttributeError,
        KeyError,
        ct.ArgumentError,
        subprocess.SubprocessError,
    ):
        # Neither decode errors nor helper output should be exposed to callers.
        pass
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
