"""Run only inside the isolated Linux lab. The agent cannot submit arbitrary code."""

import hashlib
import json
import runpy
import subprocess
import sys
from pathlib import Path


def main():
    driver = runpy.run_path("/driver/lab_worker.py", init_globals={"DEVICE": "CPU"})
    app = driver["Baku"]()
    receipt = {
        "cli": subprocess.check_output(["ba", "--version"], text=True).strip(),
        "version": app.version,
    }
    try:
        animation = sys.argv[1:] == ["--animation"]
        width, height = (1280, 720) if animation else (1920, 1080)
        app.tool("session_reset", width=width, height=height)
        app.tool(
            "script_run",
            code=Path("/driver/baku_scene.js").read_text(),
            root="/input",
            params={"samples": 24 if animation else 64, "animation": animation},
        )
        app.call("save")
        receipt["sha256"] = hashlib.sha256(Path("saved.blend").read_bytes()).hexdigest()
        app.call("reopen")
        receipt["scene"] = app.call("inspect")
        for view, camera, number in (("first", "Hero", 1), ("warm", "Detail", 82)):
            if animation:
                app.script(f"C.scene.frame_set({number});return C.scene.frame_current;")
            else:
                app.call("camera", name=camera)
            frame = app.tool(
                "render_frame", path=f"/work/{view}.png", engine="CYCLES",
                device="CPU", width=640, height=360, percentage=100, file_format="PNG",
                samples=24, **({"frame": number} if animation else {}),
            )
            receipt[view] = {k: frame.get(k) for k in ("device", "samples", "render_ms", "warnings")}
    finally:
        app.close()
    Path("receipt.json").write_text(json.dumps(receipt, allow_nan=False))


if __name__ == "__main__":
    main()
