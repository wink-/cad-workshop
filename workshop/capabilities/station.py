"""Join native discovery to the fixed workshop registries without launching CAD apps."""

import os
import platform
import re
import shutil
from dataclasses import dataclass
from functools import lru_cache
from importlib import metadata
from pathlib import Path

from .. import apps, core, freecad, intent, manufacturing, resources, simulation
from ..lab import hardware, inventory, stock
from ..parts import catalog
from ..review.records import regular, sha
from ..simulation import tools
from . import store

_ORIG_META_VERSION = metadata.version


@lru_cache(maxsize=64)
def _dist_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def version(value):
    if isinstance(value, str) and re.fullmatch(
        r"\d+(?:\.\d+){1,4}(?:\.post\d+)?", value
    ):
        return value
    return None


def executable(name, variable=None):
    override = variable and os.environ.get(variable)
    if override:
        path = Path(override).expanduser()
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
        return None
    return shutil.which(name)


def programs():
    paths = {key: apps.locate(key) for key in apps.APPS}
    for name in ("ccx", "gmsh"):
        bundled = None
        key = "CAD_" + name.upper()
        if paths["freecad"] and not os.environ.get(key):
            try:
                command = tools.bundled(paths["freecad"], name)
                if command:
                    bundled = (
                        command[0]
                        if len(command) == 1
                        else (Path(command[0]).parent / "usr/bin" / name)
                    )
            except (OSError, ValueError):
                pass
        paths[name] = bundled or executable(name, key)
    paths.update(
        elmer=executable("ElmerSolver", "CAD_ELMER_SOLVER"),
        energyplus=executable("energyplus", "CAD_ENERGYPLUS"),
        pychrono_python=executable("pychrono-python", "CAD_PYCHRONO"),
        ollama=executable("ollama"),
        gemini_api=executable("gemini-api", "CAD_GEMINI_API"),
    )
    if not paths.get("kicad"):
        paths["kicad"] = executable("kicad-cli", "CAD_KICAD_CLI")
    from ..simulation.airflow.foam import executable as foam

    for name in ("blockMesh", "checkMesh", "icoFoam"):
        try:
            paths[name] = foam(name)
        except ValueError:
            paths[name] = None
    return paths


def stamp(path):
    """Detect routine upgrades without persisting user paths or executing programs."""
    if path:
        file = Path(path).resolve()
        stat = file.stat()
        return intent.digest([str(file), stat.st_size, stat.st_mtime_ns])
    return None


def local_models(*, names=False):
    """Inspect manifest metadata only. Names are private, explicit CLI output."""
    root = Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama/models")
    field = {"manifests": None, "largest_weights_mib": None}
    if not root.is_absolute() or str(root).startswith(("//", "\\\\")):
        return field
    try:
        if not root.exists():
            return field
        manifests = regular(regular(root, True) / "manifests", True)
        sizes = []
        for registry in manifests.iterdir():
            for namespace in regular(registry, True).iterdir():
                for model in regular(namespace, True).iterdir():
                    for tag in regular(model, True).iterdir():
                        if len(sizes) >= 512:
                            return field
                        entry = intent.read(tag)
                        weights = 0
                        for layer in entry["layers"]:
                            size = layer["size"]
                            if (
                                layer.get("mediaType")
                                == "application/vnd.ollama.image.model"
                                and type(size) is int
                                and 0 < size < 2**50
                            ):
                                weights += size
                        key = f"{model.name}:{tag.name}"
                        sizes.append((key, (weights + 2**20 - 1) // 2**20))
        if names:
            field["models"] = [
                {"tag": name, "weights_mib": size or None}
                for name, size in sorted(sizes)
                if re.fullmatch(r"[\w.-]{1,128}:[\w.-]{1,128}", name)
            ]
        return {
            **field,
            "manifests": len(sizes),
            "largest_weights_mib": max((size for _, size in sizes), default=0) or None,
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return field


@dataclass
class Snapshot:
    facts: dict
    capabilities: dict
    signature: str
    renderer: str | None
    status: dict


def discover():
    info = inventory.discover()
    paths = programs()
    blender = paths["blender"]
    saved = hardware.settings()
    renderer = hardware.fingerprint(info, Path(blender).resolve()) if blender else None
    status = hardware.resolve(info, blender, saved, renderer)
    software = {
        name: {"installed": bool(path), "version": None} for name, path in paths.items()
    }
    software["python"] = {"installed": True, "version": platform.python_version()}
    for dependency in core.read_toml(apps.ROOT / "pyproject.toml")["project"][
        "dependencies"
    ]:
        name, expected = dependency.split("==")
        if metadata.version is _ORIG_META_VERSION:
            actual = _dist_version(name)
        else:
            try:
                actual = metadata.version(name)
            except metadata.PackageNotFoundError:
                actual = None
        software[name] = {
            "installed": actual is not None,
            "version": version(actual),
            "matches_pin": actual == expected,
        }
    facts = {
        "os": info["os"],
        "cpu": info["cpu"],
        "ram_total_mib": info["ram"]["total_mib"],
        "gpus": info["gpus"],
        "vulkan": info["vulkan"],
        **resources.features(),
        "software": software,
        "formats": ["STEP", "STL", "3MF", "DXF", "IFC", "PDF", "SVG", "GLB"],
        "studies": list(simulation.STUDIES),
        "processes": list(manufacturing.PROCESSES),
        "example_profiles": sorted(
            p.stem for p in (catalog.PROFILES / "print").glob("*.toml")
        ),
        "local_models": local_models(),
    }
    stamps = {name: stamp(path) for name, path in paths.items()}
    if paths["freecad"]:
        try:
            stamps["console"] = stamp(freecad.console(paths["freecad"])[0])
        except ValueError:
            pass
    signature = intent.digest(
        {
            "version": platform.version(),
            "facts": facts,
            "programs": stamps,
            "renderer": renderer,
            "lock": sha((core.ROOT / "uv.lock").read_bytes()),
        }
    )
    software["blender"]["version"] = version(status["version"])
    checks = resolve(status, saved)
    return Snapshot(facts, checks, signature, renderer, status)


def resolve(status, saved):
    tests = status["tests"]
    passed = [b for b in stock.BACKENDS if hardware.passed(tests.get(b))]
    verified = passed if "CPU" in passed else []
    vulkan = status["vulkan_test"]
    try:
        at = store.timestamp(status["verified_at"])
    except (ValueError, TypeError):
        at = None
    return {
        "mode": "auto" if saved.get("mode") == "auto" else "CPU",
        "current": status["current"],
        "probe_incomplete": saved.get("incomplete") is True,
        "selected": status["selected"],
        "verified_at": at,
        "verified": verified,
        "failed": [b for b in stock.BACKENDS if b in tests and b not in verified],
        "engines": [
            e
            for e in ("CYCLES", "BLENDER_EEVEE", "BLENDER_WORKBENCH")
            if e in status["engines"]
        ],
        "enumerated": [b for b in stock.BACKENDS if status["devices"].get(b)],
        "vulkan_verified": isinstance(vulkan, dict)
        and vulkan.get("ok") is True
        and vulkan.get("backend") == "VULKAN",
        "vulkan_failed": vulkan is not None
        and not (isinstance(vulkan, dict) and vulkan.get("ok") is True),
    }


def doctor_checks(report):
    rows = {row["check"]: row["status"] == "ok" for row in report["checks"]}
    return {
        "reference": rows.get("CAD round trip", False),
        "runtime": all(
            rows.get(name, False)
            for name in ("python", "environment", "dependency lock")
        ),
        "freecad": version(report["freecad"]),
        "checked_at": store.now(),
    }
