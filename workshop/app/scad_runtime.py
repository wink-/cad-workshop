"""A local-only, bounded OpenSCAD subprocess for prepared parametric edits.

The Linux worker is also used from Windows via WSL. It receives the selector
list and the in-memory master over a pipe. Never pass a project directory.
"""

import hashlib
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PIN = "46c599f55da8d539f970309bb636e8a84e020525b331d0307705b98167b9268e"
VERSION = "OpenSCAD 2021.01"
MAX_SOURCE = 128 * 1024
MAX_TRIANGLES = 150_000
TIME_LIMIT = 180
# Consume unterminated strings and comments once, even for malformed input.
_DIRECTIVES = re.compile(
    rb'"(?:[^"\\]|\\.)*"?|//[^\n\r]*|/\*.*?(?:\*/|\Z)|'
    rb"\b(include|use|import|import_stl|import_off|import_dxf|surface|dxf_dim|dxf_cross)\b",
    re.DOTALL,
)


def _check(source, names):
    if (
        not isinstance(source, bytes)
        or not 0 < len(source) <= MAX_SOURCE
        or b"\0" in source
        or any(m[1] for m in _DIRECTIVES.finditer(source))
    ):
        raise ValueError(
            "Use one self-contained OpenSCAD source without external files."
        )
    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= 16
        or not all(
            isinstance(n, str) and re.fullmatch("[a-z][a-z0-9_]{0,39}", n)
            for n in names
        )
        or len(set(names)) != len(names)
    ):
        raise ValueError("Expected distinct OpenSCAD part selectors.")


def _verify(root):
    digest = hashlib.sha256()
    if root.resolve() != root or not root.is_dir():
        raise ValueError("Missing OpenSCAD bundle.")
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("Invalid runtime file.")
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        if path.is_file():
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
    if digest.hexdigest() != PIN:
        raise ValueError("OpenSCAD bundle differs from its pin.")


def _sandbox(root, source, output):
    # The only writable host mount is one pre-created, disposable STL file.
    return [
        "/usr/bin/prlimit",
        "--as=3221225472",
        "--cpu=60",
        "--fsize=" + str(MAX_TRIANGLES * 50 + 84),
        "--core=0",
        "--nofile=128",
        "--",
        "/usr/bin/bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        "--ro-bind",
        str(root),
        "/runtime",
        "--dir",
        "/lib64",
        "--symlink",
        "/runtime/lib/ld-linux-x86-64.so.2",
        "/lib64/ld-linux-x86-64.so.2",
        "--dev",
        "/dev",
        "--size",
        "16777216",
        "--tmpfs",
        "/tmp",
        "--setenv",
        "LD_LIBRARY_PATH",
        "/runtime/lib",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "FONTCONFIG_FILE",
        "/runtime/fonts.conf",
        "--setenv",
        "QT_QPA_PLATFORM",
        "offscreen",
        "--ro-bind",
        str(source),
        "/job/model.scad",
        "--bind",
        str(output),
        "/job/model.stl",
        "--chdir",
        "/job",
        "--remount-ro",
        "/",
        "--",
        "/runtime/openscad",
    ]


def _worker():
    os.umask(0o077)
    root = (
        Path.home() / ".cache" / "cad-workshop" / "openscad-2021.01-amd64" / "runtime"
    )
    _verify(root)
    line = sys.stdin.buffer.readline(700)
    source = sys.stdin.buffer.read(MAX_SOURCE + 1)
    check_only = line == b"\n" and not source
    names = line.decode("ascii").strip().split()
    if not check_only:
        _check(source, names)
    deadline = time.monotonic() + TIME_LIMIT
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        src, out = Path(tmp) / "input", Path(tmp) / "output"
        src.write_bytes(source)
        argv = _sandbox(root, src, out)
        remaining = MAX_TRIANGLES * 50 + len(names) * 84
        for name in names or [""]:
            out.write_bytes(b"")
            params = (
                ["--version"]
                if check_only
                else [
                    "--hardwarnings",
                    "--export-format",
                    "binstl",
                    "-o",
                    "model.stl",
                    "-D",
                    f'part="{name}"',
                    "model.scad",
                ]
            )
            result = subprocess.run(
                argv + params,
                cwd=tmp,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE if check_only else subprocess.DEVNULL,
                env={},
                check=True,
                timeout=min(65, deadline - time.monotonic()),
            )
            if check_only:
                if result.stderr.strip() != b"OpenSCAD version 2021.01":
                    raise ValueError
                sys.stdout.buffer.write(b"ready")
                return
            if not 284 <= out.stat().st_size <= remaining:
                raise ValueError
            data = out.read_bytes()
            remaining -= len(data)
            sys.stdout.buffer.write(data)


def _invoke(payload, timeout):
    if sys.platform == "win32":
        windows = Path(os.environ["SystemRoot"])
        command = [str(windows / "System32" / "wsl.exe"), "--cd", "/", "--exec"]
        env = {
            k: os.environ[k]
            for k in ("SystemRoot", "USERPROFILE", "LOCALAPPDATA")
            if k in os.environ
        }
    elif sys.platform == "linux":
        command, env = [], {"HOME": str(Path.home())}
    else:
        raise ValueError("The isolated OpenSCAD compiler requires Linux or WSL.")
    # Pass only trusted application code via -c. No project values are part of argv.
    command += [
        "/usr/bin/python3",
        "-I",
        "-S",
        "-c",
        Path(__file__).read_text(encoding="utf8"),
    ]
    result = subprocess.run(
        command,
        input=payload,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=timeout,
        check=True,
    )
    return result.stdout


def openscad_bundle_exists() -> bool:
    candidates = (
        Path.home() / ".cache" / "workshop-start" / "openscad-2021.01-amd64" / "runtime",
        Path.home() / ".cache" / "cad-workshop" / "openscad-2021.01-amd64" / "runtime",
    )
    for bundle in candidates:
        try:
            if bundle.is_dir() and not bundle.is_symlink():
                return True
        except OSError:
            continue
    return False


def status():
    try:
        if _invoke(b"\n", 15) == b"ready":
            return {"ready": True, "detail": f"{VERSION} (isolated local compiler)"}
    except (OSError, KeyError, ValueError, subprocess.SubprocessError):
        pass
    return {
        "ready": False,
        "detail": "Isolated OpenSCAD unavailable. See docs/scad-runtime.md.",
    }


def compile_parts(source: bytes, names: list[str]) -> dict[str, bytes]:
    """Compile a bounded set of print meshes. Return no partial results."""
    _check(source, names)
    try:
        stream = _invoke((" ".join(names) + "\n").encode() + source, TIME_LIMIT + 15)
        if len(stream) > MAX_TRIANGLES * 50 + len(names) * 84:
            raise ValueError
        offset = 0
        parts = {}
        for name in names:
            count = struct.unpack_from("<I", stream, offset + 80)[0]
            end = offset + 84 + count * 50
            if count < 4 or end > len(stream):
                raise ValueError
            parts[name] = stream[offset:end]
            offset = end
        if offset != len(stream):
            raise ValueError
        return parts
    except (OSError, KeyError, ValueError, struct.error, subprocess.SubprocessError):
        raise ValueError(
            "OpenSCAD could not compile the selected parts within the local limits. "
            "Check the source, selectors and isolated compiler."
        ) from None


if __name__ == "__main__":
    _worker()
