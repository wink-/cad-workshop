"""Bind process evidence to exact CAD inputs. Never extract or execute a supplied archive."""

import hashlib
import json
import re
import stat
import tomllib
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as ZlibError

from .. import core, evidence, handoff
from ..parts.catalog import require
from ..review.records import regular
from . import PROCESSES, module

# Archive schema 1. List deliverables explicitly, including shared CAD files.
COMMON = {
    "index.html",
    "design.toml",
    "settings.toml",
    "cad/model.step",
    "cad/print.3mf",
    "cad/checks.json",
    "results.json",
    "source.json",
    "preview.svg",
}
DELIVERABLES = {
    "fdm": {"oriented.3mf", "orientations.csv"},
    "multimaterial": {"multimaterial.3mf", "materials.csv"},
    "cnc": {"setup.step", "setup.dxf", "operations.csv"},
    "laser": {
        "nominal.dxf",
        "compensated.dxf",
        "contours.csv",
        "placements.csv",
        "sheets.csv",
    },
    "sheetmetal": {
        "cut.dxf",
        "folded.html",
        "flat.dxf",
        "flat.step",
        "folded.step",
        "bends.csv",
        "holes.csv",
        "instructions.md",
    },
    "router": {
        "router-guide.dxf",
        "router-guide.step",
        "router-guide.pdf",
        "guide.csv",
    },
    "drawing": {"drawing.pdf", "drawing.dxf", "dimensions.csv", "holes.csv"},
}
MAX_BYTES = 512 * 1024**2


def layout(key, kind, files):
    require(isinstance(key, str) and key in PROCESSES, "Unknown manufacturing route")
    require(kind in module(key).KINDS, "Incompatible CAD project")
    expected = COMMON | DELIVERABLES[key]
    if key == "laser":
        sheets = {f for f in files if re.fullmatch(r"sheet-[0-9]{3}\.dxf", f)}
        require(
            sheets
            and sheets == {f"sheet-{n:03}.dxf" for n in range(1, len(sheets) + 1)},
            "Missing laser sheets",
        )
        expected |= sheets
    elif kind in ("profile", "part"):
        expected.add("cad/nominal.dxf")
    require(
        files == expected,
        f"Unexpected or missing manufacturing files: {sorted(files ^ expected)}",
    )


def inspect(read, hashes, packed):
    def obj(name):
        data = json.loads(read(name))
        require(isinstance(data, dict), f"Invalid {name}")
        return data

    require(
        obj("checks.json") == {"schema": 1, "sha256": hashes},
        "Manufacturing files changed. Rerun the job.",
    )
    meta = obj("source.json")
    key = meta.get("process")
    record = meta.get("source")
    require(
        meta.get("schema") == 1
        and isinstance(record, dict)
        and meta.get("packed") is packed,
        "Invalid manufacturing record or missing package",
    )
    design = tomllib.loads(read("design.toml").decode("utf-8-sig"))
    kind = design.get("kind")
    layout(key, kind, set(hashes))
    name = record.get("project")
    require(isinstance(name, str), "Invalid project ID")
    core.valid_name(name)
    revision = record.get("revision")
    prefix = "build" if kind == "part" else kind
    require(
        design.get("name") == name
        and record.get("kind") == kind
        and isinstance(revision, str)
        and re.fullmatch(prefix + r"-\d{8}-\d{6}-\d{6}Z", revision),
        "Incorrect manufacturing source identity",
    )
    cad = obj("cad/checks.json")
    expected = cad.get("sha256")
    require(
        isinstance(expected, dict)
        and record.get("sha256")
        == {**expected, "checks.json": hashes["cad/checks.json"]}
        and expected.get("design.toml") == hashes["design.toml"]
        and all(
            expected.get(f) == hashes["cad/" + f] for f in ("model.step", "print.3mf")
        )
        and meta.get("settings_sha256") == hashes["settings.toml"],
        "CAD or settings digest mismatch",
    )
    result = obj("results.json")
    evidence.check_result(result, require_engine=False)
    return {
        "process": key,
        "project": name,
        "revision": revision,
        "kind": kind,
        "metrics": result["metrics"],
        "checks": result["checks"],
        "warnings": result.get("warnings", []),
    }


def seal(stage, pack):
    hashes = evidence.inventory(stage)
    evidence.write(stage / "checks.json", {"schema": 1, "sha256": hashes})
    if pack:
        with ZipFile(stage / "package.zip", "x", ZIP_DEFLATED) as archive:
            for file in sorted([*hashes, "checks.json"]):
                archive.write(stage / file, file)


def examine(archive):
    entries = archive.infolist()
    names = set(archive.namelist())
    require(
        0 < len(entries) == len(names) <= 1100 and "checks.json" in names,
        "Missing manifest or duplicate ZIP member",
    )
    require(
        sum(i.file_size for i in entries) <= MAX_BYTES,
        "Manufacturing ZIP exceeds 512 MiB",
    )
    for item in entries:
        require(
            item.filename == item.orig_filename
            and re.fullmatch(r"(?:cad/)?[A-Za-z0-9][A-Za-z0-9._-]*", item.filename)
            and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
            and not item.flag_bits & 1
            and item.compress_type in (ZIP_STORED, ZIP_DEFLATED),
            "Unsupported ZIP member",
        )

    def small(name):
        require(
            name in names and archive.getinfo(name).file_size <= 8 * 1024**2,
            "Missing or oversized manufacturing metadata",
        )
        return archive.read(name)

    hashes = {}
    for name in names - {"checks.json"}:
        with archive.open(name) as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    result = inspect(small, hashes, True)
    return result, evidence.digest(small("checks.json"))


def verify(path, expected=None, *, manifest_digest=None):
    with regular(path).open("rb") as stream:
        sha = hashlib.file_digest(stream, "sha256").hexdigest()
        require(
            expected is None or expected.lower() == sha,
            "Archive SHA-256 does not match",
        )
        stream.seek(0)
        try:
            with ZipFile(stream) as archive:
                result, manifest = examine(archive)
        except (
            BadZipFile,
            RuntimeError,
            EOFError,
            NotImplementedError,
            ZlibError,
        ) as exc:
            raise ValueError("Invalid manufacturing ZIP") from exc
    require(
        manifest_digest is None or manifest_digest == manifest,
        "Package differs from the local job",
    )
    return {
        "ok": True,
        **result,
        "archive": str(path),
        "archive_sha256": sha,
        "verified": True,
    }


def check(stage, key, record, raw, pack):
    regular(stage, directory=True)
    archive = stage / "package.zip"
    hashes = evidence.inventory(stage, exclude=("package.zip",))
    require(not archive.exists() or archive.is_file(), "Invalid package path")
    summary = inspect(
        lambda name: (stage / name).read_bytes(), hashes, archive.exists()
    )
    meta = evidence.read(stage / "source.json")
    require(
        meta["process"] == key
        and meta["source"] == record
        and (stage / "settings.toml").read_bytes() == raw,
        "Manufacturing settings or CAD revision changed. Rerun the job.",
    )
    require(
        not pack or archive.is_file(), "Latest job has no package. Rerun with --pack."
    )
    if archive.is_file():
        result = verify(archive, manifest_digest=handoff.digest(stage / "checks.json"))
        summary["archive_sha256"] = result["archive_sha256"]
    return summary
