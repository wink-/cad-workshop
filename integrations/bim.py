"""Optional native IFC handoff. Run from a trusted checkout in the receiving app."""

import csv
import hashlib
import json
import math
import shutil
import tempfile
from pathlib import Path


def checked(folder, name):
    folder = Path(folder)
    report = json.loads((folder / "checks.json").read_bytes())
    path = folder / name
    if (
        report.get("kind") != "architecture"
        or path.is_symlink()
        or hashlib.sha256(path.read_bytes()).hexdigest() != report["sha256"][name]
    ):
        raise ValueError(f"Expected an unchanged architecture revision for {name}")
    return path


FREECAD_VERSION = "26.3"


def open_freecad(folder):
    """Open a separate working IFC. NativeIFC can write to the linked file."""
    path = checked(folder, "model.ifc")
    import FreeCAD

    if tuple(FreeCAD.Version()[:3]) != (*FREECAD_VERSION.split("."), "0"):
        raise ValueError(f"Use FreeCAD {FREECAD_VERSION} with NativeIFC")
    from nativeifc import ifc_import

    copy = Path(tempfile.mkdtemp(prefix="bim-", dir=path.parent.parent)) / "working.ifc"
    shutil.copyfile(path, copy)
    doc = FreeCAD.newDocument()
    try:
        # All children, true Part shapes and a project object in a new document.
        ifc_import.insert(
            str(copy),
            doc.Name,
            strategy=2,
            shapemode=0,
            switchwb=False,
            silent=True,
            singledoc=False,
        )
        doc.recompute()
        if not any(getattr(o, "IfcClass", None) == "IfcProject" for o in doc.Objects):
            raise ValueError("NativeIFC did not load the project")
    except Exception:
        FreeCAD.closeDocument(doc.Name)
        raise
    return doc


def _rows(folder, name):
    with checked(folder, name).open(encoding="utf8", newline="") as stream:
        return {row["id"]: row for row in csv.DictReader(stream)}


def audit_freecad(folder, doc, model):
    """Check native Part bodies and FreeCAD containment independently of the IFC file."""
    if not audit(folder, model)["ok"]:
        raise ValueError("NativeIFC metadata differs from the element schedule")
    expected = _rows(folder, "elements.csv")
    levels = _rows(folder, "levels.csv")
    storeys = {}
    seen = set()
    for obj in doc.Objects:
        if getattr(obj, "IfcClass", None) == "IfcBuildingStorey":
            key = model.by_id(obj.StepId).Name
            if (
                key not in levels
                or key in storeys
                or not math.isclose(
                    obj.Placement.Base.z, float(levels[key]["z_mm"]), abs_tol=0.001
                )
            ):
                raise ValueError(
                    f"Unexpected FreeCAD floor datum or identity for {key}"
                )
            storeys[key] = obj.Name
    if storeys.keys() != levels.keys():
        raise ValueError("Missing FreeCAD storey")
    for obj in doc.Objects:
        if not getattr(obj, "StepId", None):
            continue
        entity = model.by_id(obj.StepId)
        if not entity.is_a("IfcElement"):
            continue
        key = entity.Tag
        if key not in expected or key in seen or obj.IfcClass != entity.is_a():
            raise ValueError(f"Unexpected FreeCAD component {key}")
        seen.add(key)
        row = expected[key]
        parents = [p.Name for p in obj.InList if p.Name in storeys.values()]
        if parents != [storeys[row["level"]]]:
            raise ValueError(f"Incorrect FreeCAD storey for {key}")
        shape = obj.Shape
        if shape.isNull() or not shape.isValid() or len(shape.Solids) != 1:
            raise ValueError(f"Invalid FreeCAD solid for {key}")
        if not math.isclose(
            shape.Volume, float(row["volume_m3"]) * 1e9, abs_tol=5.01, rel_tol=1e-7
        ):
            raise ValueError(f"Incorrect FreeCAD volume for {key}")
        bounds = shape.BoundBox
        for axis in ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax"):
            if not math.isclose(
                getattr(bounds, axis), float(row[axis.lower() + "_mm"]), abs_tol=0.001
            ):
                raise ValueError(f"Incorrect FreeCAD {axis} for {key}")
    if not seen or seen != expected.keys():
        raise ValueError("Missing FreeCAD components")
    return {"storeys": len(storeys), "verified_solids": len(seen)}


def verify_freecad(folder, output):
    """Run in a disposable FreeCADCmd process. Save to a separate output only."""
    import FreeCAD
    import ifcopenshell
    from nativeifc import ifc_tools

    doc = open_freecad(folder)
    try:
        (project,) = (
            o for o in doc.Objects if getattr(o, "IfcClass", None) == "IfcProject"
        )
        model = ifc_tools.get_ifcfile(project)
        report = audit_freecad(folder, doc, model)
        if Path(output).exists():
            raise ValueError("Choose an unused verification path")
        ifc_tools.save_ifc(project, str(output))
        return dict(
            report,
            freecad=".".join(FreeCAD.Version()[:3]),
            ifcopenshell=ifcopenshell.version,
        )
    finally:
        FreeCAD.closeDocument(doc.Name)


def audit(folder, model=None):
    """Compare the active Bonsai project's identity and storey assignments to CSV."""
    if model is None:
        from bonsai.tool import Ifc

        model = Ifc.get()
    if model is None:
        raise ValueError("Open a model in Bonsai first")
    from ifcopenshell.util.element import get_container, get_pset

    expected = _rows(folder, "elements.csv")
    seen = set()
    changes = []
    for product in model.by_type("IfcElement"):
        if product.is_a("IfcFeatureElement"):
            continue
        key = product.Tag
        row = expected.get(key)
        if row is None or key in seen:
            changes.append({"unexpected": product.GlobalId})
            continue
        seen.add(key)
        storey = get_container(product, ifc_class="IfcBuildingStorey")
        props = get_pset(product, "CADWorkshop_Element") or {}
        if (
            not storey
            or storey.Name != row["level"]
            or product.Name != key
            or props.get("Role") != row["role"]
            or props.get("Material") != row["material"]
        ):
            changes.append({"check": key, "global_id": product.GlobalId})
    return {
        "ok": not changes and seen == set(expected),
        "expected": len(expected),
        "missing": sorted(expected.keys() - seen),
        "differences": changes,
    }
