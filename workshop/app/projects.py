"""Work with native Workshop projects. Only explicit saves change the master."""

import copy
import json
import os
import re
import shutil
import threading
import tomllib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, intent
from ..parts.catalog import require
from ..review import delta, model, records
from . import cache, cart_comparison, dimensions, preview


def history(folder):
    source = folder / "design.toml"
    records.regular(source)
    kind = records.kind_of(folder)
    out = folder / "out"
    if out.exists() or out.is_symlink() or out.is_junction():
        records.regular(out, True)
    prefix = records.PREFIX[kind]
    return sorted(
        p.name
        for p in out.glob(prefix + "-*Z")
        if re.fullmatch(prefix + r"-\d{8}-\d{6}-\d{6}Z", p.name)
    )


def folder_at(root, name):
    core.valid_name(name)
    folder = records.regular(records.regular(root, True) / name, True)
    records.regular(folder / "design.toml")
    require(
        folder.name == name
        and core.read_toml(folder / "design.toml").get("name") == name,
        "Project name does not match design.toml",
    )
    return folder


def _current_mfg_drawing(folder, rec):
    out = folder / "out"
    if not (out.exists() or out.is_symlink() or out.is_junction()):
        return None
    try:
        out = records.regular(out, True)
        candidates = sorted(
            (p for p in out.glob("mfg-drawing-*") if p.is_dir()),
            key=lambda p: p.name,
            reverse=True,
        )
    except (OSError, ValueError):
        return None
    expected_rev = rec.directory.name
    for d in candidates:
        try:
            d = records.regular(d, True)
            source = json.loads(records.regular(d / "source.json").read_bytes())
            if (
                not isinstance(source, dict)
                or not isinstance(source.get("source"), dict)
                or source["source"].get("revision") != expected_rev
            ):
                continue
            checks = json.loads(records.regular(d / "checks.json").read_bytes())
            hashes = checks.get("sha256") if isinstance(checks, dict) else None
            expected_sha = hashes.get("drawing.pdf") if isinstance(hashes, dict) else None
            if not isinstance(expected_sha, str) or not expected_sha:
                return None
            pdf_path = records.regular(d / "drawing.pdf")
            blob = pdf_path.read_bytes()
            if records.sha(blob) != expected_sha:
                return None
            return pdf_path
        except (OSError, ValueError, KeyError, TypeError):
            return None
    return None


_DESCRIBE_LOCK = threading.Lock()
_DESCRIBE_CACHE: dict[str, tuple[tuple, dict]] = {}
_MAX_DESCRIBE_CACHE = 128


def _stat_sig(path: Path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _describe_fingerprint(folder: Path, versions: list[str]):
    design_sig = _stat_sig(folder / "design.toml")
    intent_sig = _stat_sig(folder / "intent.json")
    latest = versions[-1] if versions else ""
    rev_dir = folder / "out" / latest if latest else None
    rev_sig = _stat_sig(rev_dir) if rev_dir else None
    checks_sig = _stat_sig(rev_dir / "checks.json") if rev_dir else None
    out = folder / "out"
    mfg_sig = None
    if out.is_dir() and not out.is_symlink():
        try:
            cands = sorted(
                (p for p in out.glob("mfg-drawing-*") if p.is_dir()),
                key=lambda p: p.name,
                reverse=True,
            )
            if cands:
                top = cands[0]
                mfg_sig = (top.name, _stat_sig(top / "drawing.pdf"), _stat_sig(top / "checks.json"))
        except OSError:
            mfg_sig = None
    return (design_sig, intent_sig, latest, rev_sig, checks_sig, mfg_sig)


def describe(folder):
    versions = history(folder)
    key = str(folder.resolve())
    fp = _describe_fingerprint(folder, versions)
    with _DESCRIBE_LOCK:
        cached = _DESCRIBE_CACHE.get(key)
        if cached is not None and cached[0] == fp:
            return copy.deepcopy(cached[1])
    raw = (folder / "design.toml").read_bytes()
    data = tomllib.loads(raw.decode("utf-8-sig"))
    values = dimensions.editable(raw, data)
    info = {
        "name": folder.name,
        "kind": data["kind"],
        "units": data.get("units", "mm"),
        "parameters": values,
        "revisions": versions,
        "sha": records.sha(raw),
        "revision": versions[-1] if versions else "",
        "status": "Unbuilt",
        "updated": (folder / "design.toml").stat().st_mtime,
        "files": [],
    }
    if versions:
        directory = records.regular(folder / "out" / versions[-1], True)
        info["updated"] = max(info["updated"], directory.stat().st_mtime)
        try:
            rec = records.read(folder)
            review = records.describe(rec)
            spec = intent.current(folder)
            assessment = intent.evaluate(rec, spec) if spec is not None else None
            info.update(
                intent=assessment,
                intent_sha=intent.digest(spec),
                status="Review"
                if any(item.get("code") != "CONCEPT_ONLY" for item in review["findings"])
                or (assessment and not assessment["ok"])
                else "Current",
                files=list(rec.report["sha256"]),
                metrics=review["metrics"],
                findings=review["findings"],
                assumptions=review["assumptions"],
                digest=rec.digest,
            )
            if _current_mfg_drawing(folder, rec) is not None:
                info["drawing_files"] = ["mfg-drawing/drawing.pdf"]
        except (ValueError, KeyError, OSError, TypeError) as exc:
            info.update(status="Rebuild", error=str(exc))
    with _DESCRIBE_LOCK:
        if key in _DESCRIBE_CACHE:
            _DESCRIBE_CACHE.pop(key, None)
        elif len(_DESCRIBE_CACHE) >= _MAX_DESCRIBE_CACHE:
            oldest = next(iter(_DESCRIBE_CACHE))
            _DESCRIBE_CACHE.pop(oldest, None)
        _DESCRIBE_CACHE[key] = (fp, copy.deepcopy(info))
    return info


def projects(root):
    result = []
    for entry in records.regular(root, True).iterdir():
        if not entry.is_dir():
            continue
        try:
            core.valid_name(entry.name)
        except ValueError:
            continue
        try:
            if is_assembly(entry):
                from . import assembly_edits

                result.append(assembly_edits.open_design(entry).info)
            else:
                result.append(describe(folder_at(root, entry.name)))
        except (ValueError, KeyError, OSError, TypeError, IndexError) as exc:
            msg = str(exc) or type(exc).__name__
            for variant in {str(root), str(root.parent)}:
                if variant:
                    msg = msg.replace(variant, "<workspace>")
            result.append(
                {
                    "name": entry.name,
                    "kind": "unknown",
                    "status": "Check files",
                    "updated": 0,
                    "files": [],
                    "revisions": [],
                    "error": msg,
                }
            )
    return sorted(result, key=lambda item: item["updated"], reverse=True)


def is_assembly(folder):
    records.regular(folder, True)
    source = folder / "src"
    return (
        not (folder / "design.toml").exists()
        and source.is_dir()
        and (records.regular(source, True) / "assembly.json").is_file()
    )


def assembly_action(root, request):
    """Only assemble known local mesh assets. Never accept client paths or transforms."""
    from . import assembly_edits, mesh_assembly

    name = request.get("name")
    require(isinstance(name, str), "Select an assembly.")
    core.valid_name(name)
    folder = records.regular(root, True) / name
    require(is_assembly(folder), "Select an assembly project.")
    op = request["op"]
    fields = {"op", "name", "sha", "digest", "revision"}
    design = assembly_edits.open_design(folder)
    info = design.info
    folder = design.folder
    if design.profile:
        fields.add("edit_id")
        require(
            request.get("edit_id") == info["edit_id"],
            "Version changed. Refresh the workspace first.",
        )
    if op == "assembly-file":
        fields.add("file")
    require(request.keys() == fields, "Unexpected assembly options.")
    require(
        all(request[k] == info[k] for k in ("sha", "digest", "revision")),
        "Assembly changed. Refresh the workspace first.",
    )
    if op == "assembly-build":
        return mesh_assembly.build(folder)
    require(info["status"] == "Current", "Build the assembly first.")
    if op == "assembly-mesh":
        return {"mesh": mesh_assembly.mesh(folder)}
    if op == "assembly-validate":
        return mesh_assembly.validate(folder)
    require(
        op == "assembly-file" and request["file"] in info["files"],
        "Select a listed assembly export.",
    )
    if design.profile and request["file"] == design.profile["master"]:
        mesh_assembly.validate(folder)
        return design.source
    return mesh_assembly.export(folder, request["file"])


def guard(folder, request):
    require(
        request.get("intent_sha") == intent.digest(intent.current(folder)),
        "Requirements changed. Refresh the project.",
    )
    versions = history(folder)
    raw = records.regular(folder / "design.toml").read_bytes()
    require(
        request.get("sha") == records.sha(raw)
        and request.get("revision") == (versions[-1] if versions else ""),
        "Project changed since it was opened. Refresh and review the latest version.",
    )
    if request.get("digest"):
        require(
            records.read(folder).digest == request["digest"],
            "Revision changed. Refresh first.",
        )
    return raw


def _build_checked(folder, config, before=None):
    kind = records.kind_of(folder)
    opts = []
    if kind == "part":
        opts = [before.report["profile"] if before else config["printer"]]
    elif before and kind in ("plan", "building", "architecture"):
        data = core.read_toml(folder / "design.toml")
        opts = [
            before.report.get(k) if before.data.get(k) == data.get(k) else None
            for k in ("paper", "scale")
        ]
    return core.workflow(kind).build(folder, *opts)


def build(folder, config, before=None):
    return _build_checked(folder, config, before)[0]


def _safe_cache_dir(folder):
    if folder.parent.name != "projects":
        return None
    home = folder.parent.parent
    try:
        records.regular(home, True)
        records.regular(folder.parent, True)
        cad_dir = home / ".cad"
        if cad_dir.exists() or cad_dir.is_symlink() or cad_dir.is_junction():
            records.regular(cad_dir, True)
        cache_dir = cad_dir / "cache"
        if cache_dir.exists() or cache_dir.is_symlink() or cache_dir.is_junction():
            records.regular(cache_dir, True)
        return cache_dir
    except (ValueError, OSError):
        return None


def _apply_changes(original, before, request):
    changes = request.get("changes")
    require(
        isinstance(changes, dict) and 1 <= len(changes) <= 64,
        "Choose dimensions to change.",
    )
    raw = original
    fields = dimensions.editable(original, before.data)
    if before.kind == "wood":
        fields.update(dimensions.stock_values(original, before.data))
    for key, value in changes.items():
        require(
            key in fields and isinstance(value, str),
            "Unknown dimension or invalid value.",
        )
        raw = dimensions.change(raw, key, value)
    require(raw != original, "The design is unchanged.")
    return raw


def mesh(rec, framing=False):
    if rec.kind == "plan":
        return []
    cached = cache.get_revision_mesh(rec.digest, framing)
    if cached is not None:
        return cart_comparison.attach(rec, cached)
    bodies, _ = model.bodies(rec, framing=framing)
    if rec.kind == "wood":
        from ..wood import parse as wood_parse
        from ..wood import solids as wood_solids

        meshes = wood_solids.viewer_meshes(
            wood_parse(rec.data), [item.body for item in bodies], rec.report["size_mm"]
        )
    else:
        meshes = [model.mesh(item) for item in bodies]
    cache.put_revision_mesh(rec.digest, framing, meshes)
    return cart_comparison.attach(rec, meshes)


@contextmanager
def candidate(folder, request, config):
    """Isolate edits and regenerate actual CAD exports in a same-volume scratch directory."""
    original = guard(folder, request)
    before = records.read(folder)
    require(request.get("digest") == before.digest, "Open a checked revision first.")
    if request["op"] == "restore":
        before = records.read(folder, request["base"])
        require(
            before.digest == request.get("baseline"),
            "Compare this revision again before restoring.",
        )
        raw = before.files["design.toml"]
    else:
        raw = _apply_changes(original, before, request)
    with TemporaryDirectory(dir=folder / "out") as tmp:
        stage = Path(tmp) / folder.name
        stage.mkdir()
        (stage / "design.toml").write_bytes(raw)
        dest, built = _build_checked(stage, config, before)
        rec = records.read(stage)
        require(
            dest == rec.directory and built == rec.report,
            "Build changed during validation.",
        )
        guard(folder, request)
        yield rec


def edit(folder, request, config):
    if request["op"] == "preview":
        original = guard(folder, request)
        before = records.read(folder)
        require(
            request.get("digest") == before.digest,
            "Open a checked revision first.",
        )
        raw = _apply_changes(original, before, request)
        if intent.current(folder) is None:
            fast = preview.fast_preview(
                folder,
                request,
                config,
                before,
                raw,
                cache_dir=_safe_cache_dir(folder),
            )
            if fast is not None:
                guard(folder, request)
                return fast
    with candidate(folder, request, config) as rec:
        spec = intent.current(folder)
        assessment = intent.evaluate(rec, spec) if spec is not None else None
        if request["op"] == "preview":
            info = records.describe(rec)
            return {
                "intent": assessment,
                "metrics": info["metrics"],
                "findings": info["findings"],
                "mesh": mesh(rec),
                "drawing": rec.files["review.svg"].decode("utf-8-sig"),
                "preview": info["source_sha256"],
            }
        if request["op"] == "save":
            require(
                request.get("preview") == rec.identity()["source_sha256"],
                "Preview these exact changes before saving.",
            )
        if assessment is not None:
            require(
                assessment["ok"],
                "Correction required. " + " ".join(assessment["corrections"][:4]),
            )
        dest = folder / "out" / rec.directory.name
        source = folder / "design.toml"
        shutil.copymode(source, rec.folder / "design.toml")
        # Coordinate saves across separate app processes on this computer.
        lock = folder / "out" / ".workshop-save"
        try:
            lock.mkdir()
        except FileExistsError as exc:
            raise ValueError(
                "Another save is in progress. Refresh before retrying."
            ) from exc
        try:
            guard(folder, request)
            require(
                not dest.exists() and rec.directory.name > request["revision"],
                "Revision clock conflict. Check the system clock.",
            )
            rec.directory.rename(dest)
            try:
                os.replace(rec.folder / "design.toml", source)
            except OSError:
                dest.rename(rec.directory)
                raise
        finally:
            lock.rmdir()
    return describe(folder)


def compare(folder, request):
    guard(folder, request)
    base = records.read(folder, request["base"])
    current = records.read(folder)
    diff = delta.compare(base, current)
    return {
        "diff": diff,
        "before": base.files["review.svg"].decode("utf-8-sig"),
        "after": current.files["review.svg"].decode("utf-8-sig"),
    }


def export(folder, request):
    guard(folder, request)
    rec = records.read(folder)
    name = request["file"]
    if name == "mfg-drawing/drawing.pdf":
        pdf_path = _current_mfg_drawing(folder, rec)
        require(pdf_path is not None, "Engineering drawing PDF is missing or outdated.")
        checks = json.loads(records.regular(pdf_path.parent / "checks.json").read_bytes())
        blob = records.regular(pdf_path).read_bytes()
        expected_sha = (
            checks.get("sha256", {}).get("drawing.pdf")
            if isinstance(checks, dict) and isinstance(checks.get("sha256"), dict)
            else None
        )
        require(
            isinstance(expected_sha, str) and records.sha(blob) == expected_sha,
            "Export changed.",
        )
        return blob
    require(name in rec.report["sha256"], "Choose a checked export.")
    blob = records.regular(rec.directory / name).read_bytes()
    require(records.sha(blob) == rec.report["sha256"][name], "Export changed.")
    return blob


_SOURCE_LIMIT = 256 * 1024
_COPY_FILES = ("brief.md", "intent.json")
_COPY_DIRS = ("src", "references", "notes")
_TOP_NAME_RE = re.compile(
    r"""^([ \t]*(?:name|"name"|'name')[ \t]*=[ \t]*)("(?:[^"\\]|\\.)*"|'[^']*')([ \t]*(?:#.*)?)$"""
)


def _rewrite_top_level_name(raw: bytes, new_name: str) -> bytes:
    """Rewrite top-level name = "..." before the first [section], keeping formatting."""
    core.valid_name(new_name)
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    body = raw[len(bom) :].decode("utf-8")
    lines = body.splitlines(keepends=True)
    replaced = False
    for idx, line in enumerate(lines):
        if line.endswith("\r\n"):
            content, ending = line[:-2], "\r\n"
        elif line.endswith("\n"):
            content, ending = line[:-1], "\n"
        else:
            content, ending = line, ""
        stripped = content.lstrip()
        if stripped.startswith("["):
            break
        if not stripped or stripped.startswith("#"):
            continue
        match = _TOP_NAME_RE.match(content)
        if match:
            lines[idx] = f'{match.group(1)}"{new_name}"{match.group(3)}{ending}'
            replaced = True
            break
    require(replaced, "Project design.toml is missing a top-level name.")
    updated = bom + "".join(lines).encode("utf-8")
    try:
        parsed = tomllib.loads(updated.decode("utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Invalid design.toml after updating name: {exc}") from exc
    require(
        parsed.get("name") == new_name,
        "Could not update top-level name in design.toml.",
    )
    return updated


def _copy_tree_regular(src: Path, dst: Path) -> None:
    records.regular(src, True)
    dst.mkdir()
    for entry in src.iterdir():
        require(not core.is_linked(entry), "Linked paths are not supported")
        target = dst / entry.name
        if entry.is_dir():
            _copy_tree_regular(entry, target)
        elif entry.is_file():
            shutil.copy2(entry, target)


def _write_atomic(path: Path, data: bytes, *, template: Path | None = None) -> None:
    with TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        staged.write_bytes(data)
        if template is not None:
            shutil.copymode(template, staged)
        os.replace(staged, path)


def _ensure_archive_root(workspace_root: Path) -> Path:
    records.regular(workspace_root, True)
    cad_dir = workspace_root / ".cad"
    if cad_dir.exists() or cad_dir.is_symlink() or cad_dir.is_junction():
        records.regular(cad_dir, True)
    else:
        cad_dir.mkdir(mode=0o700)
    archive_root = cad_dir / "archive"
    if archive_root.exists() or archive_root.is_symlink() or archive_root.is_junction():
        records.regular(archive_root, True)
    else:
        archive_root.mkdir(mode=0o700)
    return archive_root


def _unique_archive_dir(workspace_root: Path, base_name: str) -> Path:
    archive_root = _ensure_archive_root(workspace_root)
    candidate_dir = archive_root / base_name
    counter = 1
    while (
        candidate_dir.exists()
        or candidate_dir.is_symlink()
        or candidate_dir.is_junction()
    ):
        candidate_dir = archive_root / f"{base_name}-{counter}"
        counter += 1
    return candidate_dir


def _move_dir(src: Path, dst: Path) -> None:
    try:
        src.rename(dst)
    except OSError:
        shutil.move(str(src), str(dst))


def _ensure_out_dir(folder: Path) -> Path:
    out_dir = folder / "out"
    if out_dir.exists() or out_dir.is_symlink() or out_dir.is_junction():
        return records.regular(out_dir, True)
    out_dir.mkdir()
    return out_dir


def _read_optional_before(folder: Path):
    if not history(folder):
        return None
    try:
        return records.read(folder)
    except (ValueError, KeyError, OSError, TypeError):
        return None


def duplicate(root: Path, name: str, new_name: str, config) -> dict:
    """Duplicate a regular project (excluding out/ and concept/) under a new name."""
    require(isinstance(name, str) and isinstance(new_name, str), "Choose valid project names.")
    core.valid_name(name)
    core.valid_name(new_name)
    root = records.regular(root, True)
    src = root / name
    require(
        src.exists() or src.is_symlink() or src.is_junction(),
        f"Project {name} not found.",
    )
    records.regular(src, True)
    require(not is_assembly(src), "Assembly projects cannot be duplicated.")
    src = folder_at(root, name)
    dest = root / new_name
    require(
        not (dest.exists() or dest.is_symlink() or dest.is_junction()),
        f"Project {new_name} already exists.",
    )
    raw = records.regular(src / "design.toml").read_bytes()
    updated_raw = _rewrite_top_level_name(raw, new_name)
    was_built = bool(history(src))
    before = _read_optional_before(src) if was_built else None

    try:
        dest.mkdir()
    except FileExistsError as exc:
        raise ValueError(f"Project {new_name} already exists.") from exc
    try:
        source_out = dest / "design.toml"
        source_out.write_bytes(updated_raw)
        shutil.copymode(src / "design.toml", source_out)
        for filename in _COPY_FILES:
            entry = src / filename
            if entry.exists() or entry.is_symlink() or entry.is_junction():
                records.regular(entry)
                shutil.copy2(entry, dest / filename)
        for dirname in _COPY_DIRS:
            entry = src / dirname
            if entry.exists() or entry.is_symlink() or entry.is_junction():
                _copy_tree_regular(entry, dest / dirname)
        if was_built:
            _build_checked(dest, config, before)
        return {"project": describe(dest)}
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def rename(root: Path, name: str, new_name: str, config) -> dict:
    """Rename a regular project, archiving prior out/ to avoid stale project metadata."""
    require(isinstance(name, str) and isinstance(new_name, str), "Choose valid project names.")
    core.valid_name(name)
    core.valid_name(new_name)
    root = records.regular(root, True)
    src = root / name
    require(
        src.exists() or src.is_symlink() or src.is_junction(),
        f"Project {name} not found.",
    )
    records.regular(src, True)
    require(not is_assembly(src), "Assembly projects cannot be renamed.")
    src = folder_at(root, name)
    dest = root / new_name
    require(
        not (dest.exists() or dest.is_symlink() or dest.is_junction()),
        f"Project {new_name} already exists.",
    )
    raw = records.regular(src / "design.toml").read_bytes()
    updated_raw = _rewrite_top_level_name(raw, new_name)
    was_built = bool(history(src))
    before = _read_optional_before(src) if was_built else None

    src_out = src / "out"
    has_out = src_out.exists() or src_out.is_symlink() or src_out.is_junction()
    archived_out_dir = None
    archived_out_target = None
    if has_out:
        records.regular(src_out, True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
        archived_out_dir = _unique_archive_dir(root.parent, f"{name}-renamed-{ts}")
        archived_out_dir.mkdir(mode=0o700)
        archived_out_target = archived_out_dir / "out"
        _move_dir(src_out, archived_out_target)

    renamed = False
    try:
        src.rename(dest)
        renamed = True
        _write_atomic(dest / "design.toml", updated_raw, template=dest / "design.toml")
    except Exception:
        if renamed and dest.exists() and not src.exists():
            try:
                dest.rename(src)
            except OSError:
                pass
        if archived_out_target is not None and archived_out_target.exists() and not src_out.exists():
            try:
                _move_dir(archived_out_target, src_out)
                if archived_out_dir is not None:
                    archived_out_dir.rmdir()
            except OSError:
                pass
        raise

    if was_built:
        _build_checked(dest, config, before)
    return {"project": describe(dest), "old_name": name}


def archive(root: Path, name: str) -> dict:
    """Non-destructively move a project or assembly into <workspace>/.cad/archive/."""
    require(isinstance(name, str), "Choose a valid project name.")
    core.valid_name(name)
    root = records.regular(root, True)
    folder = root / name
    require(
        folder.exists() or folder.is_symlink() or folder.is_junction(),
        f"Project {name} not found.",
    )
    records.regular(folder, True)
    require(
        (folder / "design.toml").is_file() or is_assembly(folder),
        f"Project {name} not found.",
    )
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    archive_dir = _unique_archive_dir(root.parent, f"{name}-{ts}")
    _move_dir(folder, archive_dir)
    return {"archived": name, "archive_name": archive_dir.name}


def read_source(folder: Path, request: dict) -> dict:
    raw = guard(folder, request)
    return {
        "text": raw.decode("utf-8-sig"),
        "sha": records.sha(raw),
        "editable": True,
    }


def _validate_source_text(folder: Path, request: dict) -> tuple[bytes, str]:
    text = request.get("text")
    require(isinstance(text, str), "Supply design.toml source text.")
    raw = text.encode("utf-8")
    require(len(raw) <= _SOURCE_LIMIT, "design.toml exceeds the 256 KiB limit.")
    expected_kind = records.kind_of(folder)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Invalid TOML: {exc}") from exc
    require(isinstance(data, dict), "Expected a TOML table.")
    require(
        data.get("name") == folder.name,
        "Keep project name unchanged in design.toml.",
    )
    require(
        data.get("kind") == expected_kind,
        "Keep project kind unchanged in design.toml.",
    )
    return raw, expected_kind


@contextmanager
def candidate_source(folder: Path, request: dict, config):
    guard(folder, request)
    raw, _expected_kind = _validate_source_text(folder, request)
    before = _read_optional_before(folder)
    out_dir = _ensure_out_dir(folder)
    with TemporaryDirectory(dir=out_dir) as tmp:
        stage = Path(tmp) / folder.name
        stage.mkdir()
        (stage / "design.toml").write_bytes(raw)
        dest, built = _build_checked(stage, config, before)
        rec = records.read(stage)
        require(
            dest == rec.directory and built == rec.report,
            "Build changed during validation.",
        )
        guard(folder, request)
        yield rec


def preview_source(folder: Path, request: dict, config) -> dict:
    with candidate_source(folder, request, config) as rec:
        spec = intent.current(folder)
        assessment = intent.evaluate(rec, spec) if spec is not None else None
        info = records.describe(rec)
        drawing = (
            rec.files["review.svg"].decode("utf-8-sig")
            if "review.svg" in rec.files
            else ""
        )
        return {
            "preview": info["source_sha256"],
            "metrics": info["metrics"],
            "findings": info["findings"],
            "intent": assessment,
            "mesh": mesh(rec),
            "drawing": drawing,
        }


def save_source(folder: Path, request: dict, config) -> dict:
    preview_id = request.get("preview")
    require(
        isinstance(preview_id, str) and bool(preview_id),
        "Preview these exact changes before saving.",
    )
    with candidate_source(folder, request, config) as rec:
        require(
            preview_id == rec.identity()["source_sha256"],
            "Preview these exact changes before saving.",
        )
        spec = intent.current(folder)
        assessment = intent.evaluate(rec, spec) if spec is not None else None
        if assessment is not None:
            require(
                assessment["ok"],
                "Correction required. " + " ".join(assessment["corrections"][:4]),
            )
        dest = folder / "out" / rec.directory.name
        source = folder / "design.toml"
        shutil.copymode(source, rec.folder / "design.toml")
        lock = folder / "out" / ".workshop-save"
        try:
            lock.mkdir()
        except FileExistsError as exc:
            raise ValueError(
                "Another save is in progress. Refresh before retrying."
            ) from exc
        try:
            guard(folder, request)
            require(
                not dest.exists() and rec.directory.name > request.get("revision", ""),
                "Revision clock conflict. Check the system clock.",
            )
            rec.directory.rename(dest)
            try:
                os.replace(rec.folder / "design.toml", source)
            except OSError:
                dest.rename(rec.directory)
                raise
        finally:
            lock.rmdir()
    return describe(folder)


def page(blob, index):
    import cv2
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(blob) as doc:
        require(type(index) is int and 0 <= index < len(doc), "Invalid sheet number.")
        sheet = doc[index]
        bitmap = sheet.render(
            scale=min(3, 2700 / max(sheet.get_size())), rev_byteorder=False
        )
        ok, png = cv2.imencode(".png", bitmap.to_numpy())
        require(ok, "Could not render this sheet.")
        return png.tobytes(), len(doc)
