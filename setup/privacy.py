"""Lightweight checks for tracked/staged files, commit messages, and private local terms."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

BLOCKED_DIRS = {
    ".cad",
    ".git",
    ".venv",
    "__pycache__",
    "node_modules",
    "backups",
    "personal",
    "private",
    "references",
    "out",
    "local",
    "cad-workshop-personal",
}
BLOCKED_TOP = {"arsenal"}
BLOCKED_SUFFIXES = {
    ".sqlite",
    ".sqlite3",
    ".db",
    ".key",
    ".pem",
    ".p12",
    ".pfx",
    ".kdbx",
    ".log",
    ".bak",
    ".zip",
    ".bundle",
    ".fcstd",
    ".blend",
    ".3mf",
    ".stl",
    ".dxf",
    ".step",
    ".stp",
    ".ifc",
    ".dwg",
    ".pdf",
    ".gcode",
}

EMAIL = re.compile(r"[a-z0-9.+_%-]+@[a-z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)
RELAY = re.compile(
    r"(?:git@github\.com|[a-z0-9+._\[\]-]+@users\.noreply\.github\.com|noreply@(?:github|anthropic|openai)\.com|cursoragent@cursor\.com)",
    re.IGNORECASE,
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


def path_ok(path: str) -> bool:
    p = PurePosixPath(path)
    parts = [part.lower() for part in p.parts]
    if not parts:
        return False
    if parts[0] == "projects" and path != "projects/README.md":
        return False
    if parts[0] in BLOCKED_TOP:
        return False
    if any(part in BLOCKED_DIRS for part in parts):
        return False
    if any(
        part == ".env" or (part.startswith(".env.") and part != ".env.example")
        for part in parts
    ):
        return False
    suffix = p.suffix.lower()
    if suffix in BLOCKED_SUFFIXES or suffix.startswith((".sqlite", ".db-")):
        return False
    return True


def load_blocked_terms(repo_root=None) -> tuple[str, ...]:
    if repo_root is None:
        try:
            repo_root = Path(git("rev-parse", "--show-toplevel").decode("utf-8").strip())
        except subprocess.CalledProcessError:
            return ()
    term_file = Path(repo_root) / ".cad" / "blocked-terms.txt"
    if term_file.parent.is_symlink() or term_file.is_symlink() or not term_file.is_file():
        return ()
    lines = term_file.read_text(encoding="utf-8").splitlines()
    return tuple(
        stripped
        for line in lines
        if (stripped := line.strip()) and not stripped.startswith("#")
    )


def verify_text(value: bytes, *, extra_terms=()):
    if b"\0" in value or len(value) > LIMIT:
        raise ValueError("Binary or oversized file")
    text = value.decode("utf-8")
    if HOME.search(text) or KEY.search(text):
        raise ValueError("Machine path or possible credential")
    for match in EMAIL.finditer(text):
        if not RELAY.fullmatch(match[0]):
            raise ValueError("Personal email address")
    if extra_terms:
        lowered = text.lower()
        if any(term.lower() in lowered for term in extra_terms if term):
            raise ValueError("Blocked local term")


def entries(raw: bytes, staged: bool, *, extra_terms=()):
    for row in raw.split(b"\0"):
        if not row:
            continue
        meta, path = row.split(b"\t", 1)
        mode, second, third = meta.split()
        path = path.decode("utf-8")
        if (
            mode not in (b"100644", b"100755")
            or not path_ok(path)
            or (staged and third != b"0")
        ):
            raise ValueError(
                "Private, unresolved, linked or unexpected path in Git. Check git status locally."
            )
        verify_text(path.encode("utf-8"), extra_terms=extra_terms)
        yield (second if staged else third).decode(), path


def verify_objects(blobs: dict[str, str], *, extra_terms=()):
    with subprocess.Popen(
        ["git", "cat-file", "--batch"],
        env=os.environ.copy(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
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
                    verify_text(payload, extra_terms=extra_terms)
                except ValueError as exc:
                    raise ValueError(f"{exc} in {path}") from exc
        finally:
            proc.stdin.close()


def check(staged=False, message=None):
    extra_terms = load_blocked_terms()
    if message:
        verify_text(Path(message).read_bytes(), extra_terms=extra_terms)
        return
    raw = (
        git("ls-files", "--stage", "-z")
        if staged
        else git("ls-tree", "-r", "-z", "HEAD")
    )
    blobs = dict(entries(raw, staged, extra_terms=extra_terms))
    if not blobs:
        raise ValueError("No source files to check")
    verify_objects(blobs, extra_terms=extra_terms)
    print(
        f"Privacy checks passed for {len(blobs)} {'staged' if staged else 'tracked'} files."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true")
    parser.add_argument("--message", metavar="FILE")
    try:
        check(**vars(parser.parse_args()))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Privacy check failed. {exc}")
