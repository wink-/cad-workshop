"""Run with FreeCADCmd. Read only trusted bridge code and a disposable revision copy."""

import json
import os
import runpy
from pathlib import Path


def check():
    root = Path(os.environ["CAD_BIM_CHECK"])
    tools = runpy.run_path(str(Path(__file__).with_name("bim.py")))
    report = tools["verify_freecad"](root / "revision", root / "saved.ifc")
    # FreeCADCmd may exit successfully even if a Python script failed.
    (root / "native.json").write_text(json.dumps(report), encoding="utf8")


check()
