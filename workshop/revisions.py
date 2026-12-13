"""Publish complete plan and building revisions only after export read-back."""

import hashlib
import json
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory


def source(folder):
    raw = (folder / "design.toml").read_bytes()
    data = tomllib.loads(raw.decode("utf-8-sig"))
    if data.get("name") != folder.name:
        raise ValueError("design.toml name must match project directory")
    return raw, data


def hashes(folder, files):
    return {
        file: hashlib.sha256((folder / file).read_bytes()).hexdigest() for file in files
    }


def publish(folder, kind, inputs, draw, report, files, paper, scale, out):
    raw, *args = inputs(folder, paper, scale)
    out = out or folder / "out"
    out.mkdir(exist_ok=True)
    dest = out / datetime.now(timezone.utc).strftime(f"{kind}-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / "revision"
        stage.mkdir()
        (stage / "design.toml").write_bytes(raw)
        draw(stage, *args)
        result = report(stage, *args)
        result["sha256"] = hashes(stage, files)
        (stage / "checks.json").write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf8"
        )
        stage.rename(dest)
    return dest, result


def validate(folder, kind, inputs, report, files):
    builds = sorted(d for d in (folder / "out").glob(f"{kind}-*Z") if d.is_dir())
    if not builds:
        raise ValueError(f"Run cad build {folder.name} first.")
    dest = builds[-1]
    data = json.loads((dest / "checks.json").read_text(encoding="utf8"))
    if not isinstance(data, dict) or data.get("kind") != kind:
        raise ValueError(f"Invalid {kind} report")
    raw, *args = inputs(folder, data.get("paper"), data.get("scale"))
    if raw != (dest / "design.toml").read_bytes():
        raise ValueError("Design changed. Rebuild the project.")
    digests = hashes(dest, files)
    if digests != data.get("sha256"):
        raise ValueError("Export files changed. Rebuild the project.")
    if (report(dest, *args) | {"sha256": digests}) != data:
        raise ValueError("Validation report differs. Rebuild the project.")
    return dest, data
