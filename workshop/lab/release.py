"""Reviewable Linux release pin. Neither discovery nor upstream installers control it."""

import hashlib
import shutil
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Pin:
    version: str
    digest: str
    size: int

    @property
    def package(self):
        return f"baku-{self.version}-linux-x64.tar.zst"

    @property
    def lengths(self):
        return {"SHA256SUMS": 440, "SHA256SUMS.sig": 64, self.package: self.size}


BENCH = Pin(VERSION, DIGEST, 335177203)
LENGTHS = BENCH.lengths
# Separate from the frozen comparison protocol. Same Ed25519 trust anchor.
HANDOFF = Pin(
    "0.7.5",
    "6fb277ebde27c2454645a63e68ce93a7a7e7de82766e4c98cf35bc5a19a32ac5",
    342579648,
)


def check(kit, pin=BENCH):
    regular(kit, True)
    for name, n in pin.lengths.items():
        require(
            regular(kit / name).stat().st_size == n, "Wrong release size for " + name
        )
    with TemporaryDirectory() as tmp:
        key = Path(tmp) / "release.pub"
        key.write_text(KEY, encoding="ascii")
        openssl = shutil.which("openssl")
        if not openssl and (git := shutil.which("git.exe")):
            bundled = Path(git).resolve().parents[1] / "usr" / "bin" / "openssl.exe"
            if bundled.is_file():
                openssl = str(bundled)
        require(openssl, "OpenSSL 3 is required for release verification.")
        sig = subprocess.run(
            [
                openssl,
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
        f"{pin.digest}  {pin.package}" in (kit / "SHA256SUMS").read_text("ascii").splitlines(),
        "Signed list does not match the pin.",
    )
    with (kit / pin.package).open("rb") as stream:
        require(
            hashlib.file_digest(stream, "sha256").hexdigest() == pin.digest,
            "Baku checksum mismatch.",
        )


def fetch(destination, pin=BENCH):
    destination.parent.mkdir(parents=True, exist_ok=True)
    require(
        not destination.exists() and not destination.is_symlink(),
        "Choose a new kit directory.",
    )
    with TemporaryDirectory(dir=destination.parent) as tmp:
        folder = Path(tmp) / "release"
        folder.mkdir()
        for name, n in pin.lengths.items():
            req = Request(
                f"{URL}/download/v{pin.version}/{name}",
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
        check(folder, pin)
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
