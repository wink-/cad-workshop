"""CAD exchange helpers shared by the workshop and the reference shed."""

from pathlib import Path
from struct import pack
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


def write_3mf_and_stl(shape, path_3mf, path_stl, linear=0.004, angular=0.12):
    """Tessellate once and export classic non-ZIP64 3MF and vectorized binary STL."""
    pts, raw_faces = tessellate_shape(shape, linear, angular, relative=False)
    if not pts or not raw_faces:
        raise ValueError("Empty tessellation")
    raw_verts = np.asarray(pts, dtype=np.float64)
    vertices, inverse = unique_vertices(np.round(raw_verts, 6))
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

    lengths = np.linalg.norm(cross, axis=1, keepdims=True)
    normals = np.divide(cross, lengths, out=np.zeros_like(cross), where=lengths > 0)
    stl = np.zeros(len(faces), dtype=_STL_DTYPE)
    stl["normal"] = normals.astype(np.float32)
    stl["vertices"] = tris.astype(np.float32)
    with Path(path_stl).open("wb") as stream:
        stream.write(_STL_HEADER)
        stream.write(pack("<I", len(faces)))
        stl.tofile(stream)
