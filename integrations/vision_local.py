"""Reproduce the isolated CPU-only public drawing trials on Ubuntu x86-64.

Offline only. Pass a directory with the three pinned artifacts, the public
pack directory and an unused destination (all outside the workshop). Each
invocation is a distinct campaign. Preserve the original results separately.
"""

import argparse
import hashlib
import json
import re
import subprocess
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

MODEL = "Qwen3VL-4B-Instruct-Q4_K_M.gguf"
PROJECTOR = "mmproj-Qwen3VL-4B-Instruct-F16.gguf"
ARCHIVE = "llama-b12977-bin-ubuntu-x64.tar.gz"
PINS = {
    MODEL: "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a",
    PROJECTOR: "256f3a43bd4205ffef48d6b92715e1e70b5b0e9aef06522584967513a9985331",
    ARCHIVE: "59087e9af2e630a53bc41949c297b69a34d8c2b5aa6b60e1aa1fe11804d0a76b",
}
# drawing.png, prompt.txt in fixed order. No reference answers.
PACK = {
    "plate-a": (
        "5a8a2d309e365723533d61690ad04ca9044d9099c7413c51962997f7bfc24c16",
        "45389ecb82cc10040e5ebd35d6cd2d229ed9155738ba87fdbe0b5e4adc12895a",
    ),
    "plate-b": (
        "83eb380caaf6b1cbbbc062c7420996dbd3f83b7e392afb798cd7b4697aea15be",
        "0d46e0a64b2537f8132545e0d0a008de2c35dc930eaca2e555bd84fd7ff60c64",
    ),
    "plate-c": (
        "04c779854faae4277a2271b05043176a29a0841b944324e6d76d6d9c791661d2",
        "d6bf0c985e142b94b48744070f4a77ae2e10cd13176ed2478bf6317294b3841f",
    ),
}
EXE = "/runtime/llama-mtmd-cli"
FLAGS = [
    "-m",
    "/model.gguf",
    "--mmproj",
    "/projector.gguf",
    "--offline",
    "--no-mmproj-offload",
    "--gpu-layers",
    "0",
    "--threads",
    "8",
    "--threads-batch",
    "8",
    "--ctx-size",
    "8192",
    "--predict",
    "2048",
    "--seed",
    "19",
    "--temp",
    "0",
    "--perf",
    "--no-warmup",
    "--no-escape",
    "--jinja",
    "--log-colors",
    "off",
    "--image",
    "/drawing.png",
    "--file",
    "/prompt.txt",
]
SYSTEM_LIBS = (
    "ld-linux-x86-64.so.2",
    "libc.so.6",
    "libcrypto.so.3",
    "libgcc_s.so.1",
    "libgomp.so.1",
    "libm.so.6",
    "libssl.so.3",
    "libstdc++.so.6",
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2, allow_nan=False)
        file.write("\n")


def sandbox(runtime):
    command = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--new-session",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--hostname",
        "drawing-trial",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "LD_LIBRARY_PATH",
        "/runtime",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--chdir",
        "/tmp",
        "--ro-bind",
        str(runtime),
        "/runtime",
        "--ro-bind",
        "/lib64/ld-linux-x86-64.so.2",
        "/lib64/ld-linux-x86-64.so.2",
    ]
    for lib in SYSTEM_LIBS:
        path = "/lib/x86_64-linux-gnu/" + lib
        command.extend(["--ro-bind", path, path])
    return command


def snapshot(stdout):
    """Read only a guest process writing to this attempt's exact output file."""
    pids = subprocess.run(
        ["/usr/bin/pgrep", "-x", "llama-mtmd-cli"],
        stdin=subprocess.DEVNULL,
        env={},
        timeout=2,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout.split()
    for pid in pids:
        proc = Path("/proc", pid)
        try:
            if (proc / "fd/1").readlink() != stdout:
                continue
            status = dict(
                line.split(":", 1)
                for line in (proc / "status").read_text().splitlines()
            )
            if "VmHWM" in status:
                return int(status["VmHWM"].split()[0])
        except (OSError, ValueError):
            continue
    return None


def run_once(command, stdout, stderr):
    began = datetime.now(timezone.utc).isoformat()
    start = time.perf_counter()
    timed_out = False
    samples = 0
    peak = None
    with stdout.open("xb") as out, stderr.open("xb") as err:
        with subprocess.Popen(
            command, env={}, stdin=subprocess.DEVNULL, stdout=out, stderr=err
        ) as p:
            while p.poll() is None:
                if time.perf_counter() - start >= 300:
                    timed_out = True
                    p.kill()
                    p.wait()
                    break
                high_water = snapshot(stdout)
                if high_water:
                    samples += 1
                    peak = max(peak or 0, high_water)
                try:
                    p.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    pass
    seconds = time.perf_counter() - start
    log = stderr.read_text(encoding="utf-8", errors="replace")
    prompt = re.search(r"prompt eval time\s*=.*?/\s*(\d+)\s+tokens", log)
    decoding = re.search(r":\s+eval time\s*=.*?/\s*(\d+)\s+runs", log)
    return {
        "started_utc": began,
        "elapsed_seconds": round(seconds, 6),
        "exit_code": p.returncode,
        "timeout": timed_out,
        "cost_usd": None,
        "observed_peak_rss_kib": peak,
        "samples": samples,
        "stdout_sha256": digest(stdout),
        "stderr_sha256": digest(stderr),
        "prompt_eval_tokens": int(prompt[1]) if prompt else None,
        "decode_runs": int(decoding[1]) if decoding else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", type=Path)
    parser.add_argument("pack", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="verify the pins and run only the isolated version check",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    for path in (args.artifacts, args.pack, args.evidence):
        if path.resolve().is_relative_to(root) or any(
            p.is_symlink() for p in (path, *path.parents)
        ):
            raise ValueError(
                "Choose private, unlinked directories outside the checkout."
            )
    cache = args.artifacts.resolve(strict=True)
    out = args.evidence.resolve()
    out.mkdir(mode=0o700, exist_ok=False)
    for file, expected in PINS.items():
        item = cache / file
        if not item.is_file() or item.is_symlink() or digest(item) != expected:
            raise ValueError("Artifact pin mismatch.")
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        temp = Path(tmp)
        with tarfile.open(cache / ARCHIVE) as tar:
            for member in tar.getmembers():
                name = member.name
                if (
                    name.startswith(
                        (
                            "llama-b12977/llama-mtmd-cli",
                            "llama-b12977/libggml",
                            "llama-b12977/libllama.",
                            "llama-b12977/libllama-common.",
                            "llama-b12977/libmtmd.",
                        )
                    )
                    and "rpc" not in name
                ):
                    tar.extract(member, temp, filter="data")
        runtime = temp / "llama-b12977"
        for case, expected in PACK.items():
            dest = temp / case
            dest.mkdir()
            for name, pin in zip(("drawing.png", "prompt.txt"), expected):
                source = args.pack / case / name
                with source.open("rb") as reader:
                    payload = reader.read(256 * 1024 + 1)
                if hashlib.sha256(payload).hexdigest() != pin:
                    raise ValueError("Synthetic input pin mismatch.")
                (dest / name).write_bytes(payload)
        base = sandbox(runtime)
        version = subprocess.run(
            base + [EXE, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env={},
            timeout=15,
            check=True,
        ).stdout.decode()
        if "build 12977, commit 1579b0254" not in version:
            raise ValueError("Unexpected packaged executable.")
        write(
            out / "pins.json",
            {
                "runtime": version,
                "runtime_commit": "1579b02545274244eb159d204218d8dfab37baf0",
                "runtime_url": "https://github.com/ggml-org/llama.cpp/releases/download/b12977/"
                + ARCHIVE,
                "executable_sha256": digest(runtime / "llama-mtmd-cli"),
                "model_repo": "https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF",
                "model_revision": "1cd86afb9a95c410a6038ab3b40d8b578c892266",
                "artifact_sha256": PINS,
                "drawing_prompt_sha256": PACK,
                "flags": FLAGS,
                "timeout_seconds": 300,
                "threads": 8,
                "device": "CPU",
                "runner_sha256": digest(Path(__file__)),
                "bwrap_version": subprocess.check_output(
                    ["/usr/bin/bwrap", "--version"], env={}
                )
                .decode()
                .strip(),
                "timing": "wall time around bwrap startup to exit, model VmHWM from /proc sampled about every 100 ms",
                "tokens": "llama_perf_context_print prompt eval tokens and eval runs, not billed tokens",
            },
        )
        if args.check_only:
            print("Pins and isolated runtime version verified. No inference requested.")
            return
        for case in PACK:
            print(case, "starting", flush=True)
            cmd = base + [
                "--ro-bind",
                str(cache / MODEL),
                "/model.gguf",
                "--ro-bind",
                str(cache / PROJECTOR),
                "/projector.gguf",
                "--ro-bind",
                str(temp / case / "drawing.png"),
                "/drawing.png",
                "--ro-bind",
                str(temp / case / "prompt.txt"),
                "/prompt.txt",
                EXE,
                *FLAGS,
            ]
            result = run_once(cmd, out / (case + ".txt"), out / (case + ".stderr.txt"))
            write(out / (case + ".json"), result)
            print(
                case,
                "exit",
                result["exit_code"],
                "elapsed",
                result["elapsed_seconds"],
                flush=True,
            )


if __name__ == "__main__":
    main()
