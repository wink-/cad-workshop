"""Optional independent STEP audit in FreeCAD's Python runtime."""

import csv
from math import dist, isclose
from pathlib import Path
import sys

import FreeCAD
import Part


def bounds(solid):
    bb = solid.BoundBox
    return (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)


def inspect(root, assembly, rows):
    model = Part.read(str(root / (assembly + ".step")))
    parts = model.Solids
    if not model.isValid() or len(rows) != len(parts):
        raise ValueError(f"Invalid {assembly} assembly or component count")
    boxes = list(map(bounds, parts))
    for i, (part, bb) in enumerate(zip(parts, boxes)):
        for j, row in enumerate(rows):
            expected = [
                float(row[f"{axis}_{end}_mm"])
                for end in ("min", "max")
                for axis in "xyz"
            ]
            if dist(bb, expected) < 0.001 and isclose(
                float(row["volume_m3"]), part.Volume / 1e9, abs_tol=0.00000501
            ):
                rows.pop(j)
                break
        else:
            raise ValueError(f"Unexpected {assembly} solid at {bb}")
        for j in range(i):
            other = boxes[j]
            if all(
                min(bb[k + 3], other[k + 3]) - max(bb[k], other[k]) > 0.0001
                for k in range(3)
            ):
                if part.common(parts[j]).Volume > 0.001:
                    raise ValueError(
                        f"Interference in {assembly} at solids {j + 1} and {i + 1}"
                    )
    print(
        f"{assembly}  |  {len(parts)} valid solids  |  positions and volumes match  |  no interference"
    )


def audit(folder):
    print("FreeCAD", ".".join(FreeCAD.Version()[:3]))
    with (folder / "components.csv").open(encoding="utf8", newline="") as f:
        rows = list(csv.DictReader(f))
    for job in ("building", "framing"):
        inspect(folder, job, [r for r in rows if r["assembly"] == job])


if "exchange" in globals():
    audit(Path(globals()["exchange"]))
elif __name__ == "__main__":
    if len(sys.argv) != 2:
        raise ValueError("Pass the revision directory printed by cad build.")
    audit(Path(sys.argv[1]))
