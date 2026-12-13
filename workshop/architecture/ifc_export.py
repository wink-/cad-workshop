"""IFC4 project builder for the common architectural extrusion model."""

import base64
import hashlib
import json
import tomllib
import uuid
import zlib
from collections import defaultdict

import ifcopenshell
import numpy as np

from ..parts.catalog import require

SNAPSHOT = "CADWorkshop_Design"
ATTRIBUTES = "CADWorkshop_Element"
MAX_SOURCE = 8 * 1024 * 1024
CLASSES = {
    "wall": ("IfcWall", "NOTDEFINED"),
    "partition": ("IfcWall", "PARTITIONING"),
    "roof-infill": ("IfcWall", "NOTDEFINED"),
    "slab": ("IfcSlab", "FLOOR"),
    "deck": ("IfcSlab", "FLOOR"),
    "porch": ("IfcSlab", "FLOOR"),
    "foundation": ("IfcFooting", "NOTDEFINED"),
    "roof": ("IfcRoof", "NOTDEFINED"),
    "porch-roof": ("IfcRoof", "NOTDEFINED"),
    "porch-post": ("IfcColumn", "COLUMN"),
    "porch-beam": ("IfcBeam", "BEAM"),
    "stair-riser": ("IfcPlate", "NOTDEFINED"),
    "stair-tread": ("IfcPlate", "NOTDEFINED"),
    "stair-stringer": ("IfcMember", "STRINGER"),
    "railing-post": ("IfcMember", "POST"),
    "handrail": ("IfcRailing", "HANDRAIL"),
    "guard": ("IfcRailing", "GUARDRAIL"),
    "window": ("IfcWindow", "WINDOW"),
    "door": ("IfcDoor", "DOOR"),
    "overhead-door": ("IfcDoor", "DOOR"),
    "electrical-fixture": ("IfcElectricAppliance", "NOTDEFINED"),
    "electrical-route": ("IfcCableSegment", "NOTDEFINED"),
    "plumbing-fixture": ("IfcSanitaryTerminal", "NOTDEFINED"),
    "plumbing-route": ("IfcPipeSegment", "NOTDEFINED"),
}


FIXTURES = {
    "panel": ("IfcElectricDistributionBoard", "DISTRIBUTIONBOARD"),
    "junction": ("IfcJunctionBox", "POWER"),
    "outlet": ("IfcOutlet", "POWEROUTLET"),
    "switch": ("IfcSwitchingDevice", "NOTDEFINED"),
    "light": ("IfcLightFixture", "NOTDEFINED"),
    "sink": ("IfcSanitaryTerminal", "SINK"),
    "toilet": ("IfcSanitaryTerminal", "TOILETPAN"),
    "shower": ("IfcSanitaryTerminal", "SHOWER"),
    "manifold": ("IfcPipeFitting", "JUNCTION"),
    "cleanout": ("IfcPipeFitting", "NOTDEFINED"),
    "water-heater": ("IfcBoiler", "WATER"),
}


def classification(element):
    if (
        element.role in ("electrical-fixture", "plumbing-fixture")
        and element.props.get("kind") in FIXTURES
    ):
        return FIXTURES[element.props["kind"]]
    if element.role == "foundation" and element.props.get("type") == "strip":
        return "IfcFooting", "STRIP_FOOTING"
    if element.role == "roof":
        style = element.props.get("style")
        shape = {
            "hip": "HIP_ROOF",
            "gable": "GABLE_ROOF",
            "lean-to": "SHED_ROOF",
            "gambrel": "GAMBREL_ROOF",
        }
        if style in shape:
            return "IfcRoof", shape[style]
    return CLASSES.get(element.role, ("IfcBuildingElementProxy", "NOTDEFINED"))


def guid(name, kind, key):
    data = f"urn:cad-workshop:architecture/{name}/{kind}/{key}"
    return ifcopenshell.guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, data).hex)


def properties(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def snapshot(model):
    raw = model.source or properties(model.data).encode("utf8")
    require(len(raw) <= MAX_SOURCE, "Architecture source exceeds 8 MiB")
    if model.source:
        require(
            tomllib.loads(raw.decode("utf-8-sig")) == model.data,
            "IFC snapshot does not match the architecture design",
        )
    encoded = base64.b64encode(zlib.compress(raw)).decode("ascii")
    chunks = [encoded[i : i + 12000] for i in range(0, len(encoded), 12000)]
    return {
        "Format": "toml-v1" if model.source else "json-v1",
        "SHA256": hashlib.sha256(raw).hexdigest(),
        "Chunks": len(chunks),
        **{f"Data{i:04d}": chunk for i, chunk in enumerate(chunks)},
    }


def terrain(model):
    if "site" not in model.data:
        return []
    from . import site

    return site.terrain(model)


class Builder:
    def __init__(self, model):
        self.name = model.data["name"]
        self.file = ifcopenshell.file(schema="IFC4")
        self.file.header.file_name.name = "model.ifc"
        self.file.header.file_name.originating_system = "CAD Workshop"
        self.origin = self.axes((0, 0, 0))
        self.context = self.file.createIfcGeometricRepresentationContext(
            None, "Model", 3, 1e-5, self.origin, None
        )
        units = self.file.createIfcUnitAssignment(
            [
                self.file.createIfcSIUnit(None, "LENGTHUNIT", "MILLI", "METRE"),
                self.file.createIfcSIUnit(None, "AREAUNIT", None, "SQUARE_METRE"),
                self.file.createIfcSIUnit(None, "VOLUMEUNIT", None, "CUBIC_METRE"),
                self.file.createIfcSIUnit(None, "PLANEANGLEUNIT", None, "RADIAN"),
            ]
        )
        self.project = self.root(
            "IfcProject",
            "root",
            Name=self.name,
            RepresentationContexts=[self.context],
            UnitsInContext=units,
        )
        self.site = self.spatial("IfcSite", self.project, "Site")
        self.aggregate(self.project, [self.site])
        self.building = self.spatial("IfcBuilding", self.site, self.name)
        self.aggregate(self.site, [self.building])
        self.pset(self.building, SNAPSHOT, snapshot(model))
        self.storeys = {
            key: self.spatial("IfcBuildingStorey", self.building, key, level.z)
            for key, level in model.levels.items()
        }
        self.aggregate(self.building, list(self.storeys.values()))
        self.map_site(model)

    def root(self, entity, key, **attrs):
        return self.file.create_entity(
            entity, GlobalId=guid(self.name, entity, key), **attrs
        )

    def axes(self, point, z=None, x=None):
        return self.file.createIfcAxis2Placement3D(
            self.file.createIfcCartesianPoint(tuple(map(float, point))),
            self.direction(z) if z is not None else None,
            self.direction(x) if x is not None else None,
        )

    def direction(self, vector):
        return self.file.createIfcDirection(tuple(map(float, vector)))

    def spatial(self, entity, parent, name, z=None):
        attrs = {}
        if z is not None:
            attrs["Elevation"] = float(z)
        rel = getattr(parent, "ObjectPlacement", None)
        placement = self.file.createIfcLocalPlacement(rel, self.axes((0, 0, z or 0)))
        return self.root(
            entity,
            name,
            Name=name,
            CompositionType="ELEMENT",
            ObjectPlacement=placement,
            **attrs,
        )

    def aggregate(self, parent, children):
        self.root(
            "IfcRelAggregates",
            parent.GlobalId,
            RelatingObject=parent,
            RelatedObjects=children,
        )

    def pset(self, product, name, fields):
        props = []
        for key, value in fields.items():
            type_name = {
                bool: "IfcBoolean",
                int: "IfcInteger",
                float: "IfcReal",
                str: "IfcText",
            }[type(value)]
            props.append(
                self.file.createIfcPropertySingleValue(
                    key, None, self.file.create_entity(type_name, value), None
                )
            )
        ref = product.GlobalId + "/" + name
        group = self.root("IfcPropertySet", ref, Name=name, HasProperties=props)
        self.root(
            "IfcRelDefinesByProperties",
            ref,
            RelatedObjects=[product],
            RelatingPropertyDefinition=group,
        )

    def shape(self, item, kind):
        rep = self.file.createIfcShapeRepresentation(self.context, "Body", kind, [item])
        return self.file.createIfcProductDefinitionShape(None, None, [rep])

    def map_site(self, model):
        survey = model.data.get("site", {})
        if survey.get("epsg") and survey.get("origin_m"):
            crs = self.file.create_entity(
                "IfcProjectedCRS",
                Name=f"EPSG:{survey['epsg']}",
                MapUnit=self.file.createIfcSIUnit(None, "LENGTHUNIT", None, "METRE"),
            )
            self.file.createIfcMapConversion(
                self.context, crs, *map(float, survey["origin_m"]), 1.0, 0.0, 0.001
            )
        triangles = terrain(model)
        if triangles:
            lookup = {}
            indices = []
            for t in triangles:
                indices.append(
                    [
                        lookup.setdefault(tuple(map(float, p)), len(lookup) + 1)
                        for p in t
                    ]
                )
            vertices = self.file.createIfcCartesianPointList3D(list(lookup))
            surface = self.file.createIfcTriangulatedFaceSet(
                vertices, None, False, indices, None
            )
            self.site.Representation = self.shape(surface, "Tessellation")

    def sweep(self, e, storey):
        # Profiles live in a right-handed plane. Express the sweep in that
        # basis as well: vertical thickness on a sloped facet is oblique.
        points = np.asarray(e.bottom, dtype=float)
        edge = points[1] - points[0]
        x = edge / np.linalg.norm(edge)
        z = e.area_vector / np.linalg.norm(e.area_vector)
        if np.dot(z, e.vector) < 0:
            z = -z
        y = np.cross(z, x)
        x = np.cross(y, z)
        local = (points - points[0]) @ np.column_stack((x, y))
        if np.dot(e.area_vector, z) < 0:
            local = local[::-1]
        ring = [self.file.createIfcCartesianPoint(tuple(map(float, p))) for p in local]
        line = self.file.createIfcPolyline([*ring, ring[0]])
        profile = self.file.createIfcArbitraryClosedProfileDef("AREA", None, line)
        length = float(np.linalg.norm(e.vector))
        direction = self.direction((np.array([x, y, z]) @ e.vector) / length)
        solid = self.file.createIfcExtrudedAreaSolid(
            profile, self.origin, direction, length
        )
        offset = points[0] - [0, 0, storey.Elevation]
        placement = self.file.createIfcLocalPlacement(
            storey.ObjectPlacement, self.axes(offset, z, x)
        )
        return placement, self.shape(solid, "SweptSolid")

    def element(self, e):
        storey = self.storeys[e.level]
        location, rep = self.sweep(e, storey)
        kind, subtype = classification(e)
        attrs = {}
        if kind in ("IfcWindow", "IfcDoor"):
            x, y, z, u, v, h = e.bounds
            attrs.update(
                OverallWidth=float(max(u - x, v - y)), OverallHeight=float(h - z)
            )
        product = self.root(
            kind,
            e.id,
            Name=e.id,
            Tag=e.id,
            ObjectType=e.role,
            ObjectPlacement=location,
            Representation=rep,
            PredefinedType=subtype,
            **attrs,
        )
        # Expose simple fields in BIM inspectors and retain compound values losslessly.
        data = {
            "Role": e.role,
            "Level": e.level,
            "Material": e.material,
            "Properties": properties(e.props),
        }
        for key, value in e.props.items():
            if type(value) in (bool, int, float, str):
                data["Design." + key] = value
        self.pset(product, ATTRIBUTES, data)
        return product


def write(path, model):
    require(
        model.levels and model.elements, "IFC requires at least one storey and element"
    )
    builder = Builder(model)
    materials = defaultdict(list)
    contents = defaultdict(list)
    for e in model.elements:
        product = builder.element(e)
        materials[e.material].append(product)
        contents[e.level].append(product)
    for key, items in contents.items():
        builder.root(
            "IfcRelContainedInSpatialStructure",
            key,
            RelatingStructure=builder.storeys[key],
            RelatedElements=items,
        )
    for name, items in materials.items():
        material = builder.file.create_entity("IfcMaterial", Name=name)
        builder.root(
            "IfcRelAssociatesMaterial",
            name,
            RelatedObjects=items,
            RelatingMaterial=material,
        )
    builder.file.write(path)
