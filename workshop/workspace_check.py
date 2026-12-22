"""Read-only workspace and project scanner with opt-in safe repairs and Git-sync setup."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import core, workspace

DEFAULT_INIT_GITIGNORE = "/.cad/\n/out/\n/profiles/local/\n/projects/\n"

GIT_SYNC_IGNORE = """\
# CAD Workshop private workspace sync ignore rules
/.cad/server.json
/.cad/server.json.lock
/.cad/auth/
/.cad/cache/
/.cad/backups/
/.cad/archive/
/.cad/cloud_sync*
/.cad/cloud_failed/
/.cad/arsenal.sqlite3*
/.cad/catalog.sqlite3-wal
/.cad/catalog.sqlite3-shm
/.cad/catalog.sqlite3-journal
/out/
/projects/*/out/
"""

GIT_SYNC_ATTRIBUTES = """\
*.toml text eol=lf
*.json text eol=lf
*.md text eol=lf
*.csv text eol=lf
*.svg text eol=lf
*.py text eol=lf
*.sc text eol=lf
*.sqlite3 binary
"""

_EMPTY_KEEP_DIRS = ("projects", "profiles/local", "out")
_CRITICAL_CHILDREN = ("design.toml", "brief.md", "intent.json", "out", "src")
_SQLITE_SIDECARS = (
    "catalog.sqlite3-wal",
    "catalog.sqlite3-shm",
    "catalog.sqlite3-journal",
)
_MACHINE_TRACKED_RE = re.compile(
    r"^(?:"
    r"\.cad/(?:server\.json(?:\.lock)?|auth/|cache/|cloud_sync|cloud_failed/)"
    r"|.*\.sqlite3-(?:wal|shm|journal)$"
    r"|out/"
    r"|projects/[^/]+/out/"
    r")"
)


def _sanitize_error(exc: Exception, root: Path) -> str:
    text = str(exc) or type(exc).__name__
    for variant in {str(root), str(root.resolve())}:
        if variant:
            text = text.replace(variant, "<workspace>")
    return text


def _is_link(path: Path) -> bool:
    try:
        entry = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    import stat

    return stat.S_ISLNK(entry.st_mode) or path.is_junction()


def _write_text_atomic(path: Path, text: str) -> None:
    with NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf-8", newline="\n", delete=False
    ) as stream:
        tmp_name = stream.name
        stream.write(text)
    try:
        os.replace(tmp_name, path)
    except OSError:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _check_nonlinked_dir(root: Path, candidate: Path) -> Path:
    dest = workspace._target(workspace._checked_path(Path.cwd(), root), candidate)
    workspace._directory(dest, required=True)
    return dest


def resolve_target(root: Path, path: Path | None) -> tuple[str, Path]:
    """Locate the target workspace, tolerating missing inner directories for repair."""
    root = Path(root).absolute()
    if path is not None:
        return "explicit", _check_nonlinked_dir(root, path)
    try:
        return workspace._selection(root)
    except ValueError:
        selector = root / workspace.SELECTOR
        if workspace._file(selector):
            selected = Path(workspace._read(selector, "path"))
            if selected.is_absolute() and ".." not in selected.parts:
                try:
                    return "selected", _check_nonlinked_dir(root, selected)
                except ValueError:
                    pass
        sibling = root.parent / workspace.SIBLING
        if (
            sibling != root
            and sibling.is_dir()
            and not workspace._private(root)
            and not _is_link(sibling)
        ):
            try:
                return "sibling", _check_nonlinked_dir(root, sibling)
            except ValueError:
                pass
        raise


def _check_git_sync(dest: Path, *, fix: bool, git_sync: bool, add_issue, add_fixed) -> None:
    has_git = (dest / ".git").exists()
    active = git_sync or has_git
    if not active:
        return

    gitignore = dest / ".gitignore"
    if _is_link(gitignore):
        add_issue(
            "workspace",
            ".gitignore",
            "error",
            "linked_path",
            "Linked .gitignore is not supported.",
            False,
            "Replace .gitignore with a regular file.",
        )
    else:
        raw_ignore = (
            gitignore.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            if gitignore.is_file()
            else None
        )
        if raw_ignore is None or raw_ignore == DEFAULT_INIT_GITIGNORE:
            if git_sync and fix:
                _write_text_atomic(gitignore, GIT_SYNC_IGNORE)
                add_fixed(
                    "workspace",
                    ".gitignore",
                    "git_sync_gitignore",
                    "Wrote private-repo Git-sync .gitignore rules.",
                )
            else:
                add_issue(
                    "workspace",
                    ".gitignore",
                    "warning",
                    "git_ignore_blocks_sync",
                    "Default .gitignore blocks projects/, profiles/local/, and .cad/ from Git sync."
                    if raw_ignore is not None
                    else "Missing .gitignore for private-repo workspace sync.",
                    True,
                    "Run cad workspace check --fix --git-sync to write private-repo ignore rules.",
                )
        elif git_sync:
            lines = {line.strip() for line in raw_ignore.splitlines()}
            if "/projects/" in lines or "projects/" in lines:
                add_issue(
                    "workspace",
                    ".gitignore",
                    "warning",
                    "git_ignore_blocks_sync",
                    "Custom .gitignore ignores projects/. Left unchanged.",
                    False,
                    "Update .gitignore manually if you want to sync projects/.",
                )

    gitattributes = dest / ".gitattributes"
    if _is_link(gitattributes):
        add_issue(
            "workspace",
            ".gitattributes",
            "error",
            "linked_path",
            "Linked .gitattributes is not supported.",
            False,
            "Replace .gitattributes with a regular file.",
        )
    elif not gitattributes.is_file():
        if git_sync and fix:
            _write_text_atomic(gitattributes, GIT_SYNC_ATTRIBUTES)
            add_fixed(
                "workspace",
                ".gitattributes",
                "git_sync_gitattributes",
                "Wrote .gitattributes to preserve LF line endings across OSes.",
            )
        else:
            add_issue(
                "workspace",
                ".gitattributes",
                "warning",
                "missing_gitattributes",
                "Missing .gitattributes; cross-OS CRLF/LF conversion can break revision hashes.",
                True,
                "Add .gitattributes to prevent CRLF/LF hash drift across OSes (cad workspace check --fix --git-sync).",
            )

    if git_sync:
        for rel in _EMPTY_KEEP_DIRS:
            d = dest / rel
            if d.is_dir() and not _is_link(d) and not any(d.iterdir()):
                keep = d / ".gitkeep"
                if fix:
                    keep.touch(exist_ok=True)
                    add_fixed(
                        "workspace",
                        f"{rel}/.gitkeep",
                        "git_sync_gitkeep",
                        f"Added .gitkeep so Git preserves empty {rel}/ directory.",
                    )
                else:
                    add_issue(
                        "workspace",
                        rel,
                        "warning",
                        "empty_required_dir",
                        f"Required directory {rel}/ is empty and would be dropped by Git.",
                        True,
                        "Git does not track empty directories; run cad workspace check --fix --git-sync to add .gitkeep.",
                    )

    if has_git:
        try:
            out = subprocess.check_output(
                ["git", "-C", str(dest), "ls-files"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return
        for tracked in out.splitlines():
            norm = tracked.replace("\\", "/")
            if _MACHINE_TRACKED_RE.match(norm):
                add_issue(
                    "workspace",
                    norm,
                    "warning",
                    "tracked_machine_file",
                    f"Machine-local or generated file is tracked in Git: {norm}",
                    False,
                    "Untrack with git rm --cached and update .gitignore.",
                )


def _check_server_state(dest: Path, *, fix: bool, add_issue, add_fixed) -> bool:
    from .app import lifecycle

    server_file = lifecycle.state_path(dest)
    if _is_link(server_file):
        add_issue(
            "workspace",
            ".cad/server.json",
            "error",
            "linked_path",
            "Linked .cad/server.json is not supported.",
            False,
            "Remove the link manually.",
        )
        return False
    if not server_file.exists():
        return False
    try:
        rec = json.loads(server_file.read_text(encoding="utf-8"))
        if not isinstance(rec, dict):
            rec = None
    except (OSError, UnicodeDecodeError, ValueError):
        rec = None
    if lifecycle.is_running(rec):
        return True
    if fix:
        lifecycle.read_state(dest)
        add_fixed(
            "workspace",
            ".cad/server.json",
            "stale_server_state",
            "Removed stale .cad/server.json from an exited Studio process.",
        )
    else:
        add_issue(
            "workspace",
            ".cad/server.json",
            "warning",
            "stale_server_state",
            "Found stale .cad/server.json from a Studio process that is no longer running.",
            True,
            "Run cad workspace check --fix to remove stale server state.",
        )
    return False


def _scan_project(
    entry: Path,
    dest: Path,
    *,
    fix: bool,
    rebuild: bool,
    server_running: bool,
    machine_cfg: dict | None,
    add_issue,
    add_fixed,
) -> dict:
    from .app import projects as app_projects

    name = entry.name

    def fail(code: str, message: str, hint: str = "", *, fixable: bool = False) -> dict:
        add_issue("project", name, "error", code, message, fixable, hint)
        return {
            "name": name,
            "kind": "unknown",
            "status": "Check files",
            "ok": False,
            "revisions": 0,
            "error": message,
        }

    if _is_link(entry):
        return fail(
            "linked_path",
            "Project directory is a symlink or junction.",
            "Replace with a regular directory.",
        )

    try:
        core.valid_name(name)
    except ValueError as exc:
        return fail(
            "invalid_project_name",
            _sanitize_error(exc, dest),
            "Rename folder to lowercase a-z0-9_- (1-63 chars) and match name in design.toml.",
        )

    try:
        is_asm = app_projects.is_assembly(entry)
    except (ValueError, OSError) as exc:
        return fail(
            "linked_path" if "link" in str(exc).lower() else "invalid_project",
            _sanitize_error(exc, dest),
        )

    if is_asm:
        from .app import assembly_edits

        try:
            info = assembly_edits.open_design(entry).info
            return {
                "name": name,
                "kind": info.get("kind", "assembly"),
                "status": info.get("status", "Unbuilt"),
                "ok": info.get("status") in ("Current", "Review", "Unbuilt"),
                "revisions": len(info.get("revisions", [])),
            }
        except (ValueError, KeyError, OSError, TypeError, IndexError) as exc:
            return fail("invalid_assembly", _sanitize_error(exc, dest))

    for child_name in _CRITICAL_CHILDREN:
        child = entry / child_name
        if core.is_linked(child):
            return fail(
                "linked_path",
                f"Linked path is not supported: {child_name}",
                "Replace the linked file or directory with a regular copy.",
            )

    design_path = entry / "design.toml"
    if not design_path.is_file():
        return fail(
            "missing_design_toml",
            "Missing design.toml.",
            "Restore design.toml or remove this folder if it is not a project.",
        )

    try:
        data = core.read_toml(design_path)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as exc:
        return fail(
            "invalid_toml",
            f"Invalid design.toml: {_sanitize_error(exc, dest)}",
            "Fix the TOML syntax error in design.toml.",
        )

    kind = data.get("kind")
    if not isinstance(kind, str) or kind not in core.TEMPLATES:
        return fail(
            "unknown_kind",
            f"Unknown project kind {kind!r} in design.toml.",
            f"Expected one of: {', '.join(core.TEMPLATES)}.",
        )

    if data.get("name") != name:
        return fail(
            "name_mismatch",
            f"Folder '{name}' does not match design.toml name '{data.get('name')}'.",
            "Rename the folder or update name in design.toml so they match.",
        )

    lock = entry / "out" / ".workshop-save"
    if lock.exists() and not _is_link(lock) and lock.is_dir() and not server_running:
        if not any(lock.iterdir()):
            if fix:
                lock.rmdir()
                add_fixed(
                    "project",
                    name,
                    "stale_save_lock",
                    f"Removed stale save lock out/.workshop-save for {name}.",
                )
            else:
                add_issue(
                    "project",
                    name,
                    "warning",
                    "stale_save_lock",
                    "Found stale out/.workshop-save lock directory.",
                    True,
                    "Run cad workspace check --fix to remove the stale lock.",
                )

    try:
        info = app_projects.describe(entry)
    except (ValueError, KeyError, OSError, TypeError, IndexError) as exc:
        return fail("describe_failed", _sanitize_error(exc, dest))

    if info["status"] in ("Rebuild", "Unbuilt") and rebuild:
        try:
            app_projects.build(entry, machine_cfg)
            info = app_projects.describe(entry)
            add_fixed(
                "project",
                name,
                "rebuilt_project",
                f"Rebuilt {name} ({info['status']}).",
            )
        except Exception as exc:
            msg = _sanitize_error(exc, dest)
            add_issue(
                "project",
                name,
                "error",
                "rebuild_failed",
                f"Rebuild failed: {msg}",
                False,
                "Inspect design.toml and run cad build manually.",
            )
            return {
                "name": name,
                "kind": info["kind"],
                "status": info["status"],
                "ok": False,
                "revisions": len(info.get("revisions", [])),
                "error": msg,
            }

    if info["status"] == "Rebuild":
        msg = info.get("error") or "Latest revision is out of date."
        add_issue(
            "project",
            name,
            "warning",
            "stale_revision",
            msg,
            True,
            "Run cad workspace check --rebuild or click Build design in Studio.",
        )

    row = {
        "name": name,
        "kind": info["kind"],
        "status": info["status"],
        "ok": info["status"] in ("Current", "Review", "Unbuilt"),
        "revisions": len(info.get("revisions", [])),
    }
    if info.get("error"):
        row["error"] = info["error"]
    return row


def check(
    root: Path,
    path: Path | None = None,
    *,
    fix: bool = False,
    rebuild: bool = False,
    git_sync: bool = False,
) -> dict:
    """Scan a workspace and its projects. Strictly read-only unless fix or rebuild is True."""
    mode, dest = resolve_target(root, path)
    app_root = Path(root).resolve()
    is_personal = dest.resolve() != app_root

    issues: list[dict] = []
    fixed: list[dict] = []

    def add_issue(
        scope: str,
        target: str,
        severity: str,
        code: str,
        message: str,
        fixable: bool = False,
        hint: str = "",
    ) -> None:
        issues.append(
            {
                "scope": scope,
                "target": target,
                "severity": severity,
                "code": code,
                "message": message,
                "fixable": fixable,
                "hint": hint,
            }
        )

    def add_fixed(scope: str, target: str, code: str, message: str) -> None:
        fixed.append({"scope": scope, "target": target, "code": code, "message": message})

    # 1. Required workspace directories.
    for rel in workspace.DIRECTORIES:
        d = dest / rel
        if _is_link(d):
            add_issue(
                "workspace",
                rel,
                "error",
                "invalid_directory",
                f"Required directory {rel}/ is a symlink or junction.",
                False,
                "Replace with a regular directory.",
            )
        elif d.exists() and not d.is_dir():
            add_issue(
                "workspace",
                rel,
                "error",
                "invalid_directory",
                f"Required directory {rel}/ is not a directory.",
                False,
                "Move or rename the conflicting file.",
            )
        elif not d.exists():
            if fix:
                d.mkdir(mode=0o700, parents=True)
                add_fixed(
                    "workspace",
                    rel,
                    "missing_directory",
                    f"Created missing required directory {rel}/.",
                )
            else:
                add_issue(
                    "workspace",
                    rel,
                    "error",
                    "missing_directory",
                    f"Missing required directory {rel}/.",
                    True,
                    "Run cad workspace check --fix",
                )

    # 2. Personal workspace marker.
    if is_personal:
        marker = dest / workspace.MARKER
        if _is_link(marker):
            add_issue(
                "workspace",
                workspace.MARKER.as_posix(),
                "error",
                "invalid_marker",
                "Personal workspace marker is a link.",
                False,
                "Replace .cad/personal.json with a regular file.",
            )
        elif not marker.exists():
            if fix and (dest / ".cad").is_dir() and not _is_link(dest / ".cad"):
                _write_text_atomic(
                    marker,
                    json.dumps({"schema": 1, "kind": workspace.SIBLING}) + "\n",
                )
                add_fixed(
                    "workspace",
                    workspace.MARKER.as_posix(),
                    "missing_marker",
                    "Created missing .cad/personal.json marker.",
                )
            else:
                add_issue(
                    "workspace",
                    workspace.MARKER.as_posix(),
                    "error",
                    "missing_marker",
                    "Missing personal workspace marker .cad/personal.json.",
                    True,
                    "Run cad workspace check --fix",
                )
        else:
            try:
                kind = workspace._read(marker, "kind")
                if kind != workspace.SIBLING:
                    add_issue(
                        "workspace",
                        workspace.MARKER.as_posix(),
                        "error",
                        "invalid_marker",
                        f"Unknown personal workspace marker kind {kind!r}.",
                        False,
                        f"Expected {workspace.SIBLING!r} in .cad/personal.json.",
                    )
            except ValueError as exc:
                add_issue(
                    "workspace",
                    workspace.MARKER.as_posix(),
                    "error",
                    "invalid_marker",
                    _sanitize_error(exc, dest),
                    False,
                    "Repair .cad/personal.json.",
                )

    # 3. Runtime server state.
    server_running = _check_server_state(
        dest, fix=fix, add_issue=add_issue, add_fixed=add_fixed
    )

    # 4. SQLite sidecars.
    for sidecar_name in _SQLITE_SIDECARS:
        sidecar = dest / ".cad" / sidecar_name
        if sidecar.exists() or _is_link(sidecar):
            add_issue(
                "workspace",
                f".cad/{sidecar_name}",
                "warning",
                "sqlite_sidecar",
                f"SQLite sidecar present: .cad/{sidecar_name}.",
                False,
                "Close Studio and CLI tools so SQLite checkpoints cleanly before committing or syncing.",
            )

    # 5. Catalog ledger validation (read-only).
    catalog_db = dest / ".cad" / "catalog.sqlite3"
    if _is_link(catalog_db):
        add_issue(
            "workspace",
            ".cad/catalog.sqlite3",
            "error",
            "linked_path",
            "Linked .cad/catalog.sqlite3 is not supported.",
            False,
            "Replace with a regular file.",
        )
    elif catalog_db.is_file():
        from .catalog import ledger, records as catalog_records

        try:
            ledger.load(catalog_db, catalog_records.builtin())
        except ValueError as exc:
            add_issue(
                "workspace",
                ".cad/catalog.sqlite3",
                "error",
                "catalog_error",
                _sanitize_error(exc, dest),
                False,
                "Ensure this computer runs the same CAD Workshop version, or restore from cad catalog backup.",
            )

    # 6. Workspace settings and referenced printer profile.
    settings_path = dest / ".cad" / "settings.json"
    if settings_path.exists() or _is_link(settings_path):
        from . import settings

        try:
            cfg = settings.load(dest)
            printer = cfg.get("printing.default_printer")
            if isinstance(printer, str) and printer and printer != "generic-pla":
                local_profile = dest / "profiles" / "local" / f"{printer}.toml"
                shared_profile = app_root / "profiles" / "print" / f"{printer}.toml"
                if not local_profile.is_file() and not shared_profile.is_file():
                    add_issue(
                        "workspace",
                        ".cad/settings.json",
                        "warning",
                        "missing_printer_profile",
                        f"Configured default printer profile '{printer}' was not found locally.",
                        False,
                        "Copy the profile into profiles/local/ or select another printer in Settings.",
                    )
        except ValueError as exc:
            add_issue(
                "workspace",
                ".cad/settings.json",
                "error",
                "invalid_settings",
                _sanitize_error(exc, dest),
                False,
                "Fix or reset .cad/settings.json.",
            )

    # 7. Arsenal TOML validation and optional index rebuild.
    arsenal_hw = dest / "arsenal" / "hardware.toml"
    arsenal_pat = dest / "arsenal" / "patterns.toml"
    if arsenal_hw.exists() or arsenal_pat.exists():
        from .arsenal import index as arsenal_index, store as arsenal_store

        try:
            arsenal_store.load_workspace(dest)
            arsenal_db = dest / ".cad" / "arsenal.sqlite3"
            if not arsenal_db.is_file():
                if fix:
                    arsenal_index.refresh(dest)
                    add_fixed(
                        "workspace",
                        ".cad/arsenal.sqlite3",
                        "arsenal_index_rebuilt",
                        "Rebuilt missing arsenal FTS5 search index.",
                    )
                else:
                    add_issue(
                        "workspace",
                        ".cad/arsenal.sqlite3",
                        "warning",
                        "arsenal_index_missing",
                        "Arsenal search index .cad/arsenal.sqlite3 has not been built yet.",
                        True,
                        "Run cad workspace check --fix or cad arsenal check.",
                    )
        except ValueError as exc:
            add_issue(
                "workspace",
                "arsenal/",
                "error",
                "arsenal_error",
                _sanitize_error(exc, dest),
                False,
                "Fix the invalid arsenal TOML file.",
            )

    # 8. Git-sync readiness checks.
    _check_git_sync(dest, fix=fix, git_sync=git_sync, add_issue=add_issue, add_fixed=add_fixed)

    # 9. Project scan.
    machine_cfg = None
    if rebuild:
        from . import machine

        machine_cfg = machine.load()

    project_rows: list[dict] = []
    projects_dir = dest / "projects"
    if projects_dir.is_dir() and not _is_link(projects_dir):
        for entry in sorted(projects_dir.iterdir(), key=lambda p: p.name.casefold()):
            if _is_link(entry):
                add_issue(
                    "project",
                    entry.name,
                    "error",
                    "linked_path",
                    f"Linked entry in projects/: {entry.name}",
                    False,
                    "Replace with a regular file or directory.",
                )
                if entry.is_dir():
                    project_rows.append(
                        {
                            "name": entry.name,
                            "kind": "unknown",
                            "status": "Check files",
                            "ok": False,
                            "revisions": 0,
                            "error": f"Linked entry in projects/: {entry.name}",
                        }
                    )
                continue
            if not entry.is_dir():
                continue
            row = _scan_project(
                entry,
                dest,
                fix=fix,
                rebuild=rebuild,
                server_running=server_running,
                machine_cfg=machine_cfg,
                add_issue=add_issue,
                add_fixed=add_fixed,
            )
            project_rows.append(row)

    return {
        "ok": not any(i["severity"] == "error" for i in issues),
        "mode": mode,
        "workspace": str(dest),
        "projects_checked": len(project_rows),
        "projects_ready": sum(
            1 for r in project_rows if r["status"] in ("Current", "Review", "Unbuilt")
        ),
        "projects_needing_rebuild": sum(
            1 for r in project_rows if r["status"] == "Rebuild"
        ),
        "projects_broken": sum(
            1 for r in project_rows if r["status"] == "Check files"
        ),
        "issues": issues,
        "fixed": fixed,
        "projects": project_rows,
    }
