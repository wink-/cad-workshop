"""Locate native tools. Only the explicit apps --install command changes software."""

import os
import platform
import shutil
import subprocess
import tomllib
from pathlib import Path

from . import freecad

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = tomllib.loads((ROOT / "setup/apps.toml").read_text(encoding="utf8"))
APPS = MANIFEST["apps"]
PROFILES = MANIFEST["profiles"]


def locate(name):
    override = os.environ.get("CAD_" + name.upper())
    if override:
        path = Path(override).expanduser()
        return str(path) if path.is_file() and os.access(path, os.X_OK) else None
    if name == "freecad" and (managed := freecad.desktop(freecad.HOME)):
        return managed
    app = APPS[name]
    for command in app["commands"]:
        if found := shutil.which(command):
            return found
    system = platform.system()
    if system == "Windows":
        bases = [
            Path(os.environ[key])
            for key in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")
            if key in os.environ
        ]
        if "LocalAppData" in os.environ:
            bases.append(Path(os.environ["LocalAppData"]) / "Programs")
        patterns = app.get("windows", [])
    elif system == "Darwin":
        bases = [Path("/Applications"), Path.home() / "Applications"]
        patterns = app.get("mac", [])
    else:
        bases = [Path.home() / ".local/bin"]
        patterns = app["commands"]
    for base in bases:
        for pattern in patterns:
            for file in sorted(base.glob(pattern), reverse=True):
                if file.is_file() and os.access(file, os.X_OK):
                    return str(file)
    return None


def selected(profiles):
    return list(
        dict.fromkeys(name for profile in profiles for name in PROFILES[profile])
    )


def linux_package_manager():
    """Return the first supported Linux package manager found on PATH."""
    for name in ("apt-get", "pacman"):
        if shutil.which(name):
            return name
    return None


def command_for(app, system, manager=None):
    if system == "Windows":
        return [
            "winget",
            "install",
            "--exact",
            "--id",
            app["winget"],
            "--source",
            "winget",
            "--no-upgrade",
            "--accept-source-agreements",
            "--accept-package-agreements",
        ]
    if system == "Darwin":
        return ["brew", "install", *app["brew"]]
    if system == "Linux":
        if "npm" in app:
            return [
                "npm",
                "install",
                "--global",
                "--prefix",
                str(Path.home() / ".local"),
                app["npm"],
            ]
        pkg_mgr = manager or linux_package_manager() or "apt-get"
        if pkg_mgr == "apt-get":
            if "apt" not in app:
                raise ValueError("No apt package configured for this app.")
            return ["sudo", "apt-get", "install", "-y", app["apt"]]
        if pkg_mgr == "pacman":
            if "pacman" not in app:
                raise ValueError("No pacman package configured for this app.")
            return ["sudo", "pacman", "-S", "--needed", "--noconfirm", app["pacman"]]
        raise ValueError(f"No package manager configured for {system}: {pkg_mgr}")
    raise ValueError(f"No package manager configured for {system}")


def provision(profiles, install):
    """Install missing apps, continuing past individual failures so a re-run resumes."""
    pending = []
    installed = []
    failed = []
    for name in selected(profiles):
        found = locate(name)
        if name == "freecad":
            try:
                actual = freecad.require(found)
            except ValueError as exc:
                if os.environ.get("CAD_FREECAD"):
                    raise ValueError(
                        f"{exc}. Correct or clear the FreeCAD override first."
                    ) from exc
                asset = freecad.package(APPS[name]["packages"])
                print(
                    f"Install {asset[0]} into {freecad.HOME} after SHA-256 verification."
                )
                if install:
                    try:
                        freecad.install(*asset)
                        installed.append(name)
                    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                        failed.append(name)
                        print(
                            f"Install failed for {name}: {exc}",
                            flush=True,
                        )
            else:
                print(f"Found FreeCAD {actual}: {found}")
        elif found:
            print(f"Found {name}: {found}")
        elif os.environ.get("CAD_" + name.upper()):
            raise ValueError(f"Correct or clear CAD_{name.upper()} first.")
        else:
            command = command_for(APPS[name], platform.system())
            print(subprocess.list2cmdline(command), flush=True)
            pending.append((name, command))
    if not install:
        print("Preview only. Add --install to run the listed commands.")
        return {"installed": [], "failed": []}
    for name, command in pending:
        manager = command[1] if command[0] == "sudo" else command[0]
        if not shutil.which(manager) or not shutil.which(command[0]):
            failed.append(name)
            print(
                f"Install failed for {name}: missing {manager} or {command[0]}. "
                "See docs/deployment.md.",
                flush=True,
            )
            continue
        try:
            subprocess.run(command, check=True)
            installed.append(name)
        except subprocess.CalledProcessError as exc:
            failed.append(name)
            print(
                f"Install failed for {name} (exit {exc.returncode}). "
                "Continuing with the remaining installs; re-run `cad setup --apply` to retry.",
                flush=True,
            )
    if pending:
        if failed:
            print("Failed installs: " + ", ".join(sorted(set(failed))))
        print(
            "Restart the terminal and run doctor with the chosen profiles to confirm detection."
        )
    return {"installed": installed, "failed": failed}
