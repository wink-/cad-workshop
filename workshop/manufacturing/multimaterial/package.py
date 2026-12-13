"""One 3MF Core build item with two registered, material-assigned components."""

from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

import lib3mf
import numpy as np

from ...parts.catalog import require
from .partition import indexed

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
MODEL = "3D/3dmodel.model"
TYPES = b"""<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>"""
RELATIONSHIPS = b"""<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="r1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" Target="/3D/3dmodel.model"/>
</Relationships>"""
ROLES = ("Base", "Cap")


def _property(material):
    return {
        "name": material["polymer"] + " - " + material["name"],
        "displaycolor": material["color"],
    }


def write(path, materials, meshes):
    root = ET.Element(
        "model", {"xmlns": CORE, "unit": "millimeter", "xml:lang": "en-US"}
    )
    resources = ET.SubElement(root, "resources")
    group = ET.SubElement(resources, "basematerials", id="1")
    for material in materials:
        ET.SubElement(group, "base", _property(material))
    for i, (role, body) in enumerate(zip(ROLES, meshes, strict=True)):
        obj = ET.SubElement(
            resources,
            "object",
            id=str(i + 2),
            name=role,
            type="model",
            pid="1",
            pindex=str(i),
        )
        mesh = ET.SubElement(obj, "mesh")
        vertices, faces = indexed(body)
        points = ET.SubElement(mesh, "vertices")
        for x, y, z in vertices.tolist():
            ET.SubElement(points, "vertex", x=str(x), y=str(y), z=str(z))
        triangles = ET.SubElement(mesh, "triangles")
        for a, b, c in faces.tolist():
            ET.SubElement(triangles, "triangle", v1=str(a), v2=str(b), v3=str(c))
    obj = ET.SubElement(
        resources, "object", id="4", name="Two material print", type="model"
    )
    assembly = ET.SubElement(obj, "components")
    ET.SubElement(assembly, "component", objectid="2")
    ET.SubElement(assembly, "component", objectid="3")
    ET.SubElement(ET.SubElement(root, "build"), "item", objectid="4")
    with ZipFile(path, "w", ZIP_DEFLATED, allowZip64=False) as archive:
        archive.writestr("[Content_Types].xml", TYPES)
        archive.writestr("_rels/.rels", RELATIONSHIPS)
        archive.writestr(
            MODEL, ET.tostring(root, encoding="utf-8", xml_declaration=True)
        )


def _read_mesh(obj):
    mesh = obj.find("{*}mesh")
    require(
        mesh is not None and len(obj) == 1 and len(mesh) == 2,
        "Expected one mesh per body",
    )
    points = mesh.findall("{*}vertices/{*}vertex")
    faces = mesh.findall("{*}triangles/{*}triangle")
    require(
        points and faces and all(set(f.attrib) == {"v1", "v2", "v3"} for f in faces),
        "Missing mesh data or unexpected material override",
    )
    vertices = np.array([[float(p.attrib[axis]) for axis in "xyz"] for p in points])
    indices = np.array([[int(f.attrib[k]) for k in ("v1", "v2", "v3")] for f in faces])
    require(
        np.isfinite(vertices).all()
        and len(np.unique(vertices, axis=0)) == len(vertices)
        and indices.min() == 0
        and indices.max() == len(vertices) - 1
        and len(np.unique(indices)) == len(vertices),
        "Invalid 3MF vertices or triangle references",
    )
    # Single-precision readers must also retain distinct vertex positions.
    require(
        len(np.unique(vertices.astype(np.float32), axis=0)) == len(vertices),
        "Body vertices collapse in a single-precision reader. Change cap_mm or move the drawing closer to the origin.",
    )
    return vertices[indices]


def _check_reader(path, materials):
    """In addition to XML inspection, use the independent 3MF implementation."""
    wrapper = lib3mf.get_wrapper()
    model = wrapper.CreateModel()
    reader = model.QueryReader("3mf")
    reader.SetStrictModeActive(True)
    reader.ReadFromBuffer(path.read_bytes())
    it = model.GetMeshObjects()
    require(
        reader.GetWarningCount() == 0
        and model.GetUnit() == lib3mf.ModelUnit.MilliMeter
        and model.GetBuildItems().Count() == 1
        and model.GetComponentsObjects().Count() == 1
        and model.GetBaseMaterialGroups().Count() == 1
        and it.Count() == 2,
        "lib3mf did not recover the expected assembly",
    )
    groups = model.GetBaseMaterialGroups()
    require(groups.MoveNext(), "Missing 3MF material group")
    group = groups.GetCurrentBaseMaterialGroup()
    expected = dict(zip(ROLES, materials, strict=True))
    while it.MoveNext():
        mesh = it.GetCurrentMeshObject()
        resource, prop, assigned = mesh.GetObjectLevelProperty()
        require(
            mesh.IsValid()
            and mesh.IsManifoldAndOriented()
            and assigned
            and resource == group.GetUniqueResourceID(),
            "lib3mf found an invalid, unassigned or open print mesh",
        )
        # lib3mf returns property IDs, not the file's zero-based indices.
        material = expected.pop(mesh.GetName())
        rgba = bytes(wrapper.ColorToRGBA(group.GetDisplayColor(prop)))
        require(
            group.GetName(prop) == _property(material)["name"]
            and rgba == bytes.fromhex(material["color"][1:] + "FF"),
            "lib3mf material or display color mismatch",
        )
    require(not expected, "Missing 3MF body")


def read(path, materials):
    try:
        with ZipFile(path) as archive:
            require(
                len(archive.namelist()) == 3
                and archive.read("[Content_Types].xml") == TYPES
                and archive.read("_rels/.rels") == RELATIONSHIPS,
                "Unexpected 3MF package structure",
            )
            root = ET.fromstring(archive.read(MODEL))
        require(
            root.tag == "{" + CORE + "}model"
            and root.get("unit") == "millimeter"
            and all("transform" not in item.attrib for item in root.iter()),
            "3MF model units or registration changed",
        )
        resources = root.find("{*}resources")
        items = root.findall("{*}build/{*}item")
        require(
            resources is not None
            and len(resources) == 4
            and [node.attrib for node in items] == [{"objectid": "4"}],
            "Expected a single two-body assembly in the build",
        )
        group = resources.find("{*}basematerials")
        require(
            group is not None
            and group.get("id") == "1"
            and [item.attrib for item in group.findall("{*}base")]
            == [_property(m) for m in materials],
            "3MF material names or colors changed",
        )
        objects = resources.findall("{*}object")
        require(
            len(objects) == 3
            and objects[-1].get("id") == "4"
            and objects[-1].get("type") == "model"
            and [c.attrib for c in objects[-1].findall("{*}components/{*}component")]
            == [{"objectid": "2"}, {"objectid": "3"}],
            "3MF components must reference the base and cap",
        )
        meshes = []
        for i, role in enumerate(ROLES):
            obj = objects[i]
            require(
                obj.attrib
                == {
                    "id": str(i + 2),
                    "name": role,
                    "type": "model",
                    "pid": "1",
                    "pindex": str(i),
                },
                "Unexpected 3MF body or material assignment",
            )
            meshes.append(_read_mesh(obj))
        _check_reader(path, materials)
        return tuple(meshes)
    except (
        BadZipFile,
        ET.ParseError,
        KeyError,
        OverflowError,
        lib3mf.ELib3MFException,
    ) as exc:
        raise ValueError("Invalid multimaterial 3MF package") from exc
