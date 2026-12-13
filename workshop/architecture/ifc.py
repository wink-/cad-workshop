"""IFC exchange. Keep external geometry separate from an editable native snapshot."""

import base64
import hashlib
import json
import math
import re
import tomllib
import zlib
from collections import Counter
from pathlib import Path

import ifcopenshell
import numpy as np
from ifcopenshell import geom
from ifcopenshell.util import element, placement, shape, unit

from ..parts.catalog import require
from .ifc_export import (
    ATTRIBUTES,
    MAX_SOURCE,
    SNAPSHOT,
    classification,
    guid,
    properties,
    terrain,
    write,
)

__all__ = ["read", "read_meshes", "source_bytes", "verify", "write"]


def _open(path):
    path = Path(path)
    with path.open("rb") as stream:
        require(b"ISO-10303-21;" in stream.read(512), "Expected an IFC STEP file")
    try:
        f = ifcopenshell.open(path, format=".ifc")
    except (ifcopenshell.Error, RuntimeError, TypeError) as exc:
        raise ValueError("Could not decode IFC STEP data") from exc
    require(len(f.by_type("IfcProject")) == 1, "Expected one IFC project")
    return f


def _snapshot(f):
    sets = [pset for pset in f.by_type("IfcPropertySet") if pset.Name == SNAPSHOT]
    if not sets:
        return None, None, None
    require(len(sets) == 1, "Duplicate IFC design snapshots")
    try:
        info = element.get_property_definition(sets[0])
        count = info["Chunks"]
        require(
            type(count) is int and 1 <= count <= 1024, "Invalid IFC design chunk count"
        )
        payload = "".join(info[f"Data{i:04d}"] for i in range(count))
        require(len(payload) < MAX_SOURCE * 2, "IFC design snapshot too large")
        inflater = zlib.decompressobj()
        data = inflater.decompress(
            base64.b64decode(payload, validate=True), MAX_SOURCE + 1
        )
        require(
            len(data) <= MAX_SOURCE
            and inflater.eof
            and not inflater.unused_data
            and hashlib.sha256(data).hexdigest() == info["SHA256"],
            "IFC design digest mismatch",
        )
        encoding = info["Format"]
        require(encoding in ("toml-v1", "json-v1"), "Unknown IFC design version")
        design = (
            tomllib.loads(data.decode("utf-8-sig"))
            if encoding == "toml-v1"
            else json.loads(data)
        )
        require(
            isinstance(design, dict) and design.get("kind") == "architecture",
            "Invalid IFC design payload",
        )
    except (
        KeyError,
        TypeError,
        zlib.error,
        AttributeError,
        UnicodeError,
        RecursionError,
    ) as exc:
        raise ValueError("Corrupt IFC design snapshot") from exc
    return design, data if encoding == "toml-v1" else None, info["SHA256"]


def source_bytes(path):
    """Original TOML (including comments), if this file carries a native snapshot."""
    return _snapshot(_open(path))[1]


def _settings():
    settings = geom.settings()
    settings.set("use-world-coords", True)
    settings.set("weld-vertices", True)
    return settings


def _geometry(settings, product):
    # IfcOpenShell returns SI coordinates including the entire placement chain.
    # Keep the parent shape alive until all arrays have been copied.
    result = geom.create_shape(settings, product)
    require(result is not None, "No IFC body")
    points = shape.get_vertices(result.geometry) * 1000
    faces = shape.get_faces(result.geometry).copy()
    edges = shape.get_edges(result.geometry).copy()
    require(
        len(points) > 0
        and len(faces) > 0
        and np.isfinite(points).all()
        and faces.min() >= 0
        and faces.max() < len(points),
        "Invalid IFC triangle data",
    )
    return points, faces, edges


def _bounds(points):
    return np.concatenate((points.min(axis=0), points.max(axis=0)))


def _volume(points, faces):
    # Translate to limit cancellation with large world coordinates.
    a, b, c = (points[faces] - points[0]).transpose(1, 0, 2)
    return abs(float(np.einsum("ij,ij", a, np.cross(b, c))) / 6)


def _level_name(level):
    return level.Name or level.GlobalId


def _material(product):
    return ", ".join(
        dict.fromkeys(m.Name for m in element.get_materials(product) if m and m.Name)
    )


def _objects(f):
    """Openings already cut their host through the IFC geometry engine."""
    return [p for p in f.by_type("IfcElement") if not p.is_a("IfcFeatureElement")]


def _key(product):
    return getattr(product, "Tag", None) or product.GlobalId or f"ifc-{product.id()}"


def _metadata(product):
    attrs = element.get_pset(product, ATTRIBUTES)
    if attrs:
        return attrs.get("Role"), json.loads(attrs.get("Properties", "{}"))
    # External sets may include other entities. Keep scalar properties only.
    props = {}
    for group, data in element.get_psets(product).items():
        values = {
            k: v
            for k, v in data.items()
            if k != "id"
            and (type(v) in (str, int, bool) or type(v) is float and math.isfinite(v))
        }
        if values:
            props[group] = values
    return product.is_a(), props


def _units(f):
    measure = unit.get_project_unit(f, "LENGTHUNIT")
    require(measure, "IFC has no declared length unit")
    scale = unit.calculate_unit_scale(f) * 1000
    require(math.isfinite(scale) and scale > 0, "Invalid IFC length scale")
    display = {1.0: "mm", 10.0: "cm", 1000.0: "m", 25.4: "in", 304.8: "ft"}
    return display.get(round(scale, 8), measure.Name), float(scale)


def _levels(f, scale):
    result = []
    for level in f.by_type("IfcBuildingStorey"):
        z = (
            placement.get_local_placement(level.ObjectPlacement)[2, 3]
            if level.ObjectPlacement
            else level.Elevation or 0.0
        )
        result.append(
            {
                "id": _level_name(level),
                "global_id": level.GlobalId,
                "z_mm": round(float(z) * scale, 6),
            }
        )
    return sorted(result, key=lambda x: (x["z_mm"], x["id"]))


def _map(f):
    if f.schema.startswith("IFC2"):
        return None
    maps = f.by_type("IfcMapConversion")
    if not maps:
        return None
    m = maps[0]
    system = m.TargetCRS
    return {
        "crs": system.Name,
        "origin": [m.Eastings, m.Northings, m.OrthogonalHeight],
        "scale": m.Scale if m.Scale is not None else 1.0,
        "x_axis": [
            m.XAxisAbscissa if m.XAxisAbscissa is not None else 1.0,
            m.XAxisOrdinate or 0.0,
        ],
        "map_unit": getattr(getattr(system, "MapUnit", None), "Name", None),
    }


def _mesh(product, key, role, points, faces, edges):
    # The existing offline viewer embeds JSON into script text.
    safe = lambda s: re.sub(r"[<>&\x00-\x1f]", " ", str(s))
    return {
        "id": safe(key),
        "role": safe(role),
        "detail": safe(f"{product.is_a()} / {product.Name or key}"),
        "points": points.round(6).tolist(),
        "faces": faces.tolist(),
        "edges": edges.tolist(),
    }


def _inspect(f, collect):
    design, _, digest = _snapshot(f)
    units, scale = _units(f)
    settings = _settings()
    records = []
    surfaces = []
    meshes = []
    warnings = []
    bounds = []
    triangles = 0
    ids = set()
    sites = [s for s in f.by_type("IfcSite") if s.Representation]
    for item in [*_objects(f), *sites]:
        key = _key(item)
        if key in ids:
            key = f"{key}-{item.id()}"
        ids.add(key)
        level = element.get_container(item, ifc_class="IfcBuildingStorey")
        role, props = _metadata(item)
        row = {
            "id": key,
            "global_id": item.GlobalId,
            "ifc_class": item.is_a(),
            "name": item.Name,
            "level": _level_name(level) if level else None,
            "role": role,
            "material": _material(item),
            "props": props,
            "bounds_mm": None,
            "triangles": 0,
        }
        if item.Representation:
            try:
                points, faces, edges = _geometry(settings, item)
            except (RuntimeError, ValueError, TypeError, IndexError) as exc:
                warnings.append(f"No usable body for {key} ({type(exc).__name__})")
            else:
                row["bounds_mm"] = _bounds(points).round(6).tolist()
                row["triangles"] = len(faces)
                bounds.append(row["bounds_mm"])
                triangles += len(faces)
                if collect:
                    meshes.append(_mesh(item, key, role, points, faces, edges))
        (surfaces if item.is_a("IfcSite") else records).append(row)
    extent = None
    if bounds:
        extent = _bounds(np.array(bounds).reshape(-1, 3)).tolist()
    missing = len(records) + len(surfaces) - len(bounds)
    if missing:
        warnings.append(f"{missing} objects without viewable surfaces")
    report = {
        "schema": f.schema,
        "units": units,
        "unit_scale_mm": scale,
        "project": f.by_type("IfcProject")[0].Name,
        "native": design is not None,
        "source_sha256": digest,
        "map_conversion": _map(f),
        "levels": _levels(f, scale),
        "elements": records,
        "site_surfaces": surfaces,
        "classes": dict(Counter(r["ifc_class"] for r in records)),
        "geometry": {
            "shapes": len(bounds),
            "triangles": triangles,
            "bounds_mm": extent,
            "units": "mm",
        },
        "warnings": warnings,
    }
    return design, report, meshes


def read(path):
    """Read a local IFC as data only. Verify a returned native design before editing."""
    design, report, _ = _inspect(_open(path), False)
    return design, report


def read_meshes(path):
    return _inspect(_open(path), True)[2]


def _triangles(faces):
    # The kernel can reorder faces and change the first vertex. Compare each
    # oriented cycle independent of its start, keeping triangle adjacency.
    def cycle(face):
        p = [tuple(round(float(x), 6) for x in point) for point in face]
        return min(p, p[1:] + p[:1], p[2:] + p[:2])

    return sorted(map(cycle, faces))


def _verify_site(f, model, settings):
    (site,) = f.by_type("IfcSite")
    expected = terrain(model)
    require(bool(site.Representation) == bool(expected), "Unexpected IFC site surface")
    if expected:
        points, faces, _ = _geometry(settings, site)
        require(
            len(faces) == len(expected)
            and np.allclose(
                _triangles(points[faces]), _triangles(expected), atol=0.001, rtol=0
            ),
            "Incorrect IFC terrain",
        )
    survey = model.data.get("site", {})
    coords = _map(f)
    if survey.get("epsg"):
        require(
            coords
            and coords["crs"] == f"EPSG:{survey['epsg']}"
            and coords["map_unit"] == "METRE"
            and coords["scale"] == 0.001
            and coords["x_axis"] == [1.0, 0.0]
            and math.dist(coords["origin"], survey["origin_m"]) < 1e-6,
            "Incorrect IFC map conversion",
        )
    else:
        require(coords is None, "Unexpected IFC map conversion")
    return len(expected)


def verify(path, model):
    """Verify identities, classes, placement, quantities and every re-opened body."""
    f = _open(path)
    require(
        f.schema == "IFC4" and _units(f) == ("mm", 1.0), "Expected IFC4 in millimetres"
    )
    design, source, digest = _snapshot(f)
    require(
        design == model.data and (not model.source or source == model.source),
        "Mismatch between IFC snapshot and design",
    )
    name = model.data["name"]
    project = f.by_type("IfcProject")[0]
    require(
        project.Name == name and project.GlobalId == guid(name, "IfcProject", "root"),
        "Incorrect IFC project identity",
    )
    (site,) = f.by_type("IfcSite")
    (building,) = f.by_type("IfcBuilding")
    storeys = f.by_type("IfcBuildingStorey")
    require(
        len(storeys) == len(model.levels)
        and element.get_aggregate(site) == project
        and element.get_aggregate(building) == site
        and all(element.get_aggregate(s) == building for s in storeys)
        and element.get_pset(building, SNAPSHOT, "SHA256") == digest,
        "IFC spatial hierarchy or design association changed",
    )
    ids = [r.GlobalId for r in f.by_type("IfcRoot")]
    require(len(set(ids)) == len(ids), "Duplicate IFC GlobalId")
    levels = {s["id"]: s for s in _levels(f, 1.0)}
    require(set(levels) == set(model.levels), "Incorrect IFC storeys")
    for key, level in model.levels.items():
        require(
            abs(levels[key]["z_mm"] - level.z) < 0.001
            and levels[key]["global_id"] == guid(name, "IfcBuildingStorey", key),
            f"Wrong IFC storey at {key}",
        )
    products = {item.GlobalId: item for item in _objects(f)}
    require(len(products) == len(model.elements), "IFC element count mismatch")
    settings = _settings()
    for e in model.elements:
        kind, subtype = classification(e)
        item = products.get(guid(name, kind, e.id))
        require(
            item
            and item.is_a() == kind
            and item.Tag == e.id
            and item.Name == e.id
            and item.ObjectType == e.role
            and item.PredefinedType == subtype,
            f"Incorrect IFC element for {e.id}",
        )
        level = element.get_container(item, ifc_class="IfcBuildingStorey")
        attrs = element.get_pset(item, ATTRIBUTES)
        require(
            level
            and level.GlobalId == levels[e.level]["global_id"]
            and _material(item) == e.material
            and attrs
            and attrs.get("Material") == e.material
            and attrs.get("Level") == e.level
            and attrs.get("Role") == e.role
            and attrs.get("Properties") == properties(e.props)
            and all(
                attrs.get("Design." + key) == value
                for key, value in e.props.items()
                if type(value) in (int, float, str, bool)
            ),
            f"Incorrect IFC attributes for {e.id}",
        )
        points, faces, _ = _geometry(settings, item)
        require(
            math.dist(_bounds(points), e.bounds) < 0.001
            and math.isclose(
                _volume(points, faces), e.volume, rel_tol=1e-7, abs_tol=0.01
            ),
            f"IFC bounds or volume mismatch for {e.id}",
        )
        require(
            all(np.min(np.linalg.norm(points - p, axis=1)) < 0.001 for p in e.points),
            f"Missing IFC profile vertex on {e.id}",
        )
    return {
        "schema": f.schema,
        "units": "mm",
        "storeys": len(levels),
        "elements": len(products),
        "verified_shapes": len(products),
        "materials": len(f.by_type("IfcMaterial")),
        "volume_m3": round(sum(e.volume for e in model.elements) / 1e9, 6),
        "terrain_triangles": _verify_site(f, model, settings),
        "source_sha256": digest,
    }
