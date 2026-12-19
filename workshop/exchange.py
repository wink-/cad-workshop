"""CAD exchange helpers shared by the workshop and the reference shed."""

import json
import math
import os
from pathlib import Path
from struct import error as StructError
from struct import pack, unpack
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import numpy as np

_CONTENT_TYPES = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    b'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    b'<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    b"</Types>"
)
_RELS = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    b'<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
    b"</Relationships>"
)
_STL_HEADER = b"CAD Workshop binary STL".ljust(80, b"\0")
_STL_DTYPE = np.dtype(
    [("normal", "<f4", 3), ("vertices", "<f4", (3, 3)), ("attribute", "<u2")]
)


def write_3mf(mesher, path):
    """Package lib3mf output for readers such as FreeCAD 1.0 that reject ZIP64."""
    with TemporaryDirectory(dir=path.parent) as tmp:
        raw = Path(tmp) / "export.3mf"
        mesher.write(raw)
        with (
            ZipFile(raw) as source,
            ZipFile(path, "w", ZIP_DEFLATED, allowZip64=False) as target,
        ):
            for entry in source.infolist():
                target.writestr(entry.filename, source.read(entry))


def unique_vertices(pts, *, return_inverse=True):
    """Deduplicate vertex coordinates as contiguous fixed-size byte records."""
    arr = np.ascontiguousarray(pts)
    if len(arr) == 0:
        return (arr, np.empty(0, dtype=np.intp)) if return_inverse else arr
    if arr.dtype.kind == "f":
        arr = arr + 0.0
    view = arr.view(np.dtype((np.void, arr.dtype.itemsize * arr.shape[1]))).ravel()
    if return_inverse:
        _, idx, inv = np.unique(view, return_index=True, return_inverse=True)
        return arr[idx], inv
    _, idx = np.unique(view, return_index=True)
    return arr[idx]


def tessellate_shape(shape, linear=0.004, angular=0.12, relative=False):
    """Triangulate an OCCT shape directly without build123d Vector allocation."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    ocp = shape.wrapped
    if ocp is None:
        raise ValueError("Cannot tessellate an empty shape")
    if not BRepTools.Triangulation_s(ocp, linear):
        BRepMesh_IncrementalMesh(ocp, linear, relative, angular, False)
    fmap = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(ocp, TopAbs_FACE, fmap)
    verts = []
    tris = []
    offset = 0
    for i in range(1, fmap.Extent() + 1):
        face = TopoDS.Face_s(fmap.FindKey(i))
        loc = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(face, loc)
        if poly is None:
            continue
        nb_nodes = poly.NbNodes()
        base = offset - 1
        if loc.IsIdentity():
            for j in range(1, nb_nodes + 1):
                p = poly.Node(j)
                verts.append((p.X(), p.Y(), p.Z()))
        else:
            trsf = loc.Transformation()
            for j in range(1, nb_nodes + 1):
                p = poly.Node(j).Transformed(trsf)
                verts.append((p.X(), p.Y(), p.Z()))
        if face.Orientation() == TopAbs_REVERSED:
            for j in range(1, poly.NbTriangles() + 1):
                a, b, c = poly.Triangle(j).Get()
                tris.append((a + base, c + base, b + base))
        else:
            for j in range(1, poly.NbTriangles() + 1):
                a, b, c = poly.Triangle(j).Get()
                tris.append((a + base, b + base, c + base))
        offset += nb_nodes
    return verts, tris


def clean_mesh(raw_verts, raw_faces):
    """Deduplicate vertices, drop degenerate faces, and orient closed shells outward."""
    verts = np.asarray(raw_verts, dtype=np.float64)
    if len(verts) == 0 or not np.isfinite(verts).all():
        raise ValueError("Empty or nonfinite tessellation")
    vertices, inverse = unique_vertices(np.round(verts, 6))
    faces = inverse[np.asarray(raw_faces, dtype=np.int64)]
    valid = (
        (faces[:, 0] != faces[:, 1])
        & (faces[:, 1] != faces[:, 2])
        & (faces[:, 2] != faces[:, 0])
    )
    if not valid.all():
        faces = faces[valid]
        if not len(faces):
            raise ValueError("Degenerate tessellation")
        used, remap = np.unique(faces.ravel(), return_inverse=True)
        vertices = vertices[used]
        faces = remap.reshape(-1, 3)

    tris = vertices[faces]
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    cross = np.cross(v1 - v0, v2 - v0)
    center = vertices.mean(axis=0)
    if float(np.einsum("ij,ij->", v0 - center, cross)) <= 0.0:
        faces = faces[:, [0, 2, 1]]
        tris = vertices[faces]
        v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
        cross = np.cross(v1 - v0, v2 - v0)
    return vertices, faces, tris, cross


def write_3mf_mesh(vertices, faces, path_3mf):
    """Write a clean untransformed mm non-ZIP64 3MF container from vertices and faces."""
    verts_xml = "".join(
        f'<vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>'
        for x, y, z in vertices.tolist()
    )
    faces_xml = "".join(
        f'<triangle v1="{a}" v2="{b}" v3="{c}"/>'
        for a, b, c in faces.tolist()
    )
    model_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter" xml:lang="en-US">'
        '<resources><object id="1" type="model"><mesh>'
        f"<vertices>{verts_xml}</vertices><triangles>{faces_xml}</triangles>"
        '</mesh></object></resources><build><item objectid="1"/></build></model>'
    ).encode("utf-8")
    with ZipFile(path_3mf, "w", ZIP_DEFLATED, allowZip64=False) as archive:
        archive.writestr(
            ZipInfo("[Content_Types].xml"), _CONTENT_TYPES, compress_type=ZIP_DEFLATED
        )
        archive.writestr(ZipInfo("_rels/.rels"), _RELS, compress_type=ZIP_DEFLATED)
        archive.writestr(
            ZipInfo("3D/3dmodel.model"), model_xml, compress_type=ZIP_DEFLATED
        )


def write_3mf_and_stl(shape, path_3mf, path_stl, linear=0.004, angular=0.12):
    """Tessellate once and export classic non-ZIP64 3MF and vectorized binary STL."""
    pts, raw_faces = tessellate_shape(shape, linear, angular, relative=False)
    if not pts or not raw_faces:
        raise ValueError("Empty tessellation")
    vertices, faces, tris, cross = clean_mesh(pts, raw_faces)
    write_3mf_mesh(vertices, faces, path_3mf)

    lengths = np.linalg.norm(cross, axis=1, keepdims=True)
    normals = np.divide(cross, lengths, out=np.zeros_like(cross), where=lengths > 0)
    stl = np.zeros(len(faces), dtype=_STL_DTYPE)
    stl["normal"] = normals.astype(np.float32)
    stl["vertices"] = tris.astype(np.float32)
    with Path(path_stl).open("wb") as stream:
        stream.write(_STL_HEADER)
        stream.write(pack("<I", len(faces)))
        stl.tofile(stream)


_GLB_MAGIC = b"glTF"
_GLB_VERSION = 2
_GLB_CHUNK_JSON = 0x4E4F534A
_GLB_CHUNK_BIN = 0x004E4942
_ROLE_PBR = {
    "screw": (0.85, 0.28),
    "bearing": (0.85, 0.28),
    "washer": (0.85, 0.28),
    "window": (0.10, 0.15),
    "clash": (0.10, 0.40),
    "wood": (0.0, 0.78),
    "cabinet": (0.0, 0.78),
    "joist": (0.0, 0.78),
    "rafter": (0.0, 0.78),
    "header": (0.0, 0.78),
    "king": (0.0, 0.78),
    "jack": (0.0, 0.78),
    "rim": (0.0, 0.78),
    "lookout": (0.0, 0.78),
    "wall": (0.0, 0.85),
    "gable": (0.0, 0.85),
    "door": (0.0, 0.75),
    "floor": (0.0, 0.85),
    "roof": (0.0, 0.80),
    "part": (0.15, 0.45),
    "custom": (0.15, 0.45),
    "profile": (0.20, 0.40),
    "model": (0.15, 0.45),
    "panel": (0.10, 0.55),
    "base": (0.20, 0.45),
    "lid": (0.20, 0.45),
    "coupon": (0.10, 0.55),
}


def _normalize_rgba(color):
    if color is None:
        return [round(200 / 255.0, 6), round(176 / 255.0, 6), round(144 / 255.0, 6), 1.0]
    if isinstance(color, np.ndarray):
        if color.ndim != 1 or color.size not in (3, 4) or color.dtype.kind not in ("u", "i", "f"):
            raise ValueError("GLB color must be 3 or 4 numeric RGB/RGBA channels")
        raw = color.tolist()
        is_int_array = color.dtype.kind in ("u", "i")
    else:
        if not isinstance(color, (list, tuple)) or len(color) not in (3, 4):
            raise ValueError("GLB color must be a 3- or 4-channel RGB/RGBA sequence")
        raw = list(color)
        is_int_array = False
    for ch in raw:
        if isinstance(ch, bool) or not isinstance(ch, (int, float, np.integer, np.floating)):
            raise ValueError("GLB color channels must be numbers")
        if not math.isfinite(float(ch)):
            raise ValueError("GLB color channels must be finite")
    rgb = raw[:3]
    if is_int_array or all(isinstance(ch, (int, np.integer)) for ch in rgb):
        scale_rgb = 255.0
    elif any(float(ch) > 1.0 for ch in rgb):
        scale_rgb = 255.0
    else:
        scale_rgb = 1.0
    out = []
    for ch in rgb:
        val = float(ch) / scale_rgb
        if val < 0.0 or val > 1.0:
            raise ValueError("GLB RGB color channel out of range")
        out.append(round(val, 6))
    if len(raw) == 4:
        alpha = raw[3]
        if is_int_array or isinstance(alpha, (int, np.integer)) or float(alpha) > 1.0:
            aval = float(alpha) / 255.0
        else:
            aval = float(alpha)
        if aval < 0.0 or aval > 1.0:
            raise ValueError("GLB alpha channel out of range")
        out.append(round(aval, 6))
    else:
        out.append(1.0)
    return out


def glb_bytes(bodies):
    """Encode a sequence of body mesh dicts as a glTF 2.0 binary (.glb)."""
    items = list(bodies)
    if not items:
        raise ValueError("Cannot build GLB without at least one body")

    bin_buf = bytearray()
    buffer_views = []
    accessors = []
    materials = []
    meshes = []
    nodes = [
        {
            "name": "cad_workshop_root",
            "scale": [0.001, 0.001, 0.001],
            "children": list(range(1, len(items) + 1)),
            "extras": {"cad_workshop_units": "mm", "size_mm": [0.0, 0.0, 0.0]},
        }
    ]
    global_min = np.array([np.inf, np.inf, np.inf], dtype=np.float64)
    global_max = np.array([-np.inf, -np.inf, -np.inf], dtype=np.float64)

    def append_aligned(payload, target=None):
        pad = (-len(bin_buf)) % 4
        if pad:
            bin_buf.extend(b"\x00" * pad)
        offset = len(bin_buf)
        bin_buf.extend(payload)
        view = {"buffer": 0, "byteOffset": offset, "byteLength": len(payload)}
        if target is not None:
            view["target"] = target
        view_idx = len(buffer_views)
        buffer_views.append(view)
        return view_idx

    for idx, body in enumerate(items):
        if not isinstance(body, dict):
            raise ValueError("Each GLB body must be a mapping")
        name = str(body.get("name") or f"body_{idx}")
        pts = np.asarray(body["points"], dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) == 0:
            raise ValueError(f"Invalid vertex array for GLB body {name!r}")
        if not np.isfinite(pts).all():
            raise ValueError(f"Non-finite vertex coordinates in GLB body {name!r}")
        faces = np.asarray(body["faces"], dtype=np.int64)
        if faces.ndim != 2 or faces.shape[1] != 3 or len(faces) == 0:
            raise ValueError(f"Invalid triangle array for GLB body {name!r}")
        if int(faces.min()) < 0 or int(faces.max()) >= len(pts):
            raise ValueError(f"Face index out of bounds in GLB body {name!r}")

        pos_f32 = pts.astype("<f4")
        pos_min = pos_f32.min(axis=0)
        pos_max = pos_f32.max(axis=0)
        global_min = np.minimum(global_min, pos_min.astype(np.float64))
        global_max = np.maximum(global_max, pos_max.astype(np.float64))

        tris = pts[faces]
        cross = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        vnorm = np.zeros_like(pts, dtype=np.float64)
        np.add.at(vnorm, faces[:, 0], cross)
        np.add.at(vnorm, faces[:, 1], cross)
        np.add.at(vnorm, faces[:, 2], cross)
        norms = np.linalg.norm(vnorm, axis=1, keepdims=True)
        unit = np.divide(vnorm, norms, out=np.zeros_like(vnorm), where=norms > 1e-20)
        zero_mask = norms[:, 0] <= 1e-20
        if zero_mask.any():
            unit[zero_mask] = (0.0, 0.0, 1.0)
        norm_f32 = unit.astype("<f4")
        idx_u32 = faces.astype("<u4")

        pos_view = append_aligned(pos_f32.tobytes(), 34962)
        pos_acc = len(accessors)
        accessors.append(
            {
                "bufferView": pos_view,
                "componentType": 5126,
                "count": len(pos_f32),
                "type": "VEC3",
                "min": [float(v) for v in pos_min],
                "max": [float(v) for v in pos_max],
            }
        )

        norm_view = append_aligned(norm_f32.tobytes(), 34962)
        norm_acc = len(accessors)
        accessors.append(
            {
                "bufferView": norm_view,
                "componentType": 5126,
                "count": len(norm_f32),
                "type": "VEC3",
            }
        )

        idx_view = append_aligned(idx_u32.tobytes(), 34963)
        idx_acc = len(accessors)
        accessors.append(
            {
                "bufferView": idx_view,
                "componentType": 5125,
                "count": int(idx_u32.size),
                "type": "SCALAR",
            }
        )

        rgba = _normalize_rgba(body.get("color"))
        role = str(body.get("role") or "").split("-")[0]
        metallic_default, roughness_default = _ROLE_PBR.get(role, (0.15, 0.55))
        metallic = float(body["metallic"]) if "metallic" in body else metallic_default
        roughness = float(body["roughness"]) if "roughness" in body else roughness_default
        mat = {
            "name": name,
            "doubleSided": True,
            "pbrMetallicRoughness": {
                "baseColorFactor": rgba,
                "metallicFactor": metallic,
                "roughnessFactor": roughness,
            },
        }
        if rgba[3] < 1.0:
            mat["alphaMode"] = "BLEND"
        mat_idx = len(materials)
        materials.append(mat)

        mesh_idx = len(meshes)
        meshes.append(
            {
                "name": name,
                "primitives": [
                    {
                        "attributes": {"POSITION": pos_acc, "NORMAL": norm_acc},
                        "indices": idx_acc,
                        "material": mat_idx,
                        "mode": 4,
                    }
                ],
            }
        )
        nodes.append({"name": name, "mesh": mesh_idx})

    bin_pad = (-len(bin_buf)) % 4
    if bin_pad:
        bin_buf.extend(b"\x00" * bin_pad)

    size_mm = [round(float(hi - lo), 6) for lo, hi in zip(global_min, global_max)]
    nodes[0]["extras"]["size_mm"] = size_mm

    gltf = {
        "asset": {"version": "2.0", "generator": "CAD Workshop"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(bin_buf)}],
    }
    json_raw = json.dumps(
        gltf, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    json_pad = (-len(json_raw)) % 4
    if json_pad:
        json_raw = json_raw + (b" " * json_pad)

    total_length = 12 + 8 + len(json_raw) + 8 + len(bin_buf)
    return b"".join(
        (
            pack("<4sII", _GLB_MAGIC, _GLB_VERSION, total_length),
            pack("<II", len(json_raw), _GLB_CHUNK_JSON),
            json_raw,
            pack("<II", len(bin_buf), _GLB_CHUNK_BIN),
            bytes(bin_buf),
        )
    )


def write_glb(bodies, path):
    """Write a glTF 2.0 binary (.glb) from body dicts to disk."""
    target = Path(path)
    target.write_bytes(glb_bytes(bodies))
    return target


def write_shape_glb(shape, path, linear=0.004, angular=0.12, name="part", color=None):
    """Tessellate an OCCT shape and export it as a binary glTF 2.0 (.glb)."""
    pts, raw_faces = tessellate_shape(shape, linear, angular, relative=False)
    if not pts or not raw_faces:
        raise ValueError("Empty tessellation")
    verts = np.asarray(pts, dtype=np.float64)
    faces = np.asarray(raw_faces, dtype=np.int64)
    valid = (
        (faces[:, 0] != faces[:, 1])
        & (faces[:, 1] != faces[:, 2])
        & (faces[:, 2] != faces[:, 0])
    )
    if not valid.all():
        faces = faces[valid]
        if not len(faces):
            raise ValueError("Degenerate tessellation")
        used, remap = np.unique(faces.ravel(), return_inverse=True)
        verts = verts[used]
        faces = remap.reshape(-1, 3)

    tris = verts[faces]
    cross = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    center = verts.mean(axis=0)
    if float(np.einsum("ij,ij->", tris[:, 0] - center, cross)) <= 0.0:
        faces = faces[:, [0, 2, 1]]

    return write_glb(
        [
            {
                "name": name,
                "points": verts,
                "faces": faces,
                "color": (104, 160, 176) if color is None else color,
                "role": "part",
            }
        ],
        path,
    )


def _read_accessor(doc, bin_data, acc_idx):
    accessors = doc.get("accessors")
    buffer_views = doc.get("bufferViews")
    buffers = doc.get("buffers")
    if (
        not isinstance(accessors, list)
        or not isinstance(buffer_views, list)
        or not isinstance(buffers, list)
        or not (0 <= acc_idx < len(accessors))
    ):
        raise ValueError("Invalid GLB accessor index")
    acc = accessors[acc_idx]
    if not isinstance(acc, dict):
        raise ValueError("Invalid GLB accessor definition")
    view_idx = acc.get("bufferView")
    if type(view_idx) is not int or not (0 <= view_idx < len(buffer_views)):
        raise ValueError("Invalid GLB bufferView index")
    view = buffer_views[view_idx]
    if not isinstance(view, dict) or view.get("buffer") != 0:
        raise ValueError("Invalid GLB bufferView reference")
    view_offset = view.get("byteOffset", 0)
    view_length = view.get("byteLength")
    acc_offset = acc.get("byteOffset", 0)
    count = acc.get("count")
    comp_type = acc.get("componentType")
    acc_type = acc.get("type")
    if (
        type(view_offset) is not int
        or view_offset < 0
        or type(view_length) is not int
        or view_length <= 0
        or type(acc_offset) is not int
        or acc_offset < 0
        or type(count) is not int
        or count <= 0
    ):
        raise ValueError("Invalid GLB accessor bounds")
    buf_len = buffers[0].get("byteLength") if buffers and isinstance(buffers[0], dict) else None
    if type(buf_len) is not int or view_offset + view_length > buf_len or view_offset + view_length > len(bin_data):
        raise ValueError("GLB bufferView exceeds BIN chunk length")

    comp_dtypes = {
        5121: np.dtype("<u1"),
        5123: np.dtype("<u2"),
        5125: np.dtype("<u4"),
        5126: np.dtype("<f4"),
    }
    comp_counts = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
    if comp_type not in comp_dtypes or acc_type not in comp_counts:
        raise ValueError("Unsupported GLB accessor format")
    dtype = comp_dtypes[comp_type]
    ncomp = comp_counts[acc_type]
    elem_bytes = dtype.itemsize * ncomp
    stride = view.get("byteStride")
    if stride is None:
        stride = elem_bytes
    elif type(stride) is not int or stride < elem_bytes or stride % 4 != 0:
        raise ValueError("Invalid GLB bufferView stride")

    total_offset = view_offset + acc_offset
    if total_offset % dtype.itemsize != 0:
        raise ValueError("Unaligned GLB accessor offset")
    needed = (count - 1) * stride + elem_bytes
    if acc_offset + needed > view_length:
        raise ValueError("GLB accessor exceeds bufferView bounds")

    raw = memoryview(bin_data)[total_offset : total_offset + needed]
    if stride == elem_bytes:
        arr = np.frombuffer(raw, dtype=dtype, count=count * ncomp)
    else:
        rows = [
            np.frombuffer(raw[i * stride : i * stride + elem_bytes], dtype=dtype, count=ncomp)
            for i in range(count)
        ]
        arr = np.concatenate(rows)
    return arr.reshape((count, ncomp)) if ncomp > 1 else arr, acc


def inspect_glb(path_or_bytes):
    """Parse and strictly validate a glTF 2.0 binary (.glb)."""
    if isinstance(path_or_bytes, (bytes, bytearray, memoryview)):
        data = bytes(path_or_bytes)
    elif isinstance(path_or_bytes, (str, os.PathLike)):
        data = Path(path_or_bytes).read_bytes()
    else:
        raise ValueError("Expected GLB bytes or path")

    if len(data) < 12:
        raise ValueError("Truncated GLB header")
    try:
        magic, version, total_length = unpack("<4sII", data[:12])
    except StructError as exc:
        raise ValueError("Malformed GLB header") from exc
    if magic != _GLB_MAGIC:
        raise ValueError("Invalid GLB magic header")
    if version != _GLB_VERSION:
        raise ValueError(f"Unsupported GLB version {version}")
    if total_length != len(data) or total_length % 4 != 0:
        raise ValueError("GLB length mismatch or unaligned total length")

    offset = 12
    chunks = []
    while offset < len(data):
        if offset + 8 > len(data):
            raise ValueError("Truncated GLB chunk header")
        chunk_len, chunk_type = unpack("<II", data[offset : offset + 8])
        offset += 8
        if chunk_len % 4 != 0 or offset + chunk_len > len(data):
            raise ValueError("Unaligned or truncated GLB chunk")
        chunks.append((chunk_type, data[offset : offset + chunk_len]))
        offset += chunk_len
    if offset != len(data) or not chunks or chunks[0][0] != _GLB_CHUNK_JSON:
        raise ValueError("Missing or misplaced GLB JSON chunk")

    try:
        doc = json.loads(chunks[0][1].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid GLB JSON chunk") from exc
    if not isinstance(doc, dict):
        raise ValueError("GLB JSON root must be an object")
    asset = doc.get("asset")
    if not isinstance(asset, dict) or not str(asset.get("version", "")).startswith("2."):
        raise ValueError("Unsupported glTF asset version")

    bin_data = b""
    if len(chunks) > 1:
        if chunks[1][0] != _GLB_CHUNK_BIN:
            raise ValueError("Second GLB chunk must be BIN")
        bin_data = chunks[1][1]
    buffers = doc.get("buffers", [])
    if buffers:
        if not isinstance(buffers, list) or not isinstance(buffers[0], dict):
            raise ValueError("Invalid GLB buffers metadata")
        declared = buffers[0].get("byteLength")
        if type(declared) is not int or declared < 0 or declared > len(bin_data):
            raise ValueError("GLB BIN buffer shorter than declared byteLength")

    meshes = doc.get("meshes")
    nodes = doc.get("nodes")
    if not isinstance(meshes, list) or not isinstance(nodes, list):
        raise ValueError("GLB must contain meshes and nodes arrays")

    total_vertices = 0
    total_triangles = 0
    gmin = np.array([np.inf, np.inf, np.inf], dtype=np.float64)
    gmax = np.array([-np.inf, -np.inf, -np.inf], dtype=np.float64)

    for mesh in meshes:
        if not isinstance(mesh, dict) or not isinstance(mesh.get("primitives"), list):
            raise ValueError("Invalid GLB mesh entry")
        for prim in mesh["primitives"]:
            if not isinstance(prim, dict):
                raise ValueError("Invalid GLB primitive")
            attrs = prim.get("attributes")
            if not isinstance(attrs, dict) or "POSITION" not in attrs:
                raise ValueError("GLB primitive missing POSITION attribute")
            pos_idx = attrs["POSITION"]
            if type(pos_idx) is not int:
                raise ValueError("Invalid POSITION accessor index")
            pos, pos_acc = _read_accessor(doc, bin_data, pos_idx)
            if pos_acc.get("componentType") != 5126 or pos_acc.get("type") != "VEC3":
                raise ValueError("GLB POSITION must be VEC3 float32")
            if not np.isfinite(pos).all():
                raise ValueError("Non-finite vertex positions in GLB")
            pos64 = pos.astype(np.float64)
            pmin = pos64.min(axis=0)
            pmax = pos64.max(axis=0)
            gmin = np.minimum(gmin, pmin)
            gmax = np.maximum(gmax, pmax)
            if "min" in pos_acc:
                acc_min = pos_acc["min"]
                if (
                    not isinstance(acc_min, list)
                    or len(acc_min) != 3
                    or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in acc_min)
                    or np.any(pmin < np.asarray(acc_min, dtype=np.float64) - 1e-6)
                ):
                    raise ValueError("Invalid GLB POSITION min bounds")
            if "max" in pos_acc:
                acc_max = pos_acc["max"]
                if (
                    not isinstance(acc_max, list)
                    or len(acc_max) != 3
                    or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in acc_max)
                    or np.any(pmax > np.asarray(acc_max, dtype=np.float64) + 1e-6)
                ):
                    raise ValueError("Invalid GLB POSITION max bounds")

            if "NORMAL" in attrs:
                norm_idx = attrs["NORMAL"]
                if type(norm_idx) is not int:
                    raise ValueError("Invalid NORMAL accessor index")
                normals, norm_acc = _read_accessor(doc, bin_data, norm_idx)
                if (
                    norm_acc.get("componentType") != 5126
                    or norm_acc.get("type") != "VEC3"
                    or len(normals) != len(pos)
                    or not np.isfinite(normals).all()
                ):
                    raise ValueError("Invalid GLB NORMAL attribute")

            total_vertices += len(pos)
            if "indices" in prim:
                idx_id = prim["indices"]
                if type(idx_id) is not int:
                    raise ValueError("Invalid GLB indices accessor index")
                indices, idx_acc = _read_accessor(doc, bin_data, idx_id)
                if (
                    idx_acc.get("type") != "SCALAR"
                    or idx_acc.get("componentType") not in (5121, 5123, 5125)
                    or len(indices) % 3 != 0
                ):
                    raise ValueError("Invalid GLB triangle indices accessor")
                if int(indices.min()) < 0 or int(indices.max()) >= len(pos):
                    raise ValueError("GLB triangle index out of vertex bounds")
                total_triangles += len(indices) // 3
            else:
                total_triangles += len(pos) // 3

    units = "m"
    size_mm = None
    for node in nodes:
        if not isinstance(node, dict):
            continue
        extras = node.get("extras")
        if isinstance(extras, dict) and isinstance(extras.get("cad_workshop_units"), str):
            units = extras["cad_workshop_units"]
            raw_size = extras.get("size_mm")
            if (
                isinstance(raw_size, list)
                and len(raw_size) == 3
                and all(isinstance(v, (int, float)) and math.isfinite(v) for v in raw_size)
            ):
                size_mm = [float(v) for v in raw_size]
            break
    if size_mm is None:
        if total_vertices == 0:
            size_mm = [0.0, 0.0, 0.0]
        else:
            root_scale = nodes[0].get("scale", [1.0, 1.0, 1.0]) if nodes and isinstance(nodes[0], dict) else [1.0, 1.0, 1.0]
            factor = 1.0 if root_scale == [0.001, 0.001, 0.001] else 1000.0
            size_mm = [round(float((hi - lo) * factor), 6) for lo, hi in zip(gmin, gmax)]

    return {
        "version": version,
        "meshes": len(meshes),
        "nodes": len(nodes),
        "vertices": total_vertices,
        "triangles": total_triangles,
        "size_mm": size_mm,
        "units": units,
    }
