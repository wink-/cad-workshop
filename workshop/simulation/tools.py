"""Discover the FEM pair shipped with the verified desktop application."""

import os
import shutil
from pathlib import Path

from .. import apps, freecad


def bundled(desktop, name):
    """Locate a bundled executable without starting it or qualifying FreeCAD."""
    launcher = Path(desktop)
    if launcher.name == "AppRun" and (launcher.parent / "usr/bin" / name).is_file():
        return [desktop, name]
    cmd = Path(freecad.console(desktop)[0])
    exe = cmd.with_name(name + (".exe" if os.name == "nt" else ""))
    if exe.is_file() and os.access(exe, os.X_OK):
        return [str(exe)]


def command(name):
    """Resolve only installed programs, never a command supplied by a project."""
    if name not in ("ccx", "gmsh"):
        raise ValueError("Expected ccx or gmsh")
    variable = "CAD_" + name.upper()
    if override := os.environ.get(variable):
        path = Path(override).expanduser()
        if not (path.is_absolute() and path.is_file() and os.access(path, os.X_OK)):
            raise ValueError(f"Set {variable} to an absolute executable path")
        return [str(path)]
    desktop = apps.locate("freecad")
    if desktop:
        try:
            freecad.require(desktop)
            if found := bundled(desktop, name):
                return found
        except ValueError:
            if os.environ.get("CAD_FREECAD"):
                raise
    if found := shutil.which(name):
        return [found]
    raise ValueError(
        f"Missing {name}. Install the FreeCAD 26.3 BIM profile or set {variable}."
    )
