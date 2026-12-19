"""Publish exactly one validated core revision. Verify the archive without extracting it."""

import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as ZlibError

from . import apps, core, fleet, intent
from .parts.catalog import require
from .review import records


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def version():
    root = apps.ROOT
    commit = None
    if (root / ".git").exists():
        try:
            commit = subprocess.check_output(
                ["git", "rev-parse", "--verify", "HEAD"],
                cwd=root,
                env=os.environ.copy(),
                text=True,
                # A demo server may be waiting on its own Windows control pipe.
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            ).strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return dict(
        version=core.read_toml(root / "pyproject.toml")["project"]["version"],
        git_head=commit,
        engine_sha256=fleet.fingerprint(),
        python=platform.python_version(),
        lock_sha256=records.sha(
            (root / "uv.lock").read_bytes().replace(b"\r\n", b"\n")
        ),
    )


def examine(archive):
    items = archive.infolist()
    names = set(archive.namelist())
    require(
        "manifest.json" in names and len(items) == len(names) and len(items) <= 64,
        "Missing manifest or duplicate member",
    )
    require(sum(i.file_size for i in items) <= 512 * 1024**2, "Archive exceeds 512 MiB")
    for item in items:
        require(
            item.filename == item.orig_filename
            and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
            and not item.flag_bits & 1
            and item.compress_type in (ZIP_STORED, ZIP_DEFLATED),
            "Unsupported member type",
        )

    def small(name):
        require(
            name in names and archive.getinfo(name).file_size <= 4 * 1024**2,
            "Missing or oversized release metadata",
        )
        return archive.read(name).decode("utf-8-sig")

    m = json.loads(small("manifest.json"))
    require(
        isinstance(m, dict)
        and m.get("schema") == 1
        and isinstance(m.get("project"), str),
        "Invalid release manifest",
    )
    name = m["project"]
    core.valid_name(name)
    kind = m.get("kind")
    expected = set(core.workflow(kind).FILES)
    require(
        names == expected | {"checks.json", "manifest.json"},
        "Unexpected or missing export",
    )
    require(
        isinstance(m.get("revision"), str)
        and re.fullmatch(records.PREFIX[kind] + r"-\d{8}-\d{6}-\d{6}Z", m["revision"]),
        "Invalid revision ID",
    )
    checks = json.loads(small("checks.json"))
    source = tomllib.loads(small("design.toml"))
    require(
        isinstance(checks, dict)
        and source.get("name") == name
        and source.get("kind") == kind
        and (
            checks.get("project") == name
            if kind == "part"
            else checks.get("kind") == kind
        ),
        "Design identity mismatch",
    )
    hashes = {}
    for key in sorted(expected | {"checks.json"}):
        with archive.open(key) as f:
            hashes[key] = hashlib.file_digest(f, "sha256").hexdigest()
    require(
        hashes == m.get("sha256")
        and hashes.pop("checks.json") == m.get("record_sha256")
        and hashes["design.toml"] == m.get("source_sha256")
        and hashes == checks.get("sha256"),
        "Release integrity check failed",
    )
    return m


def verify(path, expected=None):
    path = records.regular(path)
    with path.open("rb") as f:
        checksum = hashlib.file_digest(f, "sha256").hexdigest()
        require(
            expected is None or checksum == expected.lower(),
            "Archive SHA-256 does not match",
        )
        f.seek(0)
        try:
            with ZipFile(f) as archive:
                m = examine(archive)
        except (
            BadZipFile,
            RuntimeError,
            ZlibError,
            EOFError,
            NotImplementedError,
        ) as exc:
            raise ValueError("Invalid design ZIP") from exc
    return {
        "archive": str(path),
        "archive_sha256": checksum,
        "verified": True,
        "manifest": m,
    }


def release(folder):
    spec = intent.current(folder)
    before = records.read(folder)
    workflow = core.workflow(before.kind)
    checked = workflow.validate(folder)[0]
    require(checked == before.directory, "Latest build changed during validation")
    intent.enforce(before, spec)
    review = records.describe(before)
    m = dict(
        schema=1,
        project=folder.name,
        **before.identity(),
        verified_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        validator=version(),
        assumptions=review["assumptions"],
        findings=review["findings"],
        scope="Core design and checked exports only. Review physical fit, materials, fabrication, structure and site requirements separately.",
        sha256={**before.report["sha256"], "checks.json": before.digest},
    )
    if spec is not None:
        m["intent_sha256"] = intent.digest(spec)
    output = folder / "releases"
    output.mkdir(exist_ok=True)
    records.regular(output, True)
    dest = output / f"{folder.name}-{checked.name}.zip"
    require(
        not dest.exists(),
        "This revision is already packaged. Use cad verify-release or build a new revision.",
    )
    with TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp) / "design.zip"
        with ZipFile(stage, "x", compression=ZIP_DEFLATED) as archive:
            archive.writestr(
                "manifest.json", json.dumps(m, indent=2, allow_nan=False) + "\n"
            )
            for key in sorted(m["sha256"]):
                archive.write(records.regular(checked / key), key)
        result = verify(stage)
        require(
            records.read(folder).identity() == before.identity()
            and intent.digest(intent.current(folder)) == intent.digest(spec),
            "Revision changed during packaging",
        )
        # Reserve the final name exclusively, even when two releases race.
        with dest.open("xb"):
            pass
        try:
            os.replace(stage, dest)
        except OSError:
            dest.unlink()
            raise
    return {**result, "archive": str(dest)}


def register(sub):
    cmd = sub.add_parser("release", help="export one validated design locally")
    cmd.add_argument("name")
    cmd.add_argument("--json", action="store_true")
    cmd = sub.add_parser("verify-release", help="check a design ZIP without unpacking")
    cmd.add_argument("archive", type=Path)
    cmd.add_argument("--sha256", help="expected hash from a trusted source")
    cmd.add_argument("--json", action="store_true")


def run(args):
    result = (
        release(records.project(args.name))
        if args.command == "release"
        else verify(args.archive, args.sha256)
    )
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("Checked", result["manifest"]["revision"])
        print(result["archive"])
        print("SHA-256", result["archive_sha256"])
        print(
            "The archive contains design inputs and check details. Review before sharing."
        )
    return 0
