"""Isolated driver for the persistent Blender bridge and Baku's stdio MCP."""

import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

INSPECT = """
const objects={};
C.view_layer.update();
const sceneObjects=Array.from(C.scene.objects);
for(const ob of sceneObjects.slice(start,start+32)){
 if(ob.type!=="MESH" || ob.name==="Backdrop")continue;
 const corners=Array.from(ob.bound_box);
 const bounds=[];
 for(const fn of [Math.min,Math.max])for(let i=0;i<3;i++)bounds.push(1000*fn(...corners.map(v=>v[i])));
 objects[ob.name]={material:ob.active_material.name,vertices:ob.data.vertices.length,
  faces:ob.data.polygons.length,bounds,transform:Array.from(ob.matrix_world,r=>Array.from(r))};
}
return {count:sceneObjects.length,objects,camera:C.scene.camera.name,units:C.scene.unit_settings.system};
"""


def process(*args):
    return subprocess.Popen(
        args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
    )


class Blender:
    def __init__(self):
        self.p = process(
            "blender",
            "-b",
            "-t",
            "4",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            "/driver/lab_blender.py",
            "--",
            "trial",
        )
        self.version = self.receive()

    def receive(self):
        for line in self.p.stdout:
            if line.startswith("LAB-REPLY "):
                return json.loads(line[10:])
            if (
                "error" in line.lower()
                or "fallback" in line.lower()
                or "failed" in line.lower()
            ):
                print(line[:250], file=sys.stderr)
        raise ValueError("Blender bridge exited before replying")

    def call(self, op, **kwargs):
        self.p.stdin.write(json.dumps(dict(op=op, **kwargs)) + "\n")
        self.p.stdin.flush()
        return self.receive()

    def close(self):
        self.p.stdin.close()
        self.p.stdout.read()
        if self.p.wait() != 0:
            raise ValueError("Blender did not shut down cleanly")


class Baku:
    def __init__(self):
        self.p = process("ba", "mcp", "--session", "workshop")
        self.initialize()

    def initialize(self):
        self.idx = 0
        self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "cad-workshop", "version": "18"},
            },
        )
        self.p.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        self.p.stdin.flush()
        self.version = self.tool("session_ping")["blender_version"]

    def rpc(self, method, params):
        self.idx += 1
        self.p.stdin.write(
            json.dumps(
                {"jsonrpc": "2.0", "method": method, "params": params, "id": self.idx}
            )
            + "\n"
        )
        self.p.stdin.flush()
        while True:
            line = self.p.stdout.readline(16 * 1024 * 1024)
            if not line:
                raise ValueError("Baku stopped responding")
            reply = json.loads(line)
            if "id" not in reply:
                continue
            if reply["id"] != self.idx or "error" in reply:
                raise ValueError(str(reply)[:260])
            return reply["result"]

    def tool(self, tool, **kwargs):
        out = self.rpc("tools/call", {"name": tool, "arguments": kwargs})
        if out.get("isError"):
            raise ValueError(tool + " " + str(out["content"])[:420])
        return out["structuredContent"]

    def script(self, code):
        response = self.tool("script_run", code=code)
        if response.get("truncated") or response.get("result") is None:
            raise ValueError("MCP returned an incomplete inspection")
        return response["result"]

    def call(self, op, **kwargs):
        if op in ("open", "reopen"):
            self.tool(
                "session_open",
                path="/input/source.blend" if op == "open" else "/work/saved.blend",
            )
            if DEVICE != "CPU":
                self.tool("config_set", cycles_device=DEVICE, apply_engine=False)
                ping = self.tool("session_ping", init_gpu=True)
                if ping["gpu"]["cycles_device"] != DEVICE:
                    raise ValueError("Backend unavailable")
            return True
        if op == "inspect":
            # The MCP transport can truncate a large structured result.
            result = self.script("const start=0;" + INSPECT)
            for i in range(32, result.pop("count"), 32):
                page = self.script(f"const start={i};" + INSPECT)
                result["objects"].update(page["objects"])
            return result
        if op == "current":
            return self.script("return C.scene.camera.name;")
        if op == "save":
            self.tool("session_save", path="/work/saved.blend")
            return True
        if op == "camera":
            return self.script(
                "C.scene.camera=D.objects.get("
                + json.dumps(kwargs["name"])
                + ");return C.scene.camera.name;"
            )
        if op == "render":
            out = self.tool(
                "render_frame",
                device="CPU" if DEVICE == "CPU" else "GPU",
                path=kwargs["path"],
                preset="scene",
                engine="CYCLES",
                file_format="PNG",
                samples=JOB["samples"],
            )
            return {
                "device": out.get("device"),
                "samples": out.get("samples"),
                "warnings": out.get("warnings", [])[:3],
            }
        if op == "snapshot":
            return self.tool("snapshot_save", name="approved")["name"]
        if op == "restore":
            return self.tool("snapshot_restore", name="approved")["name"]
        raise ValueError("Unknown operation")

    def close(self):
        self.tool("session_shutdown")
        self.p.stdin.close()
        self.p.stdout.read()
        if self.p.wait() != 0:
            raise ValueError("Baku did not shut down cleanly")


def monitor(stop, data):
    # Only the processes in this trial's PID namespace are visible.
    while not stop.wait(0.05):
        rss = 0
        for path in Path("/proc").glob("[0-9]*/status"):
            try:
                match = re.search(r"VmRSS:\s+(\d+)", path.read_text())
                if match:
                    rss += int(match[1])
            except OSError:
                pass
        data["peak_rss_kib"] = max(data["peak_rss_kib"], rss)


def utilization(stop, data):
    # Require a dedicated GPU. Record actual activity during each render.
    while not stop.wait(0.10):
        step = data.get("step")
        if step not in ("first_render", "warm_render"):
            continue
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        if result.returncode == 0 and data.get("step") == step:
            busy, used = map(int, result.stdout.strip().split(","))
            record = data.setdefault("telemetry", {}).setdefault(
                step, {"busy_pct": 0, "used_mib": 0, "samples": 0}
            )
            record.update(
                busy_pct=max(busy, record["busy_pct"]),
                used_mib=max(used, record["used_mib"]),
                samples=record["samples"] + 1,
            )


def sequence(app, data, measure, which, output="/work", inject_failure=False):
    """One camera edit, save, warm render and recovery in both lab protocols."""
    data["version"] = app.version

    def call(key, op=None, **params):
        return measure(key, app.call, op or key, **params)

    call("open")
    data["first"] = call("first_render", "render", path=output + "/first.png")
    data["edit"] = call("edit", "camera", name="Detail")
    call("save")
    data["warm"] = call("warm_render", "render", path=output + "/warm.png")
    if which == "baku":
        call("snapshot")
    data["changed"] = call("disturb", "camera", name="Hero")
    if inject_failure:
        data["rejected"] = call("invalid_camera")
    call("restore")
    data["recovered"] = call("recovered", "current")
    call("reopen")
    data["scene"] = call("inspect")
    measure("shutdown", app.close)


def run(which):
    timings = {}
    data = {"engine": which, "ms": timings, "peak_rss_kib": 0, "status": "failed"}
    stop = threading.Event()
    watcher = threading.Thread(target=monitor, args=(stop, data), daemon=True)
    watcher.start()
    if DEVICE != "CPU":
        gpu = threading.Thread(target=utilization, args=(stop, data), daemon=True)
        gpu.start()

    def measure(label, func, *args, **kwargs):
        data["step"] = label
        start = time.monotonic()
        try:
            return func(*args, **kwargs)
        finally:
            timings[label] = round(1000 * (time.monotonic() - start), 3)

    try:
        app = measure("startup", Baku if which == "baku" else Blender)
        sequence(app, data, measure, which)
        if which == "baku":
            data["cli"] = subprocess.check_output(
                ["ba", "--version"], text=True
            ).strip()
        data["status"] = "complete"
    except Exception as exc:
        data["error"] = f"{type(exc).__name__} {exc}"[:500]
        raise
    finally:
        stop.set()
        watcher.join()
        if DEVICE != "CPU":
            gpu.join()
        Path("/work/receipt.json").write_text(json.dumps(data, allow_nan=False))


if __name__ == "__main__":
    import resource

    JOB = json.loads(Path("/input/job.json").read_bytes())
    DEVICE = JOB["device"]
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    run(sys.argv[1])
