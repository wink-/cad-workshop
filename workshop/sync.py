"""Explicit, per-project Git transfers. Workshop remotes and existing repos stay separate."""

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

from . import core
from .core import is_linked as linked

BASE = {"design.toml", "brief.md"}
FORMATS = {
    ".fcstd",
    ".step",
    ".stp",
    ".dxf",
    ".ifc",
    ".scad",
    ".py",
    ".svg",
    ".stl",
    ".3mf",
    ".blend",
    ".dwg",
    ".toml",
}
BRANCH = "refs/heads/main"
TRACKING = "refs/remotes/origin/main"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def git(folder, *args, ok=(0,), raw=False):
    result = subprocess.run(
        [
            "git",
            "-c",
            "core.autocrlf=false",
            "-c",
            "push.followTags=false",
            "-c",
            "push.recurseSubmodules=no",
            "-c",
            "http.followRedirects=false",
            *args,
        ],
        cwd=folder,
        # Include empty GIT_CONFIG_VALUE_n entries after Windows environment edits.
        env=os.environ.copy(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode not in ok:
        raise ValueError(
            result.stderr.decode(errors="replace").strip()
            or f"Project Git {args[0]} failed."
        )
    if raw:
        return result.stdout
    return result.stdout.decode(encoding="utf8", errors="surrogateescape").rstrip(
        "\r\n"
    )


def remote_url(spec):
    """Recheck GitHub visibility each time. Local mirrors are explicitly selected bare repos."""
    path = Path(spec)
    if path.is_absolute():
        path = path.resolve(strict=True)
        require(
            path.is_dir()
            and git(path, "rev-parse", "--is-bare-repository") == "true"
            and Path(git(path, "rev-parse", "--absolute-git-dir")).resolve() == path,
            "Select a dedicated local bare Git repository",
        )
        return path.as_posix()
    require(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9_.-]*", spec)
        and not spec.lower().endswith(".git")
        and spec.lower() != "wink-/cad-workshop",
        "Choose a separate private GitHub OWNER/REPO or an absolute local bare repository path.",
    )
    try:
        detail = json.loads(
            subprocess.check_output(
                [
                    "gh",
                    "repo",
                    "view",
                    "github.com/" + spec,
                    "--json",
                    "nameWithOwner,visibility",
                ]
            )
        )
    except (FileNotFoundError, subprocess.CalledProcessError) as e:
        raise ValueError(
            "Cannot confirm private visibility. Check GitHub CLI and repository access."
        ) from e
    require(
        detail.get("visibility") == "PRIVATE"
        and detail.get("nameWithOwner", "").lower() == spec.lower(),
        "GitHub must confirm the exact private project repository before sync.",
    )
    return "https://github.com/" + spec + ".git"


def portable(path):
    if path in BASE or path == "intent.json":
        return True
    parts = path.split("/")
    return (
        parts[0] == "src"
        and len(parts) > 1
        and Path(path).suffix.lower() in FORMATS
        and all(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]*", p)
            and not p.endswith((" ", "."))
            and not re.fullmatch(
                r"con|prn|aux|nul|com[0-9]|lpt[0-9]", p.split(".")[0].lower()
            )
            for p in parts[1:]
        )
    )


def local_path(folder, path):
    require(
        portable(path),
        f"Unsupported sync path {path!r}. Choose a reviewed source file under src/.",
    )
    obj = folder
    for name in path.split("/"):
        obj = obj / name
        require(not linked(obj), f"Linked path refused for {path}")
    return obj


def design(text, name):
    data = tomllib.loads(text.lstrip("\ufeff"))
    require(
        data.get("name") == name and data.get("kind") in core.TEMPLATES,
        f"Project must contain a matching design.toml for {name}",
    )


def check_tree(folder, ref, name):
    found = set()
    seen = set()
    for row in git(folder, "ls-tree", "-rz", ref).split("\0"):
        if not row:
            continue
        meta, path = row.split("\t", 1)
        require(
            meta.split()[0] in ("100644", "100755") and portable(path),
            f"Unsupported project entry {path!r}",
        )
        require(path.lower() not in seen, "Case-colliding project filenames")
        found.add(path)
        seen.add(path.lower())
    require(BASE <= found, "Sync needs design.toml and brief.md")
    # Project content is a blob. Trimming a CRLF as if it were Git status output can damage it.
    source = git(folder, "cat-file", "blob", ref + ":design.toml", raw=True)
    design(source.decode("utf-8-sig"), name)
    return found


def verify_remote(folder, url):
    for args in ((), ("--push",)):
        actual = git(folder, "remote", "get-url", *args, "--all", "origin")
        require(
            actual == url,
            "Project remote changed or rewritten. Check Git configuration before syncing.",
        )
    require(
        git(folder, "config", "--bool", "--get", "remote.origin.mirror", ok=(0, 1))
        != "true",
        "Mirror pushes are disabled",
    )


def init(folder, spec):
    require(
        not (folder / ".git").exists() and not linked(folder / ".git"),
        "Existing Git repository left untouched",
    )
    url = remote_url(spec)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "remote", "add", "origin", url)
    verify_remote(folder, url)
    git(
        folder,
        "config",
        "--local",
        "workshop.destination",
        url if Path(spec).is_absolute() else spec,
    )
    # Leave the design tree untouched. Additional files require explicit selection.
    exclude = folder / ".git/info/exclude"
    exclude.parent.mkdir(exist_ok=True)
    with exclude.open("a", encoding="utf8") as f:
        f.write("\n/*\n!/brief.md\n!/design.toml\n")
    return url


def managed(folder):
    repo = folder / ".git"
    require(
        repo.is_dir() and not linked(repo),
        "Run cad sync init on the source computer or cad sync clone on a new one.",
    )
    require(
        Path(git(folder, "rev-parse", "--show-toplevel")).resolve() == folder.resolve(),
        "Unexpected Git working directory",
    )
    spec = git(folder, "config", "--local", "--get", "workshop.destination", ok=(0, 1))
    require(
        spec and git(folder, "symbolic-ref", "--short", "HEAD") == "main",
        "Use a workshop-managed project on its main branch.",
    )
    return spec


def paths(folder):
    return {p for p in git(folder, "ls-files", "-z").split("\0") if p}


def fetch(folder, name):
    git(
        folder,
        "fetch",
        "--no-tags",
        "--no-recurse-submodules",
        "origin",
        BRANCH + ":" + TRACKING,
    )
    return check_tree(folder, TRACKING, name)


def clone(base, name, spec):
    folder = base / name
    require(
        not folder.exists() and not linked(folder),
        "Destination already exists. No files changed.",
    )
    with TemporaryDirectory(dir=base) as tmp:
        stage = Path(tmp) / name
        stage.mkdir()
        init(stage, spec)
        fetch(stage, name)
        git(stage, "merge", "--ff-only", "--no-overwrite-ignore", TRACKING)
        for key in ("src", "references"):
            (stage / key).mkdir(exist_ok=True)
        require(not folder.exists(), "Destination appeared during sync")
        stage.rename(folder)
    return folder


def pull(folder, name):
    tracked = paths(folder)
    for p in tracked:
        local_path(folder, p)
    require(
        not git(folder, "status", "--porcelain", "--untracked-files=no"),
        "Local edits found. Preserve them before pulling.",
    )
    incoming = fetch(folder, name)
    for p in incoming:
        if p not in tracked:
            dest = local_path(folder, p)
            require(
                not dest.exists(),
                f"Incoming source would overwrite an untracked file {p}",
            )
    git(folder, "merge", "--ff-only", "--no-overwrite-ignore", TRACKING)


def push(folder, name, message, include):
    require(message.strip(), "Specify a change description")
    for p in BASE | set(include):
        require(local_path(folder, p).is_file(), f"Missing project file {p}")
    for p in paths(folder):
        local_path(folder, p)
    design((folder / "design.toml").read_text(encoding="utf-8-sig"), name)
    require(
        not git(folder, "diff", "--cached", "--name-only"),
        "The project already has staged files. Review the index first.",
    )
    remote = git(folder, "ls-remote", "--heads", "origin")
    head = git(folder, "rev-parse", "--verify", "--quiet", "HEAD", ok=(0, 1))
    if not remote:
        require(
            not git(folder, "rev-parse", "--verify", "--quiet", TRACKING, ok=(0, 1)),
            "Previously synced remote history is missing. Check the destination before publishing.",
        )
    if remote:
        require(
            head and any(r.endswith("\t" + BRANCH) for r in remote.splitlines()),
            "Use an empty project remote at initialization, or clone an existing project into a new folder.",
        )
        fetch(folder, name)
        try:
            git(folder, "merge-base", "--is-ancestor", TRACKING, "HEAD")
        except ValueError as e:
            raise ValueError(
                "Remote has new edits. Preserve local changes and reconcile before pushing."
            ) from e
    git(folder, "add", "-u")
    git(folder, "add", "--force", "--", *sorted(BASE | set(include)))
    tree = git(folder, "write-tree")
    check_tree(folder, tree, name)
    if git(folder, "diff", "--cached", "--name-only"):
        git(
            folder,
            "-c",
            "user.name=CAD Workshop",
            "-c",
            "user.email=workshop@localhost",
            "commit",
            "-q",
            "-m",
            message,
        )
    # Also inspect unpublished commits after a failed/retried push.
    for ref in git(
        folder, "rev-list", TRACKING + "..HEAD" if remote else "HEAD"
    ).splitlines():
        check_tree(folder, ref, name)
    git(folder, "push", "--no-follow-tags", "origin", "HEAD:" + BRANCH)


def register(sub):
    parser = sub.add_parser(
        "sync", help="manage one design in its own private Git repository"
    )
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("init", "clone", "status", "pull", "push"):
        p = actions.add_parser(action)
        p.add_argument("name")
        if action in ("init", "clone"):
            p.add_argument(
                "--remote",
                required=True,
                help="private OWNER/REPO or absolute local bare repository",
            )
        if action == "push":
            p.add_argument("-m", "--message", required=True)
            p.add_argument(
                "--include",
                action="append",
                default=[],
                metavar="src/FILE",
                help="add an explicitly reviewed CAD source",
            )
        p.add_argument("--json", action="store_true")


def run(args, base=None):
    core.valid_name(args.name)
    base = base or core.data_root() / "projects"
    folder = base / args.name
    require(
        not linked(base) and not linked(folder), "Use real project directories for sync"
    )
    if args.action == "clone":
        clone(base, args.name, args.remote)
    else:
        require(folder.is_dir(), "Missing project")
        if args.action == "init":
            for path in BASE:
                require(local_path(folder, path).is_file(), f"Missing {path}")
            design((folder / "design.toml").read_text(encoding="utf-8-sig"), args.name)
            init(folder, args.remote)
        else:
            spec = managed(folder)
            if args.action != "status":
                verify_remote(folder, remote_url(spec))
            if args.action == "pull":
                pull(folder, args.name)
            elif args.action == "push":
                push(folder, args.name, args.message, args.include)
    report = dict(
        project=args.name,
        action=args.action,
        revision=git(folder, "rev-parse", "--verify", "--quiet", "HEAD", ok=(0, 1))
        or None,
        tracked=sorted(paths(folder)),
        changes=git(folder, "status", "--porcelain").splitlines(),
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(args.name, args.action, report["revision"] or "no commit yet")
        print("Tracked:", ", ".join(report["tracked"]) or "none")
        for change in report["changes"]:
            print(change)
