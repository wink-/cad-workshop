"""Small write-only IFC4 subset for unrotated projects and swept solids."""

import math
import uuid

from shapely.geometry.polygon import orient

from ..plans.model import check


def guid(key):
    """Encode the 128 bits in IFC's 22-character compressed representation."""
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
    n = uuid.uuid5(uuid.NAMESPACE_URL, "urn:cad-workshop:" + key).int
    return "".join(alphabet[(n >> (6 * i)) & 63] for i in range(21, -1, -1))


def string(value):
    check(value.isascii() and value.isprintable(), "Invalid STEP string")
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def real(number):
    check(math.isfinite(number), "Nonfinite IFC coordinate")
    return f"{number:.10f}".rstrip("0")


def group(values):
    return "(" + ",".join(values) + ")"


BOUND_FIELDS = ("x_min_mm", "y_min_mm", "z_min_mm", "x_max_mm", "y_max_mm", "z_max_mm")


def prism_bounds(face, base, height):
    x, y, u, v = face.bounds
    return (x, y, base), (u, v, base + height)


class Model:
    def __init__(self, project, title, filename):
        self.namespace = f"{project}/{filename}"
        self.filename = filename
        self.lines = []
        self.ids = {}
        self.locations = {}
        self.products = []
        self.rows = []
        self.up = self.direction(0, 0, 1)
        self.origin = self.axes()
        self.context = self.add(
            "IfcGeometricRepresentationContext",
            "$",
            "'Model'",
            "3",
            "0.00001",
            self.origin,
            "$",
        )
        units = self.add(
            "IfcUnitAssignment",
            group(
                [
                    self.add("IfcSIUnit", "*", ".LENGTHUNIT.", ".MILLI.", ".METRE."),
                    self.add("IfcSIUnit", "*", ".AREAUNIT.", "$", ".SQUARE_METRE."),
                    self.add("IfcSIUnit", "*", ".VOLUMEUNIT.", "$", ".CUBIC_METRE."),
                    self.add("IfcSIUnit", "*", ".PLANEANGLEUNIT.", "$", ".RADIAN."),
                ]
            ),
        )
        parent = self.root(
            "IfcProject", "project", title, "$", "$", "$", group([self.context]), units
        )
        self.project_id = self.ids[parent]
        location = "$"
        for entity, name, attrs in (
            ("IfcSite", "Site", ["$"] * 5),
            ("IfcBuilding", project, ["$"] * 3),
            ("IfcBuildingStorey", "Ground floor", ["0."]),
        ):
            location = self.placement(location)
            child = self.root(
                entity, "main", name, "$", location, "$", "$", ".ELEMENT.", *attrs
            )
            self.aggregate(parent, [child])
            parent = child
        self.storey = parent
        self.datum = location

    def add(self, entity, *args):
        ref = f"#{len(self.lines) + 1}"
        self.lines.append(f"{ref}={entity.upper()}{group(args)};")
        return ref

    def root(self, entity, key, name, *args):
        uid = guid(f"{self.namespace}/{entity}/{key}")
        ref = self.add(
            entity, string(uid), "$", string(name) if name else "$", "$", *args
        )
        self.ids[ref] = uid
        return ref

    def aggregate(self, parent, children):
        self.root("IfcRelAggregates", self.ids[parent], None, parent, group(children))

    def point(self, *coords):
        return self.add("IfcCartesianPoint", group(map(real, coords)))

    def direction(self, *coords):
        return self.add("IfcDirection", group(map(real, coords)))

    def axes(self, origin=(0, 0, 0), z="$", x="$"):
        return self.add("IfcAxis2Placement3D", self.point(*origin), z, x)

    def placement(self, relative, axes=None):
        return self.add("IfcLocalPlacement", relative, axes or self.origin)

    def sweep(self, polygon, depth, axes=None):
        check(
            depth > 0
            and polygon.is_valid
            and polygon.area > 0
            and not polygon.interiors,
            "Invalid IFC profile",
        )
        ring = orient(polygon).exterior
        points = [self.point(x, y) for x, y in list(ring.coords)[:-1]]
        path = self.add("IfcPolyline", group([*points, points[0]]))
        profile = self.add("IfcArbitraryClosedProfileDef", ".AREA.", "$", path)
        return self.add(
            "IfcExtrudedAreaSolid", profile, axes or self.origin, self.up, real(depth)
        )

    def shape(self, solids):
        body = self.add(
            "IfcShapeRepresentation",
            self.context,
            "'Body'",
            "'SweptSolid'",
            group(solids),
        )
        return self.add("IfcProductDefinitionShape", "$", "$", group([body]))

    def properties(self, ref, **items):
        """Attach source labels and millimetre lengths directly to a BIM object."""
        props = []
        for name, value in items.items():
            if value == "":
                continue
            if isinstance(value, str):
                typed = f"IFCLABEL({string(value)})"
            else:
                typed = f"IFCLENGTHMEASURE({real(value)})"
            props.append(
                self.add("IfcPropertySingleValue", string(name), "$", typed, "$")
            )
        key = self.ids[ref] + "/source"
        propset = self.root("IfcPropertySet", key, "CADWorkshop", group(props))
        self.root("IfcRelDefinesByProperties", key, None, group([ref]), propset)

    def quantity(self, ref, kind, name, amount):
        qty = self.add("IfcQuantity" + kind, string(name), "$", "$", real(amount), "$")
        key = self.ids[ref]
        qs = self.root(
            "IfcElementQuantity", key, "WorkshopQuantities", "$", group([qty])
        )
        self.root("IfcRelDefinesByProperties", key, None, group([ref]), qs)

    def space(self, room, height, key, number):
        shape = self.shape([self.sweep(room.polygon, height)])
        ref = self.root(
            "IfcSpace",
            key,
            room.name,
            "$",
            self.placement(self.datum),
            shape,
            "$",
            ".ELEMENT.",
            ".INTERNAL.",
            "0.",
        )
        area = room.polygon.area / 1e6
        self.quantity(ref, "Area", "NetFloorArea", area)
        self.row(
            ref,
            "IfcSpace",
            f"room-{number}",
            "room",
            bounds=prism_bounds(room.polygon, 0, height),
            net_m2=real(area),
        )
        return ref

    def row(self, ref, entity, tag, role, bounds=None, **values):
        if bounds:
            values.update(
                zip(BOUND_FIELDS, map(real, (*bounds[0], *bounds[1])), strict=True)
            )
        self.rows.append(
            dict(
                file=self.filename,
                global_id=self.ids[ref],
                ifc_class=entity,
                id=tag,
                role=role,
                **values,
            )
        )

    def element(
        self,
        entity,
        tag,
        role,
        subtype,
        solids=(),
        *,
        key=None,
        volume=None,
        parent=None,
        axes=None,
        contained=True,
        **metadata,
    ):
        location = self.placement(
            self.locations[parent] if parent else self.datum, axes
        )
        shape = self.shape(solids) if solids else "$"
        attrs = (subtype,) if isinstance(subtype, str) else subtype
        ref = self.root(
            entity, key or tag, tag, "$", location, shape, string(tag), *attrs
        )
        self.locations[ref] = location
        if contained:
            self.products.append(ref)
        if volume is not None:
            self.quantity(ref, "Volume", "NetVolume", volume / 1e9)
            metadata["volume_m3"] = real(volume / 1e9)
        self.row(ref, entity, tag, role, **metadata)
        return ref

    def write(self, folder, timestamp):
        self.root(
            "IfcRelContainedInSpatialStructure",
            "ground",
            None,
            group(self.products),
            self.storey,
        )
        check(len(set(self.ids.values())) == len(self.ids), "Duplicate IFC GlobalId")
        content = "\n".join(
            [
                "ISO-10303-21;",
                "HEADER;",
                "FILE_DESCRIPTION(('CAD Workshop concept model'),'2;1');",
                f"FILE_NAME('{self.filename}','{timestamp}',(''),(''),'CAD Workshop','CAD Workshop','');",
                "FILE_SCHEMA(('IFC4'));",
                "ENDSEC;",
                "DATA;",
                *self.lines,
                "ENDSEC;",
                "END-ISO-10303-21;",
                "",
            ]
        )
        path = folder / self.filename
        path.write_bytes(content.encode("ascii"))
        check(path.read_bytes() == content.encode("ascii"), "IFC write check failed")
