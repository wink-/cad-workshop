"""Select the official desktop release independently of the workshop Python runtime."""

import hashlib
import os
import platform
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

from integrations.bim import FREECAD_VERSION

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT / ".cad" / "apps" / f"freecad-{FREECAD_VERSION}"
URL = f"https://github.com/FreeCAD/FreeCAD/releases/download/{FREECAD_VERSION}/"


def package(manifest):
    system = platform.system()
    target = f"{system}-{platform.machine()}"
    if target == "Darwin-arm64" and int(platform.mac_ver()[0].split(".")[0]) >= 15:
        target += "-15"
    if target not in manifest:
        raise ValueError(f"No verified FreeCAD {FREECAD_VERSION} package for {target}")
    return manifest[target]


def desktop(home):
    patterns = {
        "Linux": ("squashfs-root/AppRun",),
        "Darwin": ("*.app/Contents/MacOS/FreeCAD",),
        "Windows": ("*/bin/FreeCAD.exe", "bin/FreeCAD.exe"),
    }
    for pattern in patterns.get(platform.system(), ()):
        for path in home.glob(pattern):
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
    return None


def console(executable):
    """Always pair the console with the selected installation. Never launch the GUI."""
    path = Path(executable)
    if path.name == "AppRun" and (path.parent / "usr/bin/freecadcmd").is_file():
        return [str(path), "freecadcmd"]
    for file in (path, path.resolve()):
        bases = [file.parent]
        if file.parent.name == "MacOS":
            bases.append(file.parent.parent / "Resources/bin")
        for base in bases:
            for name in ("FreeCADCmd.exe", "freecadcmd", "FreeCADCmd"):
                cmd = base / name
                if cmd.is_file() and os.access(cmd, os.X_OK):
                    return [str(cmd)]
    raise ValueError(
        f"FreeCADCmd missing beside {path.name}. Use the complete FreeCAD {FREECAD_VERSION} package."
    )


def environment():
    # Never inject the core's interpreter or packages into a different Python ABI.
    return {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")
    }


def version(executable):
    try:
        result = subprocess.run(
            [*console(executable), "--version"],
            env=environment(),
            capture_output=True,
            check=False,
            text=True,
            errors="replace",
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("FreeCADCmd version check failed") from exc
    match = re.search(
        r"(?m)^FreeCAD (\d+\.\d+(?:\.\d+)?)(?:\s|,|$)",
        result.stdout + "\n" + result.stderr,
    )
    if result.returncode or not match:
        raise ValueError("FreeCADCmd did not report its version")
    return match[1]


def accepts(actual):
    return actual in (FREECAD_VERSION, FREECAD_VERSION + ".0")


def require(executable):
    if not executable:
        raise ValueError(
            f"FreeCAD {FREECAD_VERSION} missing. Run cad apps bim --install"
        )
    actual = version(executable)
    if not accepts(actual):
        raise ValueError(
            f"Found FreeCAD {actual}. Require {FREECAD_VERSION}. Run cad apps bim --install"
        )
    return actual


def fetch(name, digest, target):
    local = os.environ.get("CAD_FREECAD_ARCHIVE")
    source = (
        Path(local).expanduser().open("rb")
        if local
        else urllib.request.urlopen(URL + name, timeout=120)
    )
    with source, target.open("xb") as stream:
        shutil.copyfileobj(source, stream, 1024 * 1024)
    with target.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"FreeCAD SHA-256 mismatch for {name}. Nothing installed.")


def unpack(archive, dest):
    if archive.suffix == ".AppImage":
        archive.chmod(0o700)
        subprocess.run(
            [str(archive), "--appimage-extract"],
            cwd=dest,
            check=True,
            stdout=subprocess.DEVNULL,
        )
    elif archive.suffix == ".dmg":
        mount = archive.parent / "volume"
        subprocess.run(
            [
                "hdiutil",
                "attach",
                str(archive),
                "-readonly",
                "-nobrowse",
                "-mountpoint",
                str(mount),
            ],
            check=True,
        )
        try:
            (app,) = mount.glob("*.app")
            subprocess.run(["ditto", str(app), str(dest / app.name)], check=True)
        finally:
            subprocess.run(["hdiutil", "detach", str(mount)], check=True)
    elif archive.suffix == ".7z":
        tool = shutil.which("7z") or shutil.which("7zz")
        cmd = [tool, "x", str(archive)] if tool else ["tar", "-xf", str(archive)]
        subprocess.run(cmd, cwd=dest, check=True)
    else:
        raise ValueError("Unsupported FreeCAD archive")


def install(name, digest):
    """Stage beside the destination. Never replace a different or incomplete installation."""
    if HOME.exists() or HOME.is_symlink() or HOME.parent.is_symlink():
        raise ValueError(
            f"Check the existing FreeCAD installation at {HOME} before retrying"
        )
    HOME.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=HOME.parent) as tmp:
        archive = Path(tmp) / name
        fetch(name, digest, archive)
        stage = Path(tmp) / "app"
        stage.mkdir()
        unpack(archive, stage)
        require(desktop(stage))
        stage.rename(HOME)
    print(f"Verified FreeCAD {FREECAD_VERSION} at {desktop(HOME)}")
