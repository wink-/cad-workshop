"""Pinned portable Windows Baku worker for the public fixture lab only."""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from integrations import lab_worker

from .. import core
from ..parts.catalog import require
from ..review.records import file_sha, regular
from . import campaign, handoff, motion, stock, telemetry

VERSION = "0.7.5-hiprt.3"
ARCHIVE = "cab2a285d7311628d898ea75e7bed99e0b9396785d1611ee7cd1ef92fff99a04"
TRACE = re.compile(rb"BAKU_HIPRT_DISPATCH\s+gfx[0-9a-z]+\s+[1-9][0-9]*\b")
SETTINGS = """
const s=C.scene;
return {camera:s.camera.name,samples:s.cycles.samples,seed:s.cycles.seed,
 adaptive:s.cycles.use_adaptive_sampling,denoise:s.cycles.use_denoising,
 bounces:s.cycles.max_bounces,threads:s.render.threads,
 size:[s.render.resolution_x,s.render.resolution_y],persistent:s.render.use_persistent_data};
"""


@contextmanager
def portable(archive):
    """Never select an installed launcher or trust its self-reported version."""
    require(file_sha(regular(archive)) == ARCHIVE, "Expected the pinned Windows portable ZIP.")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        # Use a private copy of the archive for both verification and extraction.
        local = root / "portable.zip"
        shutil.copyfile(archive, local)
        require(file_sha(local) == ARCHIVE, "Baku archive changed.")
        with zipfile.ZipFile(local) as kit:
            kit.extractall(root)

        def fingerprint():
            return {p.relative_to(root): file_sha(regular(p)) for p in root.rglob("*")
                    if p.is_file() and p != local}

        before = fingerprint()
        yield regular(root / "bin/ba.exe")
        require(before == fingerprint(), "Portable runtime changed.")


def environment(root, exe, rt):
    allowed = {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "NUMBER_OF_PROCESSORS",
               "PROCESSOR_ARCHITECTURE", "PATHEXT", "OS", "PROGRAMFILES", "COMMONPROGRAMFILES",
               "PROGRAMDATA", "PROGRAMFILES(X86)"}
    env = {k.upper(): v for k, v in os.environ.items() if k.upper() in allowed}
    system = Path(env["SYSTEMROOT"])
    for key, sub in {"HOME": "", "USERPROFILE": "", "APPDATA": "roam", "LOCALAPPDATA": "local",
                     "TEMP": "tmp", "TMP": "tmp", "BLENDER_USER_RESOURCES": "blender"}.items():
        path = root / "profile" / sub
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    runtime = str(root / "r")
    require(len(runtime) <= 55, "Choose a shorter temporary directory for Windows sockets.")
    return dict(env, BAKU_RUNTIME_DIR=runtime, BAKU_CONFIG=str(root / "config.json"),
                BAKU_HIPRT="1" if rt else "0", BAKU_HIPRT_TRACE="1",
                PATH=os.pathsep.join(map(str, (exe.parent, system / "System32", system))))


class Session(lab_worker.Baku):
    def __init__(self, proc):
        self.p = proc

    def rpc(self, method, params):
        timeout = threading.Timer(600, self.p.kill)
        timeout.start()
        try:
            return super().rpc(method, params)
        except (OSError, ValueError) as exc:
            raise ValueError("Baku request failed. Inspect the private worker logs.") from exc
        finally:
            timeout.cancel()

    def tool(self, tool, **kwargs):
        try:
            return super().tool(tool, **kwargs)
        except ValueError as exc:
            raise ValueError(f"Baku {tool} failed. Inspect the private worker logs.") from exc


@contextmanager
def session(exe, dest, rt=False):
    with TemporaryDirectory() as tmp, (dest / "worker.log").open("xb") as log:
        root = Path(tmp)
        env = environment(root, exe, rt)
        sid = "w" + uuid.uuid4().hex[:7]
        with subprocess.Popen(
            [exe, "mcp", "--session", sid], cwd=root, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf8", bufsize=1,
        ) as proc:
            app = Session(proc)
            try:
                app.initialize()
                require(app.version == "5.3.0", "Unexpected Baku engine version.")
                yield app, root
            finally:
                try:
                    if proc.poll() is None:
                        app.tool("session_shutdown")
                        proc.stdin.close()
                        proc.wait(timeout=15)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    for path in (root / "r/logs").glob("*.log"):
                        shutil.copyfile(regular(path), dest / path.name)
            require(proc.returncode == 0, "Windows Baku session failed.")


def author(exe, folder, scene, animation):
    with session(exe, folder) as (app, root):
        stage = root / "stage"
        stage.mkdir()
        handoff.stage_mesh(scene, stage, animation=animation)
        shutil.copyfile(stage / "plan.json", folder / "plan.json")
        spec = motion if animation else handoff
        app.tool("session_reset", width=spec.SIZE[0], height=spec.SIZE[1])
        driver = regular(core.ROOT / "integrations/baku_scene.js")
        result = app.tool("script_run", code=driver.read_text(encoding="utf8"), root=str(stage),
                          params={"animation": animation, "samples": spec.SAMPLES})
        require(result["result"]["camera"] == "Hero", "Failed to build reference scene.")
        blend = root / "source.blend"
        app.tool("session_save", path=str(blend))
        app.tool("session_open", path=str(blend))
        campaign.write(folder / "scene.json", app.call("inspect"))
        shutil.copyfile(regular(blend), folder / "source.blend")


def expected_settings(animation, denoise):
    spec = motion if animation else handoff
    return dict(camera="Hero", samples=spec.SAMPLES, size=spec.SIZE, adaptive=False, seed=18,
                bounces=4, threads=12 if animation else 4, denoise=denoise, persistent=animation)


def check_frame(frame, view, number, animation):
    spec = motion if animation else handoff
    require(frame["device"] == "HIP" and not frame.get("device_fallback_reason")
            and frame["warnings"] == [] and frame["engine"] == "CYCLES"
            and frame["file_format"] == "PNG" and frame["samples"] == spec.SAMPLES
            and [frame["width"], frame["height"]] == spec.SIZE
            and frame["camera"] == ("Detail" if view == "warm" else "Hero")
            and frame["frame"] == (number if animation else 1)
            and frame["stats"]["is_blank"] is False,
            "Invalid Baku HIP frame or fallback.")


def render(exe, folder, dest, digest, rt, animation, denoise):
    out = dest / "hip"
    out.mkdir()
    views = motion.VIEWS if animation else stock.VIEWS
    spans = {}
    start = time.perf_counter_ns()
    with session(exe, dest, rt) as (app, root):
        ready = time.perf_counter_ns()
        source = root / "source.blend"
        shutil.copyfile(regular(folder / "source.blend"), source)
        require(file_sha(source) == digest, "Changed Baku input.")
        app.tool("session_open", path=str(source))
        app.tool("config_set", cycles_device="HIP", apply_engine=False)
        gpu = app.tool("session_ping", init_gpu=True)["gpu"]
        pid = gpu["worker_pid"]
        require(type(pid) is int and pid > 0 and gpu["enabled"] and gpu["cycles_device"] == "HIP",
                "Baku HIP worker unavailable.")
        settings = app.script(
            ("C.scene.render.use_persistent_data=true;" if animation else "")
            + ("" if denoise else "C.scene.cycles.use_denoising=false;") + SETTINGS
        )
        require(settings == expected_settings(animation, denoise), "Changed Baku settings.")
        opened = time.perf_counter_ns()
        with telemetry.Monitor(pid) as monitor, (out / "frames.jsonl").open("x", encoding="utf8") as log:
            for number, view in enumerate(views, 1):
                if view == "warm":
                    require(app.call("camera", name="Detail") == "Detail", "Failed camera edit.")
                before = time.perf_counter_ns()
                if animation:
                    require(app.script(f"C.scene.frame_set({number});return C.scene.frame_current;")
                            == number, "Incorrect animation frame.")
                frame = app.tool(
                    "render_frame", path=str(out / (view + ".png")), preset="scene", device="GPU",
                    engine="CYCLES", file_format="PNG", samples=settings["samples"], attach="none",
                    **({"frame": number} if animation else {}),
                )
                end = time.perf_counter_ns()
                worker = app.tool("session_ping")["gpu"]["worker_pid"]
                frame.pop("path", None)
                log.write(json.dumps(dict(view=view, pid=worker, frame=frame), allow_nan=False) + "\n")
                log.flush()
                require(worker == pid, "Baku renderer changed during the trial.")
                check_frame(frame, view, number, animation)
                spans[view + "_render"] = (before, end)
                if animation and number % motion.FPS == 0:
                    print(f"Rendered {number}/{len(views)} frames", file=sys.stderr, flush=True)
        require(file_sha(regular(source)) == digest, "Baku modified the input scene.")
    logs = list(dest.glob("*.renderer-*.log"))
    require(len(logs) == 1, "Expected a single Baku renderer log.")
    shutil.copyfile(logs[0], out / "renderer.log")
    ms = {k: (b - a) / 1e6 for k, (a, b) in spans.items()}
    ms.update(startup=(ready - start) / 1e6, open=(opened - ready) / 1e6)
    campaign.write(out / "receipt.json", dict(
        version=app.version, settings=settings, pid=pid, rt=rt, source_sha256=digest, ms=ms,
        telemetry={k: monitor.summary(*v) for k, v in spans.items()},
    ))
