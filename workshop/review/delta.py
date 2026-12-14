"""Project differences in a common coordinate system. Preserve equal-volume edits."""

from collections import Counter
from io import BytesIO
from math import isclose

from ..parts.catalog import require
from .records import cut_groups, describe, finding


def step_solids(blob):
    """Use only the verified bytes and a plain STEP reader without linked documents."""
    from build123d import Compound
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    reader = STEPControl_Reader()
    require(
        reader.ReadStream("part.step", BytesIO(blob)) == IFSelect_RetDone
        and reader.TransferRoots(),
        "Cannot read STEP solid",
    )
    compound = Compound.cast(reader.OneShape())
    solids = compound.solids()
    require(
        solids
        and BRepCheck_Analyzer(compound.wrapped, True, False).IsValid()
        and all(s.volume > 0 for s in solids),
        "Invalid STEP solids",
    )
    return solids


def step_solid(blob):
    solids = step_solids(blob)
    require(
        len(solids) == 1,
        "Expected a single valid STEP solid",
    )
    return solids[0]


def volume(shape):
    if shape is None:
        return 0.0
    if isinstance(shape, list):
        return sum(volume(s) for s in shape)
    return sum(s.volume for s in shape.solids())


def material(a, b):
    left, right = [step_solid(r.files["model.step"]) for r in (a, b)]
    added, removed = volume(right - left), volume(left - right)
    require(
        isclose(
            left.volume + added, right.volume + removed, abs_tol=1e-5, rel_tol=1e-7
        ),
        "STEP difference failed volume reconciliation",
    )
    return {"added_mm3": round(added, 6), "removed_mm3": round(removed, 6)}


def differences(before, after):
    return {
        k: {"before": before.get(k), "after": after.get(k)}
        for k in sorted(before.keys() | after.keys())
        if before.get(k) != after.get(k)
    }


def compare(before, after, locks=()):
    require(
        before.folder == after.folder and before.kind == after.kind,
        "Select revisions of one project",
    )
    a, b = describe(before), describe(after)
    changed = differences(a["metrics"], b["metrics"])
    features = differences(a["features"], b["features"])
    warnings = b["findings"].copy()
    for key in locks:
        require(
            key in a["metrics"] or key in a["features"], f"Unknown baseline lock {key}"
        )
        if key in changed or key in features:
            warnings.append(
                finding(
                    "LOCK_CHANGED",
                    key,
                    (changed | features)[key],
                    "Restore this interface or confirm a new baseline.",
                    "error",
                )
            )
    result = {
        "before": before.identity(),
        "after": after.identity(),
        "metrics": changed,
        "features": features,
        "unchanged": [k for k in a["metrics"] if k not in changed],
        "assumptions": b["assumptions"],
        "changed_assumptions": differences(a["assumptions"], b["assumptions"]),
        "findings": warnings,
        "locks": list(locks),
    }
    if before.kind in ("part", "custom", "profile"):
        result["material"] = material(before, after)
    elif before.kind in ("building", "plan"):
        result["routes"] = differences(a["access"]["routes"], b["access"]["routes"])
        result["unreachable"] = b["access"]["unreachable"]
        if before.kind == "building":
            x, y = cut_groups(before), cut_groups(after)
            result["cuts"] = {}
            for key in sorted(x.keys() | y.keys()):
                old, new = Counter(x.get(key, [])), Counter(y.get(key, []))
                if old != new:
                    result["cuts"][key] = {
                        "removed": sorted((old - new).elements()),
                        "added": sorted((new - old).elements()),
                    }
            result["cut_fields"] = [
                "face_mm",
                "depth_mm",
                "long_mm",
                "short_mm",
                "start_deg",
                "end_deg",
            ]

            def takeoff(rec):
                return {
                    r["material"]: [
                        float(r["net"]),
                        float(r["with_allowance"]),
                        r["unit"],
                    ]
                    for r in rec.table("takeoff.csv")
                }

            result["takeoff"] = differences(takeoff(before), takeoff(after))
    result["input_sections"] = sorted(
        k
        for k in before.data.keys() | after.data.keys()
        if before.data.get(k) != after.data.get(k)
    )
    return result
