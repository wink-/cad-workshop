"""Reviewable Linux release pin. Neither discovery nor upstream installers control it."""

import hashlib
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

from ..parts.catalog import require
from ..review.records import regular

REPO = "anomalyco/baku"
VERSION = "0.6.0"
URL = f"https://github.com/{REPO}/releases"
PACKAGE = f"baku-{VERSION}-linux-x64.tar.zst"
DIGEST = "22701950539b75bafec0cae99d4ede942c3465693bddd0935493ddf4956de2ff"
KEY = """-----BEGIN PUBLIC KEY-----
MCowBQYDK2VwAyEAAt8jJobLcHiZpA1WliDab0u/OZu5Zi4y8ojh+4AwpPs=
-----END PUBLIC KEY-----
"""
LENGTHS = {"SHA256SUMS": 440, "SHA256SUMS.sig": 64, PACKAGE: 335177203}


def check(kit):
    regular(kit, True)
    for name, n in LENGTHS.items():
        require(
            regular(kit / name).stat().st_size == n, "Wrong release size for " + name
        )
    with TemporaryDirectory() as tmp:
        key = Path(tmp) / "release.pub"
        key.write_text(KEY, encoding="ascii")
        sig = subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-verify",
                "-pubin",
                "-inkey",
                str(key),
                "-rawin",
                "-in",
                str(kit / "SHA256SUMS"),
                "-sigfile",
                str(kit / "SHA256SUMS.sig"),
            ],
            capture_output=True,
            check=False,
            timeout=15,
        )
        require(
            sig.returncode == 0, "Invalid Baku release signature or missing OpenSSL 3."
        )
    require(
        f"{DIGEST}  {PACKAGE}" in (kit / "SHA256SUMS").read_text("ascii").splitlines(),
        "Signed list does not match the pin.",
    )
    with (kit / PACKAGE).open("rb") as stream:
        require(
            hashlib.file_digest(stream, "sha256").hexdigest() == DIGEST,
            "Baku checksum mismatch.",
        )


def fetch(destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    require(
        not destination.exists() and not destination.is_symlink(),
        "Choose a new kit directory.",
    )
    with TemporaryDirectory(dir=destination.parent) as tmp:
        folder = Path(tmp) / "release"
        folder.mkdir()
        for name, n in LENGTHS.items():
            req = Request(
                f"{URL}/download/v{VERSION}/{name}",
                headers={"User-Agent": "CAD-Workshop-lab"},
            )
            with (
                urlopen(req, timeout=90) as response,
                (folder / name).open("xb") as out,
            ):
                require(
                    response.url.startswith("https://"),
                    "Expected a secure release download.",
                )
                while chunk := response.read(1024 * 1024):
                    require(out.tell() + len(chunk) <= n, "Oversize release download.")
                    out.write(chunk)
        check(folder)
        folder.rename(destination)


@contextmanager
def distribution(kit):
    # Copy into an owned temporary directory before checking to avoid swapping a
    # reviewed archive between signature verification and extraction.
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, n in LENGTHS.items():
            src = regular(kit / name)
            require(src.stat().st_size == n, "Unexpected package size for " + name)
            shutil.copyfile(src, root / name)
        check(root)
        dist = root / "dist"
        dist.mkdir()
        subprocess.run(
            [
                "tar",
                "--zstd",
                "--no-same-owner",
                "--no-same-permissions",
                "--strip-components=1",
                "-xf",
                str(root / PACKAGE),
                "-C",
                str(dist),
            ],
            check=True,
            timeout=150,
        )
        for p in dist.rglob("*"):
            if p.is_symlink():
                require(
                    p.resolve().is_relative_to(dist), "External link in distribution."
                )
        regular(dist / "bin/ba")
        regular(dist / "bin/ba-daemon")
        yield dist
