"""Work with native Workshop projects. Only explicit saves change the master."""

import os
import re
import shutil
import tomllib
from contextlib import contextmanager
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


def describe(folder):
    versions = history(folder)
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
                if review["findings"] or (assessment and not assessment["ok"])
                else "Current",
                files=list(rec.report["sha256"]),
                metrics=review["metrics"],
                findings=review["findings"],
                assumptions=review["assumptions"],
                digest=rec.digest,
            )
        except (ValueError, KeyError, OSError, TypeError) as exc:
            info.update(status="Rebuild", error=str(exc))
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
        except (ValueError, KeyError, OSError, TypeError, IndexError):
            result.append(
                {
                    "name": entry.name,
                    "kind": "unknown",
                    "status": "Check files",
                    "updated": 0,
                    "files": [],
                    "revisions": [],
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
    require(name in rec.report["sha256"], "Choose a checked export.")
    blob = records.regular(rec.directory / name).read_bytes()
    require(records.sha(blob) == rec.report["sha256"][name], "Export changed.")
    return blob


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
