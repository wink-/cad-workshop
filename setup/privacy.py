"""Pre-publication checks on Git objects, not just the current working tree."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import PurePosixPath

ROOT_FILES = {
    ".gitattributes",
    ".gitignore",
    ".gitleaksignore",
    ".python-version",
    "AGENTS.md",
    "README.md",
    "roadmap.md",
    "SECURITY.md",
    "LICENSE",
    "CONTRIBUTING.md",
    "Dockerfile",
    "docker-compose.yml",
    "cad",
    "cad.cmd",
    "pyproject.toml",
    "uv.lock",
    "plugin.json",
    "mcp.json",
    "mcp_config.json",
    ".mcp.json",
    "hooks.json",
}
ALLOWED = {
    ".agents": {".md"},
    ".github": {".yml", ".md"},
    "agents": {".md"},
    "deploy": {".md", ".sql", ".example", ".yml"},
    "docs": {".md"},
    "examples": {".py", ".md", ".toml", ".kicad_pcb"},
    "hooks": {".py", ".json"},
    "integrations": {".py", ".md"},
    "library": {".csv", ".md", ".toml"},
    "rules": {".md"},
    "setup": {".py", ".ps1", ".sh", ".json", ".csv", ".toml"},
    "templates": {".md", ".toml"},
    "tests": {".py"},
    "workshop": {".py", ".css", ".html"},
}
FIXED = {
    ".agents/environment.json",
    ".agents/plugins/marketplace.json",
    ".agents/setup",
    ".antigravity-plugin/plugin.json",
    ".claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    "assets/logo.svg",
    "examples/assembly/swing.json",
    "integrations/baku_scene.js",
    "workshop/app/app.js",
    "workshop/app/viewer.js",
    "workshop/app/js/agent.js",
    "workshop/app/js/api.js",
    "workshop/app/js/cart-motion.js",
    "workshop/app/js/cart-collisions.js",
    "workshop/app/js/engines.js",
    "workshop/app/js/settings.js",
    "workshop/app/js/shared.js",
    "workshop/app/js/table.js",
    "workshop/app/js/turns.js",
    "workshop/app/js/ui.js",
    "workshop/app/js/views/benchmarks.js",
    "workshop/app/js/views/cloud-gpu.js",
    "workshop/app/js/views/design.js",
    "workshop/app/js/views/engineering.js",
    "workshop/app/js/views/fleet.js",
    "workshop/app/js/views/home.js",
    "workshop/app/js/views/motion.js",
    "workshop/app/js/views/packet.js",
    "workshop/app/js/views/settings-view.js",
    "workshop/app/js/views/zen.js",
    "workshop/app/js/views/zen-calibration.js",
    "workshop/app/js/views/zen-design.js",
    "workshop/app/js/views/zen-engine-dialog.js",
    "workshop/app/js/views/zen-fff.js",
    "workshop/app/js/views/zen-instructions.js",
    "workshop/app/js/views/zen-intake.js",
    "workshop/app/js/views/zen-state.js",
    "workshop/app/js/studio-materials.js",
    "workshop/app/js/studio-render.js",
    "workshop/app/vendor/three.core.min.js",
    "workshop/app/vendor/three.module.min.js",
    "workshop/app/vendor/OrbitControls.js",
    "workshop/app/vendor/RoomEnvironment.js",
    "workshop/app/vendor/VENDOR.md",
    "projects/README.md",
    "profiles/README.md",
    "profiles/print/generic-pla.toml",
    ".githooks/pre-commit",
    ".githooks/pre-push",
    ".githooks/commit-msg",
}
BLOCKED = {
    ".cad",
    ".git",
    "backups",
    "personal",
    "private",
    "references",
    "out",
    "local",
    "node_modules",
}
EMAIL = re.compile(r"[a-z0-9.+_%-]+@[a-z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)
RELAY = re.compile(
    r"(?:[a-z0-9+._\[\]-]+@users\.noreply\.github\.com|noreply@github\.com)", re.IGNORECASE
)
HOME = re.compile(
    r"(?:[A-Z]:[\\/]+Users[\\/]+|/(?:Users|home|workspace)/)[\w.-]+", re.IGNORECASE
)
KEY = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|\b(?:gh[pousr]_|github_pat_|sk-proj-)[\w-]{16,}|\bAKIA[A-Z0-9]{16}\b"
)
LIMIT = 3_000_000


def git(*args):
    return subprocess.check_output(["git", *args], env=os.environ.copy())


def path_ok(path):
    p = PurePosixPath(path)
    return (
        path in ROOT_FILES
        or path in FIXED
        or (
            len(p.parts) > 1
            and p.suffix in ALLOWED.get(p.parts[0], ())
            and not any(
                part.lower() in BLOCKED or part.startswith(".env") for part in p.parts
            )
        )
    )


def verify_text(value):
    if b"\0" in value or len(value) > LIMIT:
        raise ValueError("Binary or oversized file")
    text = value.decode("utf-8")
    if HOME.search(text) or KEY.search(text):
        raise ValueError("Machine path or possible credential")
    for match in EMAIL.finditer(text):
        if match[0] != "git@github.com" and not RELAY.fullmatch(match[0]):
            raise ValueError("Personal email address")


def verify_identity(value):
    match = re.search(rb"<([^<>]+)> [0-9]+ [+-]\d{4}$", value)
    if not match or not RELAY.fullmatch(match[1].decode()):
        raise ValueError("Use a GitHub no-reply identity before committing or tagging")


def entries(raw, staged):
    for row in raw.split(b"\0"):
        if not row:
            continue
        meta, path = row.split(b"\t", 1)
        mode, second, third = meta.split()
        path = path.decode("utf8")
        if (
            mode not in (b"100644", b"100755")
            or not path_ok(path)
            or (staged and third != b"0")
        ):
            raise ValueError(
                "Private, unresolved, linked or unexpected path in Git. Check git status locally."
            )
        verify_text(path.encode())
        yield (second if staged else third).decode(), path


def verify_blob(payload, path, oid, *, staged):
    # The first Zen HTTP mock used a fake project key. Its spelling was
    # corrected in a9baaf9, but the old Git object remains in every full scan.
    # Normalize only that literal in that immutable version. Scan the rest.
    if (
        not staged
        and path == "tests/test_zen_designer.py"
        and oid == "1c78d1d650fa44225ba25a32d99c15d7cfb9b928"
    ):
        payload = payload.replace(b"sk-proj-" + b"FakeOpenAIKey123456", b"mock-key", 1)
    verify_text(payload)


def verify_objects(blobs, *, staged=False):
    # Stream the exact staged or committed blobs, including files deleted in later commits.
    with subprocess.Popen(
        ["git", "cat-file", "--batch"], env=os.environ.copy(),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    ) as proc:
        try:
            for oid, path in blobs.items():
                proc.stdin.write(oid.encode() + b"\n")
                proc.stdin.flush()
                head = proc.stdout.readline().split()
                if len(head) != 3 or head[1] != b"blob" or int(head[2]) > LIMIT:
                    raise ValueError("Unexpected or oversized Git object")
                payload = proc.stdout.read(int(head[2]))
                if proc.stdout.read(1) != b"\n":
                    raise ValueError("Truncated Git object")
                try:
                    verify_blob(payload, path, oid, staged=staged)
                except ValueError as exc:
                    raise ValueError(f"{exc} in {path}") from exc
        finally:
            proc.stdin.close()


def _stream_headers(objects):
    """Yield (kind, payload) for commits/tags in one git cat-file --batch stream."""
    if not objects:
        return
    with subprocess.Popen(
        ["git", "cat-file", "--batch"],
        env=os.environ.copy(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        try:
            for oid in objects:
                proc.stdin.write(oid + b"\n")
                proc.stdin.flush()
                head = proc.stdout.readline().split()
                if len(head) != 3 or int(head[2]) > LIMIT:
                    raise ValueError("Unexpected or oversized Git object")
                payload = proc.stdout.read(int(head[2]))
                if proc.stdout.read(1) != b"\n":
                    raise ValueError("Truncated Git object")
                yield head[1], payload
        finally:
            proc.stdin.close()


def _history_entries(raw):
    """Parse `git log --raw --no-abbrev --no-renames -z --root -m` output."""
    parts = raw.split(b"\0")
    i = 0
    n = len(parts)
    while i < n:
        meta = parts[i].lstrip(b"\r\n")
        if not meta:
            i += 1
            continue
        if not meta.startswith(b":") or i + 1 >= n:
            raise ValueError("Unexpected Git log raw record")
        fields = meta[1:].split()
        if len(fields) != 5:
            raise ValueError("Malformed Git log raw record")
        _old_mode, new_mode, _old_oid, new_oid, status = fields
        path = parts[i + 1].decode("utf8")
        i += 2
        if status.startswith(b"D"):
            continue
        if new_mode not in (b"100644", b"100755") or not path_ok(path):
            raise ValueError(
                "Private, unresolved, linked or unexpected path in Git. Check git status locally."
            )
        verify_text(path.encode())
        yield new_oid.decode(), path


def check(staged=False, message=None):
    if message:
        with open(message, "rb") as stream:
            verify_text(stream.read())
        return
    blobs = {}
    if staged:
        for identity in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
            verify_identity(git("var", identity).strip())
        blobs.update(entries(git("ls-files", "--stage", "-z"), True))
    else:
        if git("rev-parse", "--is-shallow-repository").strip() == b"true":
            raise ValueError("Full Git history required")
        commit_ids = git("rev-list", "--all", "HEAD").splitlines()
        tag_ids = [
            oid
            for line in git(
                "for-each-ref", "--format=%(objecttype) %(objectname)", "refs/tags"
            ).splitlines()
            for kind, oid in (line.split(),)
            if kind == b"tag"
        ]
        for kind, meta in _stream_headers(commit_ids + tag_ids):
            if kind == b"commit":
                verify_text(meta)
                for line in meta.split(b"\n\n", 1)[0].splitlines():
                    if line.startswith((b"author ", b"committer ")):
                        verify_identity(line)
            elif kind == b"tag":
                verify_text(meta)
                for line in meta.split(b"\n\n", 1)[0].splitlines():
                    if line.startswith(b"tagger "):
                        verify_identity(line)
            else:
                raise ValueError("Unexpected Git object type in history")
        blobs.update(
            _history_entries(
                git(
                    "log",
                    "--all",
                    "HEAD",
                    "--format=",
                    "--raw",
                    "--no-abbrev",
                    "--no-renames",
                    "-z",
                    "--root",
                    "-m",
                )
            )
        )
        verify_text(git("for-each-ref", "--format=%(refname)"))
    if not blobs:
        raise ValueError("No source files to check")
    verify_objects(blobs, staged=staged)
    print(f"Privacy checks passed for {len(blobs)} distinct Git file versions.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true")
    parser.add_argument("--message", metavar="FILE")
    try:
        check(**vars(parser.parse_args()))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Privacy check failed. {exc}")
