"""Linux namespace boundary shared by the lab and its WSL authoring worker.

The WSL host runs with system Python only. No Workshop install in WSL is needed.
"""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def isolated():
    env = ["bwrap", "--unshare-all", "--new-session", "--die-with-parent", "--clearenv"]
    env.extend(["--ro-bind", "/usr", "/usr"])
    for name in ("lib", "lib64", "bin"):
        env.extend(["--symlink", "usr/" + name, name])
    for item in ("/etc/ld.so.cache", "/etc/fonts", "/etc/alternatives"):
        if Path(item).exists():
            env.extend(["--ro-bind", item, item])
    env.extend(
        ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/dev/shm"]
    )
    return env


def unpack(package, digest, dist):
    # Check the private Linux copy against the *controller's* signed release pin.
    local = dist.parent / "kit.tar.zst"
    shutil.copyfile(package, local)
    h = hashlib.sha256()
    with local.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            h.update(chunk)
    if h.hexdigest() != digest:
        raise ValueError("Kit changed in transit")
    dist.mkdir()
    # Minimal Ubuntu ships the system libzstd via apt even without the zstd CLI.
    reader = ["zstd", "-dc"] if shutil.which("zstd") else ["/usr/lib/apt/apt-helper", "cat-file"]
    with subprocess.Popen([*reader, local], stdout=subprocess.PIPE) as z:
        subprocess.run(
            ["tar", "--no-same-owner", "--no-same-permissions", "--strip-components=1",
             "-xf", "-", "-C", dist], stdin=z.stdout, check=True, timeout=150,
        )
        z.stdout.close()
        if z.wait(timeout=15):
            raise ValueError("Decompression failed")
    for path in dist.rglob("*"):
        if path.is_symlink() and not path.resolve().is_relative_to(dist):
            raise ValueError("External kit link")


def authoring(root, animation=False):
    args = isolated()
    for src, dest in (("dist", "/baku"), ("input", "/input"), ("driver", "/driver")):
        args.extend(["--ro-bind", str(root / src), dest])
    for key, val in (("HOME", "/tmp"), ("LANG", "C.UTF-8"), ("BAKU_RUNTIME_DIR", "/tmp/ba"),
                     ("PATH", "/baku/bin:/usr/bin"), ("BAKU_GPU", "0")):
        args.extend(["--setenv", key, val])
    return args + ["--bind", str(root / "output"), "/work", "--chdir", "/work",
                   "/usr/bin/python3", "-I", "/driver/baku_driver.py"] + (
                       ["--animation"] if animation else [])


def run(package, digest, stage, animation=False):
    with TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        unpack(package, digest, root / "dist")
        driver = root / "driver"
        driver.mkdir()
        for name in ("lab_worker.py", "baku_driver.py", "baku_scene.js"):
            shutil.copyfile(Path(__file__).with_name(name), driver / name)
        (root / "input").mkdir()
        layout = stage / "plan.json"
        if layout.is_symlink() or layout.stat().st_size > 64_000:
            raise ValueError("Invalid scene plan")
        raw = layout.read_bytes()
        plan = json.loads(raw)
        count = plan["count"]
        if (plan["schema"] != 1 or plan["units"] != "m" or type(count) is not int
                or not 0 < count <= 256 or len(plan["assignments"]) != count
                or plan["fixture"] not in ("enclosure", "workbench", "shed", "garage")
                or bool(plan["controls"]) != animation):
            raise ValueError("Unexpected scene request")
        (root / "input" / "plan.json").write_bytes(raw)
        for i in range(count):
            name = f"{i}.json"
            if (stage / name).is_symlink() or not 0 < (stage / name).stat().st_size <= 16_000_000:
                raise ValueError("Invalid staged mesh")
            shutil.copyfile(stage / name, root / "input" / name)
        out = root / "output"
        out.mkdir()
        subprocess.run(authoring(root, animation), stdin=subprocess.DEVNULL, check=True, timeout=360)
        # Only transport regular, bounded files out of the now-dead namespace.
        for name, limit in (("receipt.json", 2000000), ("first.png", 2000000),
                            ("warm.png", 2000000), ("saved.blend", 80000000)):
            f = out / name
            if (f.is_symlink() or not f.is_file() or f.stat().st_nlink != 1
                    or not 0 < f.stat().st_size <= limit):
                raise ValueError("Invalid worker output")
            with f.open("rb") as src, (stage / name).open("xb") as dst:
                shutil.copyfileobj(src, dst)


if __name__ == "__main__":
    run(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4:] == ["--animation"])
