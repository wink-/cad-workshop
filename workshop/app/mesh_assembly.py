"""Assemble local, digest-pinned print meshes. Never run project code."""

import json
import re
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from struct import unpack_from
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZipInfo

import lib3mf
import numpy as np

from .. import core, intent
from ..manufacturing.multimaterial import package, partition
from ..parts.catalog import number, require, schema
from ..review.records import regular, sha

MAX_FACES = 150_000
EPS = 0.001  # Millimeters, for interchange only.
MODEL = "assembly.3mf"
CHECKS = "checks.json"


def _read(path, limit):
    with regular(path).open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, "Assembly input exceeds the size limit.")
    return data


def _vector(value, count=3, low=-10000):
    require(isinstance(value, list) and len(value) == count, "Invalid assembly vector.")
    for n in value:
        number(n, "Coordinate in mm", low)


def _rotation(part):
    axes = part["axes"]
    _vector(axes)
    require(
        all(type(n) is int for n in axes) and sorted(map(abs, axes)) == [1, 2, 3],
        "Use all three signed axes once.",
    )
    matrix = np.eye(3, dtype=int)[np.abs(axes) - 1] * np.sign(axes)[:, None]
    require(np.linalg.det(matrix) == 1, "An assembly transform cannot mirror a part.")
    return matrix.T


def _source(folder):
    core.valid_name(folder.name)
    regular(folder.parent, True)
    src = regular(regular(folder, True) / "src", True)
    path = src / "assembly.json"
    raw = _read(path, 65536)
    data = intent.decode(raw)
    schema(
        data, ("name", "title", "revision", "bed_mm", "size_mm", "parts"), "assembly"
    )
    require(data["name"] == folder.name, "Assembly name must match its folder.")
    require(
        isinstance(data["revision"], str)
        and re.fullmatch("[a-f0-9]{40}", data["revision"]),
        "Expected a source revision.",
    )
    _vector(data["bed_mm"], 2, 0.001)
    _vector(data["size_mm"], low=0.001)
    parts = data["parts"]
    require(isinstance(parts, list) and 1 <= len(parts) <= 32, "Use 1 to 32 parts.")
    files = set()
    for part in parts:
        schema(
            part,
            ("file", "label", "role", "sha256", "offset", "explode", "axes"),
            "print mesh",
        )
        name = part["file"]
        require(
            isinstance(name, str)
            and re.fullmatch(r"[a-zA-Z0-9_-]{1,63}\.stl", name)
            and name.lower() not in files,
            "Use unique local STL filenames.",
        )
        core.valid_name(Path(name).stem.lower())
        files.add(name.lower())
        require(
            part["role"] in ("base", "lid", "panel", "coupon"), "Invalid mesh role."
        )
        require(
            isinstance(part["sha256"], str)
            and re.fullmatch("[a-f0-9]{64}", part["sha256"]),
            "Missing STL digest.",
        )
        _vector(part["offset"])
        _vector(part["explode"])
        _rotation(part)
    labels = [p["label"] for p in parts]
    require(
        all(
            isinstance(s, str) and s.strip() and s.isprintable() and len(s) <= 100
            for s in [*labels, data["title"]]
        )
        and len(set(labels)) == len(labels),
        "Use short, distinct part labels.",
    )
    require(any(p["role"] != "coupon" for p in parts), "Missing assembly components.")
    return {
        **data,
        "kind": "assembly",
        "sha": sha(raw),
        "digest": "",
        "status": "Unbuilt",
        "updated": path.stat().st_mtime,
        "files": [],
        "metrics": {"size_mm": data["size_mm"]},
    }


def _inputs(folder, info):
    raw = {}
    remaining = MAX_FACES
    src = regular(folder / "src", True)
    for part in info["parts"]:
        name = part["file"]
        body = _read(src / name, 84 + 50 * remaining)
        require(
            sha(body) == part["sha256"], f"Source changed for {name}. Check its digest."
        )
        require(
            len(body) >= 284 and len(body) == 84 + 50 * unpack_from("<I", body, 80)[0],
            "Expected a binary STL.",
        )
        remaining -= (len(body) - 84) // 50
        raw[name] = body
    return raw


def _split_collinear(triangles):
    """Resolve straight-edge subdivisions without moving or dropping a vertex.

    A zero-area face (A, B, M) on line AB pairs with (B, A, C).
    Replace the pair with (B, M, C) and (M, A, C), longest spans first.
    Do not attempt tolerance welding, hole filling or general mesh repairs.
    """
    flat = np.flatnonzero((partition.normals(triangles) == 0).all(axis=1))
    if not len(flat):
        return 0
    require(len(flat) <= 64, "Too many degenerate faces. Check the source mesh.")
    original = partition.volume(triangles)
    lines = triangles[flat]
    lengths = np.linalg.norm(lines - np.roll(lines, -1, axis=1), axis=2)
    require((lengths > 0).all(), "Coincident triangle vertices.")
    for index in lengths.max(axis=1).argsort()[::-1]:
        i = flat[index]
        a, b, mid = np.roll(triangles[i], -lengths[index].argmax(), axis=0)
        match = (triangles == b).all(axis=2) & np.roll(
            (triangles == a).all(axis=2), -1, axis=1
        )
        hits = np.argwhere(match)
        require(len(hits) == 1, "Expected one adjacent triangle on a straight edge.")
        j, start = hits[0]
        tip = triangles[j, (start + 2) % 3].copy()
        triangles[j] = [b, mid, tip]
        triangles[i] = [mid, a, tip]
    require(
        (partition.normals(triangles) != 0).any(axis=1).all()
        and abs(partition.volume(triangles) - original) < 1e-6,
        "Could not preserve the original surface.",
    )
    return int(len(flat))


def _print_files(info, bodies, inputs):
    outputs = dict(inputs)
    for p, (points, faces) in zip(info["parts"], bodies, strict=True):
        if not p["straight_edge_splits"]:
            continue
        name = p["file"]
        data = bytearray(inputs[name])
        records = np.ndarray(
            (len(faces), 12), dtype="<f4", buffer=data, offset=84, strides=(50, 4)
        )
        triangles = points[faces]
        normals = partition.normals(triangles)
        records[:, :3] = normals / np.linalg.norm(normals, axis=1)[:, None]
        records[:, 3:] = triangles.reshape(-1, 9)
        require(
            np.array_equal(records[:, 3:].reshape(-1, 3, 3), triangles),
            "Print export changed.",
        )
        outputs[name] = bytes(data)
    for p in info["parts"]:
        p["print_sha256"] = sha(outputs[p["file"]])
    return outputs


def _measure(info, raw):
    bodies = []
    boxes = []
    for p in info["parts"]:
        # Each binary STL record is a 12-byte normal, 3 vertices and 2 flags.
        source = raw[p["file"]]
        triangles = np.ndarray(
            ((len(source) - 84) // 50, 3, 3),
            dtype="<f4",
            buffer=source,
            offset=84 + 12,
            strides=(50, 12, 4),
        ).astype(float)
        require(
            np.isfinite(triangles).all() and np.abs(triangles).max() <= 10000,
            "Invalid or degenerate STL triangles.",
        )
        p["straight_edge_splits"] = _split_collinear(triangles)
        pts, faces = partition.indexed(triangles)
        # Encode ordered edges as integers to compare the two winding directions.
        indices = faces.astype(np.int64, copy=False)
        a, b = indices.ravel(), np.roll(indices, -1, axis=1).ravel()
        edges = np.sort(a * len(pts) + b)
        require(
            (np.diff(edges) != 0).all()
            and np.array_equal(edges, np.sort(b * len(pts) + a)),
            f"{p['label']} must have paired, oppositely oriented edges.",
        )
        volume = partition.volume(triangles)
        require(volume > 0, "Expected a positive signed volume.")
        size = np.ptp(pts, axis=0)
        require(
            abs(pts[:, 2].min()) <= EPS
            and np.all(size[:2] <= np.array(info["bed_mm"]) + EPS),
            f"{p['label']} must start at Z=0 and fit the specified bed.",
        )
        p.update(
            size_mm=size.round(4).tolist(),
            volume_cm3=round(volume / 1000, 6),
            triangles=len(faces),
        )
        bodies.append((pts, faces))
        if p["role"] != "coupon":
            placed = pts @ _rotation(p) + p["offset"]
            boxes.append([placed.min(axis=0), placed.max(axis=0)])
    bounds = np.array(boxes)
    require(
        np.all(np.abs(bounds[:, 0].min(axis=0)) <= EPS)
        and np.all(np.abs(bounds[:, 1].max(axis=0) - info["size_mm"]) <= EPS),
        "Assembled bounds do not match the expected envelope at the origin.",
    )
    return bodies, bounds


def _package(info, bodies):
    root = ET.Element(
        "model", {"xmlns": package.CORE, "unit": "millimeter", "xml:lang": "en-US"}
    )
    resources = ET.SubElement(root, "resources")
    items = ET.SubElement(root, "build")
    for part, (pts, faces) in zip(info["parts"], bodies, strict=True):
        if part["role"] == "coupon":
            continue
        ident = str(len(resources) + 1)
        obj = ET.SubElement(
            resources, "object", id=ident, name=part["label"], type="model"
        )
        body = ET.SubElement(obj, "mesh")
        vertices = ET.SubElement(body, "vertices")
        for x, y, z in pts.tolist():
            ET.SubElement(vertices, "vertex", x=str(x), y=str(y), z=str(z))
        triangles = ET.SubElement(body, "triangles")
        for i, j, k in faces.tolist():
            ET.SubElement(triangles, "triangle", v1=str(i), v2=str(j), v3=str(k))
        matrix = np.vstack((_rotation(part), part["offset"]))
        ET.SubElement(
            items,
            "item",
            objectid=ident,
            transform=" ".join(map(str, matrix.ravel().tolist())),
        )
    stream = BytesIO()
    # Avoid timestamps, host defaults and compressor differences on replay.
    with ZipFile(stream, "w") as archive:
        for name, content in (
            ("[Content_Types].xml", package.TYPES),
            ("_rels/.rels", package.RELATIONSHIPS),
            (package.MODEL, ET.tostring(root, encoding="utf-8", xml_declaration=True)),
        ):
            entry = ZipInfo(name)
            entry.create_system = 0
            archive.writestr(entry, content)
    return stream.getvalue()


def _reopen(blob, info, bounds):
    model = lib3mf.get_wrapper().CreateModel()
    reader = model.QueryReader("3mf")
    reader.SetStrictModeActive(True)
    reader.ReadFromBuffer(blob)
    items = model.GetBuildItems()
    require(
        reader.GetWarningCount() == 0
        and model.GetUnit() == lib3mf.ModelUnit.MilliMeter
        and items.Count() == model.GetMeshObjects().Count() == len(bounds),
        "3MF assembly read-back failed.",
    )
    parts = [p for p in info["parts"] if p["role"] != "coupon"]
    for part, expected in zip(parts, bounds, strict=True):
        require(items.MoveNext(), "Missing 3MF item.")
        item = items.GetCurrent()
        body = item.GetObjectResource()
        box = item.GetOutbox()
        actual = np.array([list(box.MinCoordinate), list(box.MaxCoordinate)])
        require(
            body.GetName() == part["label"]
            and body.GetTriangleCount() == part["triangles"]
            and np.allclose(
                np.array(item.GetObjectTransform().Fields),
                np.vstack((_rotation(part), part["offset"])),
                rtol=0,
                atol=EPS,
            )
            and np.all(np.abs(actual - expected) <= EPS),
            "3MF part identity or placement changed.",
        )


def _latest(folder):
    out = folder / "out"
    if not out.exists():
        return None
    return max(
        (
            p
            for p in regular(out, True).iterdir()
            if re.fullmatch(r"assembly-\d{8}-\d{6}-\d{6}Z", p.name)
        ),
        default=None,
    )


def _report(info, blob):
    data = {
        k: info[k] for k in ("name", "revision", "sha", "bed_mm", "size_mm", "parts")
    }
    data.update(
        unit="mm",
        model_sha256=sha(blob),
        assembly_parts=sum(p["role"] != "coupon" for p in info["parts"]),
    )
    return (json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def _current(info, dest, report):
    return info | dict(
        status="Current",
        digest=sha(report),
        build_id=dest.name,
        updated=dest.stat().st_mtime,
        files=[MODEL, CHECKS] + [p["file"] for p in info["parts"]],
    )


def build(folder):
    info = _source(folder)
    inputs = _inputs(folder, info)
    bodies, bounds = _measure(info, inputs)
    outputs = _print_files(info, bodies, inputs)
    blob = _package(info, bodies)
    report = _report(info, blob)
    out = folder / "out"
    out.mkdir(exist_ok=True)
    regular(out, True)
    with TemporaryDirectory(dir=out) as work:
        stage = Path(work) / "assembly"
        stage.mkdir()
        for name, data in outputs.items():
            (stage / name).write_bytes(data)
            require((stage / name).read_bytes() == data, "Print export changed.")
        (stage / MODEL).write_bytes(blob)
        (stage / CHECKS).write_bytes(report)
        saved = _read(stage / MODEL, 48 * 1024 * 1024)
        require(
            saved == blob and _read(stage / CHECKS, 256 * 1024) == report,
            "Assembly output changed during the build.",
        )
        _reopen(saved, info, bounds)
        require(
            _source(folder)["sha"] == info["sha"] and _inputs(folder, info) == inputs,
            "Source changed during the build.",
        )
        dest = out / datetime.now(UTC).strftime("assembly-%Y%m%d-%H%M%S-%fZ")
        stage.rename(dest)
    return _current(info, dest, report)


def _saved(folder, *, verify=False):
    info = _source(folder)
    dest = _latest(folder)
    require(dest is not None, "Build this assembly first.")
    regular(dest, True)
    inputs = _inputs(folder, info)
    bodies, bounds = _measure(info, inputs)
    outputs = _print_files(info, bodies, inputs)
    for name, data in outputs.items():
        require(_read(dest / name, len(data)) == data, "Print export changed.")
    blob = _read(dest / MODEL, 48 * 1024 * 1024)
    report = _read(dest / CHECKS, 256 * 1024)
    require(
        _report(info, blob) == report, "Source or output changed. Rebuild the assembly."
    )
    if verify:
        require(blob == _package(info, bodies), "3MF differs from the source meshes.")
        _reopen(blob, info, bounds)
    return (
        _current(info, dest, report),
        bodies,
        {MODEL: blob, CHECKS: report, **outputs},
    )


def describe(folder):
    info = _source(folder)
    if _latest(folder) is None:
        return info
    try:
        return _saved(folder)[0]
    except (ValueError, OSError) as error:
        return info | dict(status="Rebuild", error=str(error))


def validate(folder):
    return _saved(folder, verify=True)[0]


def mesh(folder):
    info, bodies, _ = _saved(folder)
    return [
        dict(role=p["role"], points=v.tolist(), faces=f.tolist())
        for p, (v, f) in zip(info["parts"], bodies, strict=True)
    ]


def export(folder, filename):
    _, _, outputs = _saved(folder, verify=True)
    require(
        isinstance(filename, str) and filename in outputs, "Select an assembly export."
    )
    return outputs[filename]
