"""Read-only workspace and project scanner with opt-in safe repairs and Git-sync setup."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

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
.DS_Store
Thumbs.db
desktop.ini
.env
.env.*
!.env.example
*.pem
*.key
*.p12
*.pfx
*.kdbx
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
_SENSITIVE_MACHINE_RE = re.compile(r"^\.cad/(?:auth/|cloud_sync)")
_WARN_FILE_BYTES = 25 * 1024 * 1024
_BLOCK_FILE_BYTES = 95 * 1024 * 1024
_TEXT_SCAN_MAX_BYTES = 2 * 1024 * 1024
_OS_JUNK_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})
_SECRET_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx", ".kdbx", ".jks"})
_SECRET_NAMES = frozenset(
    {"id_rsa", "id_ed25519", "id_ecdsa", ".netrc", "credentials.json", "token.json"}
)
_SECRET_PATTERNS = (
    (
        "private key header",
        re.compile(r"-----BEGIN " r"(?:[A-Z0-9]+ )*" r"PRIVATE KEY-----"),
    ),
    (
        "GitHub token",
        re.compile(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{16,}\b"),
    ),
    (
        "API key",
        re.compile(r"\bsk-(?:proj-|ant-)[A-Za-z0-9_-]{16,}\b"),
    ),
    (
        "AWS access key",
        re.compile(r"\bAKIA" r"[0-9A-Z]{16}\b"),
    ),
    (
        "Google API key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    ),
    (
        "Slack token",
        re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    ),
    (
        "credentialed URL",
        re.compile(r"https?://[^\s/:@]+:[^\s/@]+@[^\s/]+"),
    ),
)
_DEFAULT_WALK_SKIP_DIRS = frozenset(
    {
        ".git",
        "out",
        ".cad/auth",
        ".cad/cache",
        ".cad/backups",
        ".cad/archive",
        ".cad/cloud_failed",
    }
)


def _normalize_remote(url: str) -> str:
    value = url.strip()
    if value.endswith(".git"):
        value = value[:-4]
    value = re.sub(r"^(?:https?|ssh|git)://", "", value, flags=re.IGNORECASE)
    if "@" in value:
        # Handle SCP-style git@host:owner/repo as well as user@host/owner/repo.
        after_at = value.split("@", 1)[1]
        if ":" in after_at and "/" in after_at.split(":", 1)[1] and not after_at.split(":", 1)[1].startswith("/"):
            value = after_at.replace(":", "/", 1)
        elif ":" in after_at and "/" not in after_at.split(":", 1)[0]:
            value = after_at.replace(":", "/", 1)
        else:
            value = after_at
    return value.rstrip("/").lower()


def _is_secret_filename(rel: str) -> bool:
    name = Path(rel).name
    lower = name.lower()
    if lower == ".env" or (
        lower.startswith(".env.") and lower not in (".env.example", ".env.sample")
    ):
        return True
    if Path(lower).suffix in _SECRET_SUFFIXES:
        return True
    return lower in _SECRET_NAMES


def _scan_file_for_secrets(path: Path) -> str | None:
    if path.suffix.lower() == ".sqlite3":
        return None
    try:
        st = path.lstat()
        if st.st_size > _TEXT_SCAN_MAX_BYTES:
            return None
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\0" in raw:
        return None
    text = raw.decode("utf-8", errors="ignore")
    for label, pattern in _SECRET_PATTERNS:
        if pattern.search(text):
            return label
    return None


def _is_git_ignored(dest: Path, rel: str) -> bool:
    try:
        res = subprocess.run(
            ["git", "-C", str(dest), "check-ignore", "-q", "--", rel],
            env=os.environ.copy(),
            stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _git_upload_candidates(dest: Path, has_git: bool) -> list[tuple[str, Path, bool]]:
    if has_git:
        seen: dict[str, bool] = {}
        for args, tracked in (
            (["ls-files", "-z"], True),
            (["ls-files", "--others", "--exclude-standard", "-z"], False),
        ):
            try:
                raw = subprocess.check_output(
                    ["git", "-C", str(dest), *args],
                    env=os.environ.copy(),
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                )
            except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                continue
            for item in raw.split(b"\0"):
                if not item:
                    continue
                rel = item.decode("utf-8", errors="replace").replace("\\", "/")
                if rel not in seen or tracked:
                    seen[rel] = seen.get(rel, False) or tracked
        return [(rel, dest / rel, is_tracked) for rel, is_tracked in sorted(seen.items())]

    candidates: list[tuple[str, Path, bool]] = []
    for cur_root, dirnames, filenames in os.walk(dest, followlinks=False):
        cur_path = Path(cur_root)
        rel_dir = cur_path.relative_to(dest).as_posix() if cur_path != dest else ""
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            child = cur_path / d
            if _is_link(child):
                continue
            child_rel = f"{rel_dir}/{d}" if rel_dir else d
            if (
                child_rel in _DEFAULT_WALK_SKIP_DIRS
                or re.fullmatch(r"projects/[^/]+/out", child_rel)
            ):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fname in sorted(filenames):
            fpath = cur_path / fname
            if _is_link(fpath):
                continue
            rel = f"{rel_dir}/{fname}" if rel_dir else fname
            candidates.append((rel, fpath, False))
    return candidates


def _find_nested_git_repos(dest: Path, has_git: bool) -> list[str]:
    nested: list[str] = []
    for cur_root, dirnames, filenames in os.walk(dest, followlinks=False):
        cur_path = Path(cur_root)
        if cur_path != dest:
            has_nested_git = ".git" in dirnames or ".git" in filenames
            if has_nested_git:
                rel = cur_path.relative_to(dest).as_posix()
                if not (has_git and _is_git_ignored(dest, rel)):
                    nested.append(rel)
                if ".git" in dirnames:
                    dirnames.remove(".git")
        else:
            if ".git" in dirnames:
                dirnames.remove(".git")
        dirnames[:] = [d for d in sorted(dirnames) if not _is_link(cur_path / d)]
    return nested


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


def _check_git_sync(
    dest: Path,
    app_root: Path,
    *,
    fix: bool,
    git_sync: bool,
    server_running: bool,
    add_issue,
    add_fixed,
) -> None:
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

    if server_running:
        add_issue(
            "workspace",
            ".cad/server.json",
            "error" if (git_sync and (dest / ".cad/catalog.sqlite3").is_file()) else "warning",
            "studio_running",
            "Studio is currently running against this workspace; close it before committing or pushing.",
            False,
            "Run cad stop so SQLite checkpoints cleanly before committing.",
        )

    for rel in _find_nested_git_repos(dest, has_git):
        add_issue(
            "workspace",
            rel,
            "error",
            "nested_git_repo",
            f"Nested Git repository inside {rel}/.git would become an empty gitlink when cloned on another computer.",
            False,
            "Remove the nested .git folder (after backing up its history if needed) or ignore that folder in .gitignore.",
        )

    if has_git:
        remotes: list[tuple[str, str]] = []
        seen_remotes: set[tuple[str, str]] = set()
        try:
            remote_out = subprocess.check_output(
                ["git", "-C", str(dest), "remote", "-v"],
                env=os.environ.copy(),
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=10,
            )
            for line in remote_out.splitlines():
                parts = line.split()
                if len(parts) >= 2:
                    pair = (parts[0], parts[1])
                    if pair not in seen_remotes:
                        seen_remotes.add(pair)
                        remotes.append(pair)
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            remotes = []

        app_origin_norm = ""
        if (app_root / ".git").exists():
            try:
                app_url = subprocess.check_output(
                    ["git", "-C", str(app_root), "remote", "get-url", "origin"],
                    env=os.environ.copy(),
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=10,
                ).strip()
                app_origin_norm = _normalize_remote(app_url)
            except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                app_origin_norm = ""

        for remote_name, remote_url in remotes:
            norm_url = _normalize_remote(remote_url)
            if (app_origin_norm and norm_url == app_origin_norm) or norm_url.endswith(
                "/wink-/cad-workshop"
            ):
                add_issue(
                    "workspace",
                    remote_name,
                    "error",
                    "public_remote",
                    f"Git remote '{remote_name}' points to the public CAD Workshop application repository.",
                    False,
                    "Point origin to a separate PRIVATE repository before pushing.",
                )

        if git_sync and not remotes:
            add_issue(
                "workspace",
                ".git",
                "info",
                "no_git_remote",
                "No Git remote configured yet.",
                False,
                "Create a private repository and run: git remote add origin <private-url>",
            )

    for rel, full_path, is_tracked in _git_upload_candidates(dest, has_git):
        if _is_link(full_path):
            continue
        try:
            st = full_path.lstat()
        except OSError:
            continue
        if not os.path.isfile(full_path):
            continue

        if _MACHINE_TRACKED_RE.match(rel):
            if _SENSITIVE_MACHINE_RE.match(rel):
                add_issue(
                    "workspace",
                    rel,
                    "error",
                    "sensitive_machine_file",
                    f"Sensitive machine-local file would be uploaded: {rel}",
                    False,
                    "Untrack with git rm --cached and ensure it is ignored in .gitignore.",
                )
            else:
                add_issue(
                    "workspace",
                    rel,
                    "warning",
                    "tracked_machine_file" if is_tracked else "unignored_machine_file",
                    f"Machine-local or generated file is tracked in Git: {rel}"
                    if is_tracked
                    else f"Machine-local or generated file is not ignored by Git: {rel}",
                    False,
                    "Untrack with git rm --cached and update .gitignore."
                    if is_tracked
                    else "Add this path to .gitignore before committing.",
                )

        if Path(rel).name.lower() in _OS_JUNK_NAMES:
            add_issue(
                "workspace",
                rel,
                "warning",
                "os_junk_file",
                f"OS metadata file would be committed: {rel}",
                False,
                "Delete it or ignore it in .gitignore.",
            )

        is_secret_file = _is_secret_filename(rel)
        if is_secret_file:
            add_issue(
                "workspace",
                rel,
                "error",
                "secret_file",
                f"Possible credential or key file would be uploaded: {rel}",
                False,
                "Remove or ignore credential files before committing.",
            )

        size_bytes = st.st_size
        size_mib = size_bytes / (1024 * 1024)
        if size_bytes >= _BLOCK_FILE_BYTES:
            add_issue(
                "workspace",
                rel,
                "error",
                "oversized_file",
                f"File is {size_mib:.1f} MiB (exceeds {_BLOCK_FILE_BYTES // (1024 * 1024)} MiB pre-upload limit; GitHub rejects pushes over 100 MiB).",
                False,
                "Remove, compress, or ignore this file before committing.",
            )
        elif size_bytes >= _WARN_FILE_BYTES:
            add_issue(
                "workspace",
                rel,
                "warning",
                "large_file",
                f"Large file ({size_mib:.1f} MiB) would slow clones and pushes: {rel}",
                False,
                "Consider ignoring large raw media/scans or storing them separately.",
            )

        if not is_secret_file:
            secret_label = _scan_file_for_secrets(full_path)
            if secret_label is not None:
                add_issue(
                    "workspace",
                    rel,
                    "error",
                    "secret_detected",
                    f"Possible {secret_label} detected in {rel}.",
                    False,
                    "Remove the secret before committing and rotate it if already pushed.",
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


def _rebuild_project(entry, info, config, before):
    """Validate the candidate off to the side, then append only its output folder."""
    from . import intent
    from .app import projects
    from .review import records

    out = entry / "out"
    out.mkdir(exist_ok=True)
    records.regular(out, True)
    lock = out / ".workshop-save"
    if lock.exists() or _is_link(lock):
        raise ValueError("A save is in progress. Check the project lock before retrying.")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / entry.name
        stage.mkdir()
        (stage / "design.toml").write_bytes(projects.guard(entry, info))
        # Keep the saved printer profile or drawing overrides for a checked record.
        projects.build(stage, config, before=before)
        candidate = records.read(stage)
        intent.checked(candidate)
        intent.enforce(candidate, intent.current(entry))
        target = out / candidate.directory.name
        lock.mkdir()
        try:
            projects.guard(entry, info)
            if target.name <= info["revision"] or target.exists() or _is_link(target):
                raise ValueError("Revision clock conflict. Check the system clock.")
            candidate.directory.rename(target)
        finally:
            lock.rmdir()
    updated = projects.describe(entry)
    if updated.get("digest") != candidate.digest or updated["revision"] != target.name:
        raise ValueError("Project changed during rebuild. Check the latest revision.")
    return updated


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
    from . import intent
    from .app import projects as app_projects
    from .review import records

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
        from .app import assembly_edits, mesh_assembly

        try:
            design = assembly_edits.open_design(entry)
            info = design.info
            if info["status"] == "Current":
                verified = mesh_assembly.validate(design.folder)
                if verified["digest"] != info["digest"]:
                    raise ValueError("Assembly changed during validation.")
            return {
                "name": name,
                "kind": info.get("kind", "assembly"),
                "status": info.get("status", "Unbuilt"),
                "ok": info.get("status") in ("Current", "Review", "Unbuilt"),
                "validated": info["status"] == "Current",
                "revisions": len(info.get("revisions", [])),
            }
        except Exception as exc:
            return fail(
                "invalid_assembly", _sanitize_error(exc, dest),
                "Inspect the saved assembly and its source meshes in Studio.",
            )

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

    before = None
    validation_error = None
    if info["status"] in ("Current", "Review"):
        # Studio's status checks the saved hashes. Reopening the exports also
        # catches older, internally consistent output rejected by today's engine.
        try:
            before = records.read(entry)
            if (
                before.digest != info["digest"]
                or before.directory.name != info["revision"]
            ):
                raise ValueError("Project changed during validation. Check it again.")
            intent.enforce(before, intent.current(entry))
        except (ValueError, KeyError, OSError, TypeError, IndexError) as exc:
            return fail("invalid_revision", _sanitize_error(exc, dest))
        try:
            intent.checked(before)
        except Exception as exc:
            validation_error = _sanitize_error(exc, dest)
            info = dict(info, status="Rebuild", error=validation_error)

    rebuild_error = None
    if info["status"] in ("Rebuild", "Unbuilt") and rebuild:
        try:
            info = _rebuild_project(entry, info, machine_cfg, before)
            reason = (
                f" Previous validation failed: {validation_error}"
                if validation_error else ""
            )
            add_fixed(
                "project",
                name,
                "rebuilt_project",
                f"Rebuilt and validated {name} ({info['status']}).{reason}",
            )
        except Exception as exc:
            rebuild_error = _sanitize_error(exc, dest)
            add_issue(
                "project",
                name,
                "error",
                "rebuild_failed",
                f"Rebuild failed: {rebuild_error}",
                False,
                "Check the project inputs and the validator's message before retrying.",
            )
    elif validation_error:
        add_issue(
            "project", name, "error", "validation_failed",
            f"Saved revision failed validation: {validation_error}",
            True, f"Check the inputs and run cad workspace check --project {name} --rebuild.",
        )
    elif info["status"] == "Rebuild":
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
        "ok": not rebuild_error and info["status"] in ("Current", "Review", "Unbuilt"),
        "validated": info["status"] in ("Current", "Review"),
        "review_codes": sorted({
            item["code"] for item in info.get("findings", [])
            if item["code"] != "CONCEPT_ONLY"
        }),
        "revisions": len(info.get("revisions", [])),
    }
    if rebuild_error or info.get("error"):
        row["error"] = rebuild_error or info["error"]
    return row


def check(
    root: Path,
    path: Path | None = None,
    *,
    fix: bool = False,
    rebuild: bool = False,
    git_sync: bool = False,
    projects: list[str] | None = None,
) -> dict:
    """Scan a workspace and its projects. Strictly read-only unless fix or rebuild is True."""
    mode, dest = resolve_target(root, path)
    app_root = Path(root).resolve()
    is_personal = dest.resolve() != app_root
    projects_dir = dest / "projects"
    selected = set(projects) if projects is not None else None
    if selected is not None:
        if git_sync:
            raise ValueError("--git-sync requires a full workspace check. Omit --project.")
        if not selected or not projects_dir.is_dir() or _is_link(projects_dir):
            raise ValueError("Select an existing project in this workspace.")
        for name in selected:
            core.valid_name(name)
        available = {p.name for p in projects_dir.iterdir() if p.is_dir()}
        missing = selected - available
        if missing:
            raise ValueError("Unknown workspace project: " + ", ".join(sorted(missing)))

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
    has_sidecars = False
    for sidecar_name in _SQLITE_SIDECARS:
        sidecar = dest / ".cad" / sidecar_name
        if sidecar.exists() or _is_link(sidecar):
            has_sidecars = True
            add_issue(
                "workspace",
                f".cad/{sidecar_name}",
                "error" if git_sync else "warning",
                "sqlite_sidecar",
                f"SQLite sidecar present: .cad/{sidecar_name}.",
                False,
                "Close Studio and CLI tools so SQLite checkpoints cleanly before committing or syncing.",
            )

    # 5. Catalog ledger validation (strictly read-only; skip when WAL/live server present).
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
    elif catalog_db.is_file() and not has_sidecars and not server_running:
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

    # 8. Git-sync readiness and pre-upload safety checks.
    _check_git_sync(
        dest,
        app_root,
        fix=fix,
        git_sync=git_sync,
        server_running=server_running,
        add_issue=add_issue,
        add_fixed=add_fixed,
    )

    # 9. Project scan.
    from .parts import catalog

    machine_cfg = None
    if rebuild:
        from . import machine

        machine_cfg = machine.load()

    project_rows: list[dict] = []
    if projects_dir.is_dir() and not _is_link(projects_dir):
        for entry in sorted(projects_dir.iterdir(), key=lambda p: p.name.casefold()):
            if selected is not None and entry.name not in selected:
                continue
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
            with catalog.local_profiles(dest):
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
        "git_upload_checked": git_sync or (dest / ".git").exists(),
        "mode": mode,
        "workspace": str(dest),
        "projects_checked": len(project_rows),
        "projects_validated": sum(bool(r.get("validated")) for r in project_rows),
        "projects_for_review": sum(bool(r.get("review_codes")) for r in project_rows),
        "projects_ready": sum(r["ok"] for r in project_rows),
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
