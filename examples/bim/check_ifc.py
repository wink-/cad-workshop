# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["ifcopenshell==0.9.0.post1", "pytest==9.2.0"]
# ///
"""Independent IFC4 read-back for a local CAD Workshop export directory."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import ifcopenshell
import ifcopenshell.validate as validator
from ifcopenshell import geom
from ifcopenshell.util import element, shape, unit


def check(ok, message):
    if not ok:
        raise ValueError(message)


def verify_model(path, rows, report):
    model = ifcopenshell.open(path)
    log = validator.json_logger()
    validator.validate(model, log, express_rules=True)
    if log.statements:
        raise ValueError(
            f"{path.name} failed IFC validation. {log.statements[0]['message']}"
        )
    check(
        model.schema == "IFC4" and unit.calculate_unit_scale(model) == 0.001,
        "Expected IFC4 in mm",
    )
    check(
        model.by_type("IfcProject")[0].GlobalId == report["project_id"],
        "Project mismatch",
    )
    products = [*model.by_type("IfcElement"), *model.by_type("IfcSpace")]
    check(
        len(products) == len(rows)
        and {p.GlobalId for p in products} == {r["global_id"] for r in rows},
        "Element index mismatch",
    )
    settings = geom.settings()
    settings.set("use-world-coords", True)
    solids = 0
    for row in rows:
        p = model.by_guid(row["global_id"])
        error = f"Mismatch for {p.is_a()} {p.Name}"
        check(p.is_a() == row["ifc_class"], error)
        if row["role"] in ("door", "window"):
            opening = p.FillsVoids[0].RelatingOpeningElement
            wall = opening.VoidsElements[0].RelatingBuildingElement
            props = element.get_pset(p, "CADWorkshop")
            check(
                props["Offset"] == float(row["offset_mm"])
                and props["Sill"] == float(row["sill_mm"])
                and props.get("Swing", "") == row["swing"]
                and props.get("Hinge", "") == row["hinge"]
                and props["HostWall"] == wall.Tag
                and opening.Tag == p.Tag == row["id"]
                and wall.Tag == row["host"]
                and p.OverallWidth == float(row["width_mm"])
                and p.OverallHeight == float(row["height_mm"]),
                error,
            )
        if row["role"] in ("door", "window", "roof"):
            continue
        body = geom.create_shape(settings, p)
        vertices = shape.get_vertices(body.geometry) * 1000
        actual = (*vertices.min(axis=0), *vertices.max(axis=0))
        expected = [
            float(row[f"{axis}_{edge}_mm"]) for edge in ("min", "max") for axis in "xyz"
        ]
        check(math.dist(actual, expected) < 0.001, error + " bounds")
        if row["volume_m3"]:
            qty = element.get_pset(p, "WorkshopQuantities")
            check(
                qty["NetVolume"] == float(row["volume_m3"])
                and math.isclose(
                    shape.get_volume(body.geometry),
                    float(row["volume_m3"]),
                    abs_tol=1e-8,
                    rel_tol=1e-7,
                ),
                error + " volume",
            )
        if row["net_m2"]:
            area = shape.get_volume(body.geometry) * 1000 / (expected[-1] - expected[2])
            qty = element.get_pset(p, "WorkshopQuantities")
            check(
                qty["NetFloorArea"] == float(row["net_m2"])
                and math.isclose(area, float(row["net_m2"]), abs_tol=1e-7),
                error + " space area",
            )
        solids += 1
    print(
        f"{path.name} passed IFC4 schema and EXPRESS checks. Rebuilt {solids} shapes."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    checks = json.loads((folder / "checks.json").read_text(encoding="utf8"))
    files = ["model.ifc"]
    if checks["kind"] == "building":
        files.append("framing.ifc")
    for name in [*files, "elements.csv"]:
        data = (folder / name).read_bytes()
        check(
            hashlib.sha256(data).hexdigest() == checks["sha256"][name],
            f"Changed {name}",
        )
    with (folder / "elements.csv").open(encoding="utf8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for name in files:
        verify_model(
            folder / name,
            [r for r in rows if r["file"] == name],
            checks["models"][name],
        )


if __name__ == "__main__":
    main()
