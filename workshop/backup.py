"""Local, checked source snapshots independent of a Git remote or an installed CAD app."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from . import core
from .sync import BASE, design, linked, require

TOP = BASE | {"AGENTS.md", "intent.json"}


def register(sub):
    save = sub.add_parser(
        "backup", help="save the current project sources to a local ZIP"
    )
    save.add_argument("name")
    save.add_argument(
        "--references", action="store_true", help="include private references too"
    )
    load = sub.add_parser(
        "restore", help="restore a local ZIP to an unused project name"
    )
    load.add_argument("archive", type=Path)


def valid(path):
    parts = path.split("/")
    if path in TOP:
        return
    require(
        len(parts) > 1 and parts[0] in ("src", "references"),
        "Unexpected project backup entry",
    )
    for p in parts:
        require(
            p
            and p.isprintable()
            and not p.startswith(".")
            and not p.endswith((" ", "."))
            and not set(p).intersection('\\:*?"<>|')
            and p.split(".")[0].lower()
            not in {
                "con",
                "prn",
                "aux",
                "nul",
                *(f"{k}{i}" for k in ("com", "lpt") for i in range(1, 10)),
            },
            f"Unportable or hidden backup path {path!r}. Review the project sources.",
        )


def inputs(folder, references):
    for key in sorted(TOP):
        path = folder / key
        require(not linked(path), f"Refusing linked source {key}")
        if path.exists() or key in BASE:
            require(path.is_file(), f"Missing project file {key}")
            yield path

    def walk(directory):
        require(not linked(directory), f"Linked directory {directory.name}")
        if not directory.exists():
            return
        for path in sorted(directory.iterdir()):
            valid(path.relative_to(folder).as_posix())
            require(not linked(path), f"Linked source {path.name}")
            if path.is_dir():
                yield from walk(path)
            else:
                require(path.is_file(), f"Unsupported file {path.name}")
                yield path

    yield from walk(folder / "src")
    if references:
        yield from walk(folder / "references")


def copy(source, dest=None):
    digest = hashlib.sha256()
    while block := source.read(1024**2):
        digest.update(block)
        if dest is not None:
            dest.write(block)
    return digest.hexdigest()


def unpack(z, stage=None):
    names = z.namelist()
    require(
        len(names) == len({k.casefold() for k in names}) and "snapshot.json" in names,
        "Missing manifest or duplicate backup files",
    )
    manifest = json.loads(z.read("snapshot.json"))
    require(
        isinstance(manifest, dict)
        and manifest.get("schema") == 1
        and isinstance(manifest.get("name"), str)
        and isinstance(manifest.get("files"), dict),
        "Invalid project backup",
    )
    name = manifest["name"]
    core.valid_name(name)
    files = manifest["files"]
    require(
        BASE <= files.keys() and files.keys() == set(names) - {"snapshot.json"},
        "Incomplete project backup",
    )
    for path, expected in files.items():
        valid(path)
        with z.open(path) as source:
            if stage is None:
                digest = copy(source)
            else:
                target = stage / path
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as out:
                    digest = copy(source, out)
        require(digest == expected, f"Backup checksum mismatch for {path}")
    design(z.read("design.toml").decode("utf8"), name)
    return name


def backup(root, name, references=False):
    core.valid_name(name)
    folder = root / "projects" / name
    require(
        not linked(folder) and not linked(folder.parent), "Refusing a linked project"
    )
    dest = root / ".cad/backups"
    require(
        not linked(dest.parent) and not linked(dest), "Refusing linked backup directory"
    )
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / (name + datetime.now(timezone.utc).strftime("-%Y%m%d-%H%M%S-%fZ.zip"))
    with TemporaryDirectory(dir=dest) as tmp:
        archive = Path(tmp) / "snapshot.zip"
        checks = {}
        with ZipFile(archive, "x", ZIP_DEFLATED) as z:
            for p in inputs(folder, references):
                key = p.relative_to(folder).as_posix()
                with p.open("rb") as source, z.open(key, "w", force_zip64=True) as out:
                    checks[key] = copy(source, out)
            z.writestr(
                "snapshot.json",
                json.dumps(dict(schema=1, name=name, files=checks), indent=2),
            )
        with ZipFile(archive) as z:
            unpack(z)
        archive.rename(path)
    return path


def restore(root, archive):
    base = root / "projects"
    require(not linked(base), "Refusing a linked projects directory")
    base.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=base) as tmp:
        stage = Path(tmp) / "source"
        try:
            with ZipFile(archive) as z:
                name = unpack(z, stage)
        except BadZipFile as exc:
            raise ValueError("Damaged project backup") from exc
        for key in ("src", "references"):
            (stage / key).mkdir(exist_ok=True)
        folder = base / name
        require(
            not folder.exists() and not linked(folder),
            "Project already exists. Restore into a different checkout.",
        )
        stage.rename(folder)
    return folder
