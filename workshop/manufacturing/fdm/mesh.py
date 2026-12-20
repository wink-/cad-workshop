"""Principal orientations, solid moments and projected support estimates."""

import math
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import lib3mf
import numpy as np
import shapely
from build123d import GeomType, import_step

from ...exchange import unique_vertices
from ...parts.catalog import require
from ...parts.inspection import CAD_EPS, triangles_3mf

# Source axes for each output XYZ coordinate, with sign. Every determinant is +1.
AXES = {
    "z-up": (1, 2, 3),
    "z-down": (1, -2, -3),
    "x-up": (-3, 2, 1),
    "x-down": (3, 2, -1),
    "y-up": (1, -3, 2),
    "y-down": (1, 3, -2),
}
EPS = 1e-6


def flat_bases(path):
    """A tessellated cylinder can appear to rest on a narrow facet. Check CAD too."""
    body = import_step(path)
    bounds = body.bounding_box()
    supported = set()
    for face in body.faces():
        if face.geom_type != GeomType.PLANE:
            continue
        normal = tuple(face.normal_at())
        axis = int(np.argmax(np.abs(normal)))
        if abs(normal[axis]) < 1 - 1e-10:
            continue
        lower = normal[axis] < 0
        extent = tuple(bounds.min if lower else bounds.max)[axis]
        if abs(tuple(face.center())[axis] - extent) <= CAD_EPS:
            supported.add("xyz"[axis] + ("-up" if lower else "-down"))
    return supported


def small_horizontal_bores(path, matrix, max_diameter_mm=6.0):
    """Count distinct horizontal cylindrical holes <= max_diameter_mm after rotation."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder

    body = import_step(path)
    mat = np.asarray(matrix, dtype=float)
    seen = set()
    for face in body.faces():
        if face.geom_type != GeomType.CYLINDER:
            continue
        surf = BRepAdaptor_Surface(face.wrapped, True)
        if surf.GetType() != GeomAbs_Cylinder:
            continue
        cyl = surf.Cylinder()
        diam = 2.0 * float(cyl.Radius())
        if diam <= 0.01 or diam > max_diameter_mm + 1e-6:
            continue
        axis = cyl.Axis().Direction()
        rot_axis = mat @ np.array([axis.X(), axis.Y(), axis.Z()])
        if abs(float(rot_axis[2])) > 0.05:
            continue
        loc = cyl.Location()
        c = np.array([loc.X(), loc.Y(), loc.Z()])
        u = np.array([axis.X(), axis.Y(), axis.Z()])
        # Project origin onto cylinder axis for deduplicating split faces
        proj = c - np.dot(c, u) * u
        key = (round(diam, 2), tuple(round(float(v), 2) for v in proj), tuple(round(abs(float(v)), 2) for v in u))
        seen.add(key)
    return len(seen)


def moments(triangles):
    """Tetrahedra relative to the box center to limit cancellation far from zero."""
    require(
        0 < len(triangles) <= 250_000 and np.isfinite(triangles).all(),
        "Expected a finite mesh of 1 to 250000 triangles",
    )
    offset = (triangles.min((0, 1)) + triangles.max((0, 1))) / 2
    a, b, c = (triangles - offset).transpose(1, 0, 2)
    areas = np.cross(b - a, c - a) / 2
    require((np.linalg.norm(areas, axis=1) > 1e-10).all(), "Degenerate facet")
    volumes = np.einsum("ij,ij->i", a, areas) / 3
    volume = float(volumes.sum())
    require(volume > 0, "Mesh needs positive signed volume")
    center = offset + np.einsum("i,ij->j", volumes, a + b + c) / (4 * volume)
    return volume, center, areas


def place(triangles, axes, printer):
    """Reserve margin in XY around a centered model with a corner-origin bed."""
    matrix = np.eye(3, dtype=int)[np.abs(axes) - 1] * np.sign(axes)[:, None]
    rotated = triangles @ matrix.T
    span = np.ptp(rotated, axis=(0, 1))
    usable = np.array(printer.build_mm) - [
        2 * printer.margin_mm,
        2 * printer.margin_mm,
        0,
    ]
    yaw = (span[:2] > usable[:2] + EPS).any() and (
        span[1::-1] <= usable[:2] + EPS
    ).all()
    if yaw:
        matrix = matrix[[1, 0, 2]] * [[-1], [1], [1]]
        rotated = triangles @ matrix.T
        span = span[[1, 0, 2]]
    translation = (np.array(printer.build_mm) - span) / 2 - rotated.min((0, 1))
    translation[2] = -rotated[:, :, 2].min()
    return rotated + translation, matrix, translation, 90 if yaw else 0


def masks(mesh, areas, threshold):
    bed = (mesh[:, :, 2] <= EPS).all(axis=1) & (areas[:, 2] < 0)
    limit = math.sin(math.radians(threshold)) + 1e-12
    downward = -areas[:, 2] > np.linalg.norm(areas, axis=1) * limit
    return bed, downward & ~bed


def supports(mesh, areas, overhang):
    """Integrate a gap down to the first surface or bed, in square millimeters × mm."""
    if not overhang.any():
        return 0.0
    faces = mesh[overhang]
    # Three interior samples per triangle. This integrates a linear gap exactly
    # if all three hit the same planar region and no other region intervenes.
    samples = ((faces + faces.mean(axis=1, keepdims=True)) / 2).reshape(-1, 3)
    upward = areas[:, 2] > 1e-12
    origins = mesh[upward, 0]
    normals = areas[upward]
    tree = shapely.STRtree(shapely.polygons(mesh[upward, :, :2]))
    floor = np.zeros(len(samples))
    # Keep ray batches small even on meshes with many overlapping projections.
    batch = min(4096, max(1, 2_000_000 // max(len(origins), 1)))
    for start in range(0, len(samples), batch):
        xyz = samples[start : start + batch]
        ray, hit = tree.query(shapely.points(xyz[:, :2]), predicate="intersects")
        delta = xyz[ray, :2] - origins[hit, :2]
        z = (
            origins[hit, 2]
            - np.einsum("ij,ij->i", delta, normals[hit, :2]) / normals[hit, 2]
        )
        beneath = z < xyz[ray, 2] - EPS
        np.maximum.at(floor, start + ray[beneath], z[beneath])
    gaps = (samples[:, 2] - floor).reshape(-1, 3).mean(axis=1)
    return float(np.dot(gaps, -areas[overhang, 2]))


def balance(mesh, bed, center):
    """Signed distance inside the convex support polygon at Z=0."""
    if not bed.any():
        return 0.0
    hull = shapely.MultiPoint(mesh[bed, :, :2].reshape(-1, 2)).convex_hull
    point = shapely.Point(center[:2])
    distance = hull.boundary.distance(point)
    return distance if hull.contains(point) else -distance


def write(path, mesh):
    """Single solid, fixed ZIP metadata, no slicer settings or inherited attachments."""
    points, ids = unique_vertices(mesh.reshape(-1, 3))
    vertices = "".join(
        f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in points.tolist()
    )
    faces = "".join(
        f'<triangle v1="{i}" v2="{j}" v3="{k}"/>'
        for i, j, k in ids.reshape(-1, 3).tolist()
    )
    files = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>',
        "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
        "3D/3dmodel.model": '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter" xml:lang="en-US"><resources><object id="1" type="model"><mesh>'
        f'<vertices>{vertices}</vertices><triangles>{faces}</triangles></mesh></object></resources><build><item objectid="1"/></build></model>',
    }
    with ZipFile(path, "w", allowZip64=False) as archive:
        for filename, body in files.items():
            archive.writestr(
                ZipInfo(filename),
                '<?xml version="1.0" encoding="utf-8"?>' + body,
                compress_type=ZIP_DEFLATED,
            )


def verify(path, original, matrix, translation, printer):
    """Read coordinates separately and ask the native 3MF library about topology."""
    try:
        model = lib3mf.get_wrapper().CreateModel()
        reader = model.QueryReader("3mf")
        reader.SetStrictModeActive(True)
        reader.ReadFromFile(str(path))
        objects = model.GetMeshObjects()
        require(objects.MoveNext(), "3MF contains no mesh")
        obj = objects.GetCurrentMeshObject()
        require(
            obj.IsValid() and obj.IsManifoldAndOriented() and not objects.MoveNext(),
            "3MF must contain one closed, oriented mesh",
        )
    except lib3mf.ELib3MFException as exc:
        raise ValueError("Invalid oriented 3MF") from exc
    actual = triangles_3mf(path)
    require(
        actual.shape == original.shape
        and np.array_equal(matrix.T @ matrix, np.eye(3))
        and np.linalg.det(matrix) == 1
        and np.allclose((actual - translation) @ matrix, original, rtol=0, atol=EPS),
        "3MF failed rigid transform read-back",
    )
    low, high = actual.min((0, 1)), actual.max((0, 1))
    margin = printer.margin_mm
    require(
        abs(low[2]) <= EPS
        and (low[:2] >= margin - EPS).all()
        and (high <= np.array(printer.build_mm) - [margin, margin, 0] + EPS).all()
        and np.allclose((low + high)[:2], printer.build_mm[:2], atol=EPS, rtol=0),
        "3MF placement exceeds usable bed or is off center",
    )
    require(
        math.isclose(
            moments(actual)[0], moments(original)[0], rel_tol=1e-8, abs_tol=EPS
        ),
        "Oriented mesh volume changed",
    )
    return actual
