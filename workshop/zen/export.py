"""Stage checked solids in Studio's existing local mesh assembly format."""

import hashlib
import json
import math
import struct
from collections import defaultdict

import numpy as np

from ..app import mesh_assembly
from ..parts.catalog import require
from .motion import solve, shapes, study


def body(cad, b):
    x, y, z = b["size"]
    if b.get("kind") == "wheel":
        part = cad.Cylinder(x / 2, y, rotation=(90, 0, 0))
    else:
        part = cad.Box(x, y, z)
    for u, v, d in b.get("holes", []):
        part = part - cad.Pos(u, 0, v) * cad.Cylinder(d / 2, y + 1, rotation=(90, 0, 0))
        if "recess" in b:
            sign, diam, depth = b["recess"]
            part = part - cad.Pos(u, sign * (y - depth + 1) / 2, v) * cad.Cylinder(
                diam / 2, depth + 1, rotation=(90, 0, 0)
            )
    require(
        len(part.solids()) == 1 and part.is_valid, "Check bores and stock geometry."
    )
    return part.solids()[0]


def stl(tris):
    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    norms = np.linalg.norm(normals, axis=1)
    require(np.all(norms > 0), "Degenerate facets.")
    fs = np.zeros(
        len(tris), dtype=[("n", "<f4", 3), ("t", "<f4", (3, 3)), ("flag", "<u2")]
    )
    fs["n"] = normals / norms[:, None]
    fs["t"] = tris
    return bytes(80) + struct.pack("<I", len(tris)) + fs.tobytes()


def generate(folder, model, digest, steps):
    import build123d as cad

    report = study(model, steps)
    require(
        report["passed"],
        "Resolve travel interference and open joints before promotion.",
    )
    src = folder / "src"
    src.mkdir(parents=True)
    out = folder / "out" / "motion"
    out.mkdir(parents=True)
    (src / "mechanism.json").write_text(json.dumps(model, indent=2), encoding="utf8")
    groups = defaultdict(list)
    base = [body(cad, b) for b in model["parts"]]
    exports = {}
    for label, u in (("start", 0.0), ("middle", 0.5), ("end", 1.0)):
        solids = []
        for part, b, (x, y, z, angle) in zip(
            base, model["parts"], shapes(model, solve(model, np.array(u))), strict=True
        ):
            item = part.moved(
                cad.Pos(float(x), float(y), float(z)) * cad.Rot(Y=-math.degrees(angle))
            )
            item.label = b["id"]
            color = b.get("color", "#dcac75")
            item.color = cad.Color(
                *[int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
            )
            solids.append(item)
            if u == 0:
                pts, faces = item.tessellate(0.06, 0.22)
                groups[b.get("group", b["id"])].append(
                    np.array([list(v) for v in pts])[np.array(faces)]
                )
        result = cad.Compound(children=solids, label=folder.name)
        file = out / (label + ".step")
        cad.export_step(result, file)
        reopened = cad.import_step(file)
        size = np.array(list(reopened.bounding_box().size))
        require(
            reopened.is_valid
            and len(reopened.solids()) == len(base)
            and np.allclose(size, list(result.bounding_box().size), atol=0.01, rtol=0)
            and math.isclose(
                sum(s.volume for s in reopened.solids()),
                sum(s.volume for s in base),
                abs_tol=0.1,
                rel_tol=1e-8,
            ),
            "STEP readback failed.",
        )
        exports[label] = dict(
            size_mm=size.round(5).tolist(),
            solids=len(base),
            sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
        )
    require(len(groups) <= 32, "Group non-touching bodies into at most 32 mesh groups.")
    cloud = np.concatenate([arr for arrays in groups.values() for arr in arrays])
    low = cloud.min(axis=(0, 1))
    high = cloud.max(axis=(0, 1))
    # Virtual bounds for inspection, never a physical bed or slicing profile.
    manifest = dict(
        name=folder.name,
        title=folder.name + " motion draft",
        revision=digest[:40],
        parts=[],
        bed_mm=np.ceil((high - low)[:2] + 1).tolist(),
        size_mm=(high - low).round(6).tolist(),
    )
    for n, (name, arrs) in enumerate(groups.items()):
        arr = np.concatenate(arrs)
        origin = arr.min(axis=(0, 1))
        data = stl(arr - origin)
        fn = f"component-{n:02}.stl"
        (src / fn).write_bytes(data)
        manifest["parts"].append(
            dict(
                file=fn,
                label=name,
                role="panel",
                axes=[1, 2, 3],
                offset=(origin - low).round(6).tolist(),
                explode=((arr.mean(axis=(0, 1)) - (high + low) / 2) * 0.25)
                .round(3)
                .tolist(),
                sha256=hashlib.sha256(data).hexdigest(),
            )
        )
    (src / "assembly.json").write_text(json.dumps(manifest, indent=2), encoding="utf8")
    result = mesh_assembly.build(folder)
    require(
        result["digest"] == mesh_assembly.validate(folder)["digest"],
        "Assembly changed during readback.",
    )
    proof = dict(
        exports=exports,
        revision=digest,
        study=report,
        assembly=result["build_id"],
        mesh_digest=result["digest"],
    )
    (out / "study.json").write_text(json.dumps(proof, indent=2), encoding="utf8")
    (folder / "brief.md").write_text(
        "# Motion study\n\nInspect src/mechanism.json and out/motion for the checked poses. "
        "Review only. Check loads, stops, locks, tolerances and fittings separately. The 3MF uses virtual review bounds.\n",
        encoding="utf8",
    )
    return proof
