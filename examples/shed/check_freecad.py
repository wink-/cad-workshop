"""Optional independent import check. Run with FreeCAD's Python modules available."""

import json
import sys
from pathlib import Path

import FreeCAD
import Part

if "exchange" not in globals() and len(sys.argv) != 2:
    raise ValueError("Pass the output directory printed by cad example.")
root = Path(globals()["exchange"] if "exchange" in globals() else sys.argv[1])
print("FreeCAD", ".".join(FreeCAD.Version()[:3]))
for name in ("baseline", "revision"):
    folder = root / name
    expected = json.loads((folder / "checks.json").read_text(encoding="utf8"))
    shape = Part.read(str(folder / "shell.step"))
    if not shape.isValid() or len(shape.Solids) != 1:
        raise ValueError("Invalid solid")
    # Slice across the front at a height of 1 m and 1 mm behind the front face.
    section = Part.makeLine(
        FreeCAD.Vector(-1, 1, 1000), FreeCAD.Vector(shape.BoundBox.XMax + 1, 1, 1000)
    ).common(shape)
    if len(section.Edges) != 2:
        raise ValueError("Expected two sections of front wall")
    gap = shape.BoundBox.XLength - section.Length
    if (
        abs(gap - expected["step_opening_mm"]) > 0.01
        or abs(shape.Volume - expected["step_volume_mm3"]) > 1
    ):
        raise ValueError("STEP measurements disagree")
    print(
        f"{name}  valid solid  |  opening {gap:.3f} mm  |  volume {shape.Volume:.3f} mm^3"
    )
