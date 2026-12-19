"""Standalone, standard-library release manager. Also runs from the recovery copy."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib

TAG = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
OFFICIAL = "https://github.com/wink-/cad-workshop"
PREVIOUS = "previous-release.json"
JOURNAL = "pending-release.json"


def git(root, *args):
    # Windows can lose empty inherited values (including GIT_CONFIG_VALUE_n)
    # after Python restores os.environ. Preserve those settings explicitly.
    p = subprocess.run(
        ["git", *args], cwd=root, env=os.environ.copy(),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if p.returncode:
        raise ValueError(
            p.stderr.decode(errors="replace").strip() or f"git {args[0]} failed"
        )
    return p.stdout.decode(errors="surrogateescape").strip()


def version(tag):
    m = TAG.fullmatch(tag)
    if not m:
        raise ValueError("Expected a release tag such as v0.14.5")
    return tuple(map(int, m.groups()))


def clean(root):
    if (
        not (root / ".git").exists()
        or Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root.resolve()
    ):
        raise ValueError(
            "Use a Git checkout of cad-workshop. ZIP copies cannot switch versions."
        )
    if git(
        root,
        "status",
        "--porcelain",
        "--untracked-files=normal",
        "--ignore-submodules=none",
    ):
        raise ValueError(
            "Workshop has local changes. Save them before switching releases."
        )
    private = root / ".cad"
    if private.is_symlink() or private.is_junction():
        raise ValueError("Refusing a linked .cad directory")
    private.mkdir(exist_ok=True)
    for name in (
        "MERGE_HEAD",
        "CHERRY_PICK_HEAD",
        "REVERT_HEAD",
        "rebase-merge",
        "rebase-apply",
        "BISECT_LOG",
    ):
        if (root / git(root, "rev-parse", "--git-path", name)).exists():
            raise ValueError("Finish the Git operation before switching releases.")
    return git(root, "rev-parse", "HEAD")


def target_tag(root, requested, offline):
    if requested:
        version(requested)
    if offline:
        tags = git(root, "tag", "--list", "v*").splitlines()
    else:
        origin = git(root, "remote", "get-url", "origin")
        if not (
            origin.removesuffix(".git").lower() == OFFICIAL
            or origin
            in (
                "git@github.com:wink-/cad-workshop.git",
                "ssh://git@github.com/wink-/cad-workshop.git",
            )
            or (Path(origin).is_absolute() and Path(origin).is_dir())
        ):
            raise ValueError(
                "Use the official workshop origin or a trusted local Git mirror."
            )
        refs = git(root, "ls-remote", "--tags", "--refs", "origin", "refs/tags/v*")
        tags = [line.split("refs/tags/")[-1] for line in refs.splitlines()]
    choices = [tag for tag in tags if TAG.fullmatch(tag)]
    if not choices or requested and requested not in choices:
        raise ValueError(
            "No matching workshop release. Check the requested tag and offline cache."
        )
    tag = requested or max(choices, key=version)
    if not offline:
        ref = f"refs/tags/{tag}"
        git(
            root,
            "fetch",
            "--no-tags",
            "--no-recurse-submodules",
            "origin",
            f"{ref}:{ref}",
        )
    commit = git(root, "rev-parse", f"refs/tags/{tag}^{{commit}}")
    if (
        tomllib.loads(git(root, "show", commit + ":pyproject.toml"))["project"][
            "version"
        ]
        != tag[1:]
    ):
        raise ValueError("Release tag and package version disagree")
    return tag, commit


def inspect_target(root, commit):
    if not isinstance(commit, str) or not re.fullmatch(
        "[0-9a-f]{40}|[0-9a-f]{64}", commit
    ):
        raise ValueError("Invalid deployment checkpoint")
    paths = git(root, "ls-tree", "-rz", "--name-only", commit).split("\0")
    for path in paths:
        key = path.replace("\\", "/").lower()
        if (
            key.startswith((".cad/", "out/", "profiles/local/"))
            or key.startswith("projects/")
            and key != "projects/readme.md"
        ):
            raise ValueError("Target release tracks machine state or private projects")
    if not {
        "setup/install.sh",
        "setup/install.ps1",
        "uv.lock",
        "cad",
        "cad.cmd",
    } <= set(paths):
        raise ValueError("Target lacks the workshop installers or lockfile")


def install(root, offline):
    if os.name == "nt":
        cmd = [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "RemoteSigned",
            "-File",
            "setup/install.ps1",
        ]
        if offline:
            cmd.append("-Offline")
    else:
        cmd = ["bash", "setup/install.sh"]
        if offline:
            cmd.append("--offline")
    subprocess.run(cmd, cwd=root, check=True)


def replace_file(dest, data):
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        f.write(data)
    Path(f.name).replace(dest)


def rescue(cache):
    # Use the base interpreter so this command still runs with a broken venv or old checkout.
    base = sys._base_executable
    replace_file(cache / "recover.py", Path(__file__).read_bytes())
    if os.name == "nt":
        exe = base.replace("%", "%%")
        script = f'@echo off\r\ncd /d "%~dp0.." || exit /b 1\r\n"{exe}" -I -S ".cad\\recover.py" recover %*\r\n'
        replace_file(cache / "recover.cmd", script.encode("mbcs"))
    else:
        script = (
            '#!/bin/sh\nset -eu\ncd -P "$(dirname "$0")/.."\nexec '
            + shlex.quote(base)
            + ' -I -S .cad/recover.py recover "$@"\n'
        )
        replace_file(cache / "recover.sh", script.encode())


def previous(root, pending=False):
    path = root / ".cad" / (JOURNAL if pending else PREVIOUS)
    if not path.is_file():
        raise ValueError(
            "No local checkpoint. Use cad rollback --to vX.Y.Z with a known release."
        )
    data = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(data, dict) or data.keys() != {"before", "after"}:
        raise ValueError("Invalid deployment checkpoint")
    for commit in data.values():
        inspect_target(root, commit)
    return data


def checkout(root, commit):
    git(root, "checkout", "--no-overwrite-ignore", "--detach", commit)
    if git(root, "rev-parse", "HEAD") != commit:
        raise ValueError("Release checkout could not be verified")


def restore(root, offline):
    before = previous(root, True)
    current = clean(root)
    if current not in before.values():
        raise ValueError(
            "HEAD changed since the interrupted deployment. Inspect the Git history first."
        )
    checkout(root, before["before"])
    install(root, offline)
    (root / ".cad" / JOURNAL).unlink()
    print("Restored and tested", before["before"])


def switch(root, current, target, offline):
    cache = root / ".cad"
    if clean(root) != current:
        raise ValueError(
            "HEAD changed during the update. Retry after reviewing local work."
        )
    if current == target:
        print("Already on this revision. Rechecking the installation.", flush=True)
        install(root, offline)
        return
    inspect_target(root, current)
    inspect_target(root, target)
    checkpoint = json.dumps(dict(before=current, after=target)).encode()
    with (cache / JOURNAL).open("xb") as f:
        f.write(checkpoint)
    try:
        rescue(cache)
        checkout(root, target)
        install(root, offline)
        if clean(root) != target:
            raise ValueError("HEAD changed during installation")
        replace_file(cache / PREVIOUS, checkpoint)
    except (
        OSError,
        ValueError,
        subprocess.CalledProcessError,
        KeyboardInterrupt,
    ) as exc:
        print(
            "Deployment failed. Restoring the previous commit using the local cache.",
            file=sys.stderr,
        )
        try:
            restore(root, True)
        except (OSError, ValueError, subprocess.CalledProcessError) as failure:
            raise ValueError(
                f"Recovery incomplete. Run the .cad recovery launcher after fixing the following problem. {failure}"
            ) from exc
        raise ValueError(
            f"Deployment failed. The preceding version was restored. {exc}"
        ) from exc
    (cache / JOURNAL).unlink()
    print("Verified deployment", target)


def register(sub):
    for name, help_text in (
        ("update", "install the newest numbered release"),
        ("rollback", "return to a checkpoint or older tag"),
        ("recover", "restore an interrupted deployment or previous checkpoint"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument(
            "--offline",
            action="store_true",
            help="use local tags, Python and cached packages only",
        )
        if name != "recover":
            p.add_argument("--to", metavar="TAG")
            p.add_argument(
                "--check",
                action="store_true",
                help="resolve the target without switching or installing",
            )


def run(args, root=None):
    root = Path.cwd() if root is None else Path(root)
    current = clean(root)
    if (root / ".cad" / JOURNAL).exists():
        if args.command != "recover":
            raise ValueError("There is an unfinished release. Use cad recover first.")
        return restore(root, args.offline)
    if args.command == "update" or getattr(args, "to", None):
        tag, target = target_tag(root, args.to, args.offline)
        here = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf8"))[
            "project"
        ]["version"]
        if args.command == "update":
            if version(tag) < version("v" + here):
                raise ValueError(
                    "This would downgrade the workshop. Use rollback --to explicitly."
                )
            git(root, "merge-base", "--is-ancestor", current, target)
        else:
            if version(tag) >= version("v" + here):
                raise ValueError("Choose an older release with rollback --to")
            git(root, "merge-base", "--is-ancestor", target, current)
    else:
        record = previous(root)
        if current != record["after"]:
            raise ValueError(
                "This checkpoint belongs to a different revision. Review HEAD first."
            )
        tag, target = "checkpoint", record["before"]
    inspect_target(root, target)
    print(f"{current[:12]} -> {tag} ({target[:12]})", flush=True)
    if not getattr(args, "check", False):
        switch(root, current, target, args.offline)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    register(parser.add_subparsers(dest="command", required=True))
    try:
        run(parser.parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Deployment error: {exc}")
