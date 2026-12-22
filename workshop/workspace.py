"""Resolve private data independently from the application, without moving files."""

import json
import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

SIBLING = "cad-workshop-personal"
ENV_VAR = "CAD_WORKSPACE"
MARKER = Path(".cad/personal.json")
SELECTOR = Path(".cad/workspace.json")
DIRECTORIES = (".cad", "projects", "profiles", "profiles/local", "out")


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _entry(path):
    """lstat also sees dangling links. Permission failures must stop discovery."""
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return None
    _check(
        not stat.S_ISLNK(entry.st_mode) and not path.is_junction(),
        "Linked workspace paths are not supported.",
    )
    return entry


def _directory(path, *, required=False):
    entry = _entry(path)
    if entry is None:
        _check(
            not required,
            "Missing workspace directory. Select an initialized folder with cad workspace use PATH.",
        )
        return False
    _check(stat.S_ISDIR(entry.st_mode), "Expected a workspace directory.")
    return True


def _file(path):
    entry = _entry(path)
    if entry is None:
        return False
    _check(
        stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1,
        "Expected a regular workspace file without links.",
    )
    return True


def _checked_path(root, value):
    # Inspect each component before collapsing '..', including a link followed
    # by '..' that would otherwise be hidden by normalization.
    path = root / Path(value)
    _check(path.is_absolute() and str(path).isprintable(), "Invalid workspace path.")
    current = Path(path.anchor)
    for name in path.parts[1:]:
        current = current.parent if name == ".." else current / name
        _directory(current)
    return current


def _target(root, path):
    destination = _checked_path(root, path)
    _check(
        not destination.is_relative_to(root) and not root.is_relative_to(destination),
        "Keep the personal workspace separate from the application checkout.",
    )
    for parent in (destination, *destination.parents):
        _check(
            not (
                (parent / "workshop/__main__.py").exists()
                or ((parent / "pyproject.toml").exists() and (parent / "cad").exists())
            ),
            "A personal workspace cannot be inside a CAD Workshop application.",
        )
        if parent != destination:
            _check(not (parent / MARKER).exists(), "Do not nest personal workspaces.")
    return destination


def _unique(pairs):
    data = dict(pairs)
    _check(len(data) == len(pairs), "Duplicate workspace settings.")
    return data


def _read(path, key):
    _check(
        _file(path), "Missing personal marker. Use cad workspace init for a new folder."
    )
    _check(path.stat().st_size <= 65536, "Oversized workspace settings.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid workspace settings or marker.") from exc
    _check(
        isinstance(data, dict)
        and set(data) == {"schema", key}
        and type(data["schema"]) is int
        and data["schema"] == 1
        and isinstance(data[key], str)
        and data[key].isprintable()
        and data[key],
        "Invalid workspace settings or marker.",
    )
    return data[key]


def _validate(root, path):
    dest = _target(root, path)
    for directory in DIRECTORIES:
        _directory(dest / directory, required=True)
    _check(
        _read(dest / MARKER, "kind") == SIBLING, "Unknown personal workspace marker."
    )
    _file(dest / ".cad/catalog.sqlite3")
    return dest


def _private(root):
    # Do not silently switch away from an existing standalone installation.
    if any(
        _entry(root / ".cad" / ("catalog.sqlite3" + suffix)) is not None
        for suffix in ("", "-wal", "-shm", "-journal")
    ):
        return True
    projects = root / "projects"
    if _directory(projects) and any(
        p.name != "README.md" or not _file(p) for p in projects.iterdir()
    ):
        return True
    local = root / "profiles/local"
    return _directory(root / "profiles") and _directory(local) and any(local.iterdir())


def permission_hint(exc: PermissionError) -> str:
    detail = str(exc) or "Permission denied"
    return (
        f"Cannot access the selected personal workspace ({detail}). "
        "Check folder ownership/ACLs (on Windows: Properties -> Security or icacls) "
        "or switch workspaces with: cad workspace use PATH"
    )


def _discover(root):
    # Keep unrelated standalone roots untouched, including temporary test trees
    # under macOS system aliases. Check every component before following a pointer.
    root = Path(root).absolute()
    _directory(root)
    _directory(root / ".cad")
    raw_env = os.environ.get(ENV_VAR, "").strip()
    if raw_env:
        _check(raw_env.isprintable(), "Invalid CAD_WORKSPACE path.")
        path = Path(raw_env)
        _check(
            path.is_absolute() and ".." not in path.parts,
            "Expected an absolute CAD_WORKSPACE path.",
        )
        dest = _target(_checked_path(Path.cwd(), root), path)
        _directory(dest, required=True)
        for directory in DIRECTORIES:
            _directory(dest / directory)
        _file(dest / ".cad/catalog.sqlite3")
        return "env", dest
    selector = root / SELECTOR
    if _file(selector):
        root = _checked_path(Path.cwd(), root)
        path = Path(_read(selector, "path"))
        _check(
            path.is_absolute() and ".." not in path.parts,
            "Expected an absolute personal workspace path.",
        )
        return "selected", _validate(root, path)
    sibling = root.parent / SIBLING
    if (
        sibling != root
        and sibling.is_dir()
        and not _private(root)
        and _directory(sibling)
        and _directory(sibling / ".cad")
        and _file(sibling / MARKER)
    ):
        return "sibling", _validate(_checked_path(Path.cwd(), root), sibling)
    return "local", root


def _selection(root):
    try:
        return _discover(root)
    except PermissionError as exc:
        raise PermissionError(permission_hint(exc)) from exc


def home(root: Path) -> Path:
    """Resolve the current data root without creating directories or settings."""
    return _selection(root)[1]


def show(root: Path) -> dict:
    """Only the explicit workspace command reports absolute private paths."""
    mode, path = _selection(root)
    return {
        "ok": True,
        "mode": mode,
        "path": str(path),
        "projects": str(path / "projects"),
    }


def _app(root):
    root = _checked_path(Path.cwd(), root)
    _directory(root, required=True)
    _directory(root / ".cad")
    _file(root / SELECTOR)
    return root


def use(root: Path, path: Path) -> Path:
    """Select one initialized data root. An explicit selection can repair a stale pointer."""
    root = _app(root)
    dest = _validate(root, path)
    selector = root / SELECTOR
    selector.parent.mkdir(mode=0o700, exist_ok=True)
    _directory(selector.parent, required=True)
    with NamedTemporaryFile(
        dir=selector.parent, mode="w", encoding="utf8", delete_on_close=False
    ) as stream:
        json.dump({"schema": 1, "path": str(dest)}, stream)
        stream.write("\n")
        stream.close()
        _file(selector)
        os.replace(stream.name, selector)
    return dest


def init(root: Path, path: Path | None = None) -> Path:
    """Create an empty personal workspace. Never import files or initialize Git."""
    root = _app(root)
    dest = _target(root, root.parent / SIBLING if path is None else path)
    _check(
        not _directory(dest),
        "Workspace destination already exists. Select an initialized folder with cad workspace use PATH.",
    )
    dest.mkdir(mode=0o700, parents=True)
    for directory in DIRECTORIES:
        (dest / directory).mkdir(mode=0o700)
    with (dest / ".gitignore").open("x", encoding="utf8") as stream:
        stream.write("/.cad/\n/out/\n/profiles/local/\n/projects/\n")
    with (dest / MARKER).open("x", encoding="utf8") as stream:
        json.dump({"schema": 1, "kind": SIBLING}, stream)
        stream.write("\n")
    return use(root, dest)


def register(sub):
    parser = sub.add_parser("workspace", help="select a separate personal data folder")
    actions = parser.add_subparsers(dest="action", required=True)
    for name, desc in (
        ("init", "create and select an empty personal workspace"),
        ("use", "select an initialized personal workspace"),
        ("show", "show the selected data location, including private paths"),
        ("check", "scan workspace health and projects for loading issues"),
    ):
        command = actions.add_parser(name, help=desc)
        if name == "init":
            command.add_argument(
                "path", type=Path, nargs="?", help=f"default: ../{SIBLING}"
            )
        elif name == "use":
            command.add_argument("path", type=Path)
        elif name == "check":
            command.add_argument("path", type=Path, nargs="?")
            command.add_argument(
                "--project", action="append", metavar="NAME",
                help="limit project checks and rebuilds to this name (repeatable, incompatible with --git-sync)",
            )
            command.add_argument(
                "--fix", action="store_true", help="apply safe non-destructive repairs"
            )
            command.add_argument(
                "--rebuild",
                action="store_true",
                help="build missing or stale revisions and repair failed export validation",
            )
            command.add_argument(
                "--git-sync",
                action="store_true",
                help="check or write private-repo .gitignore, .gitattributes, and .gitkeep files",
            )
        command.add_argument("--json", action="store_true")


def run(args):
    from . import core

    if args.action == "check":
        from . import workspace_check

        result = workspace_check.check(
            core.ROOT,
            args.path,
            fix=args.fix,
            rebuild=args.rebuild,
            git_sync=args.git_sync,
            projects=args.project,
        )
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Workspace ({result['mode']})  {result['workspace']}")
            print(
                f"Projects  {result['projects_checked']} checked · "
                f"{result['projects_ready']} ready · "
                f"{result['projects_needing_rebuild']} need rebuild · "
                f"{result['projects_broken']} broken"
            )
            print(
                f"Revisions  {result['projects_validated']} validated · "
                f"{result['projects_for_review']} for design review"
            )
            for item in result["fixed"]:
                print(f"  [fixed] {item['target']}: {item['message']}")
            for item in result["issues"]:
                print(f"  [{item['severity']}] {item['target']}: {item['message']}")
                if item.get("hint"):
                    print(f"           {item['hint']}")
            if not result["issues"] and not result["fixed"]:
                print("  No issues found.")
        return 0 if result["ok"] else 1
    if args.action == "init":
        init(core.ROOT, args.path)
    elif args.action == "use":
        use(core.ROOT, args.path)
    result = show(core.ROOT)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Workspace ({result['mode']})  {result['path']}")
        print("Projects ", result["projects"])
        if args.action != "show":
            print("Selection saved for this checkout. Existing data stays in place.")
    return 0
