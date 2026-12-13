"""Desktop QGIS 3.36+ helper. Run this repository file in QGIS, never a project script."""

import json
from pathlib import Path

# Bottom to top. Keep terrain as PolygonZ and observations as PointZ.
LAYERS = {
    "terrain": ("PolygonZ", "Survey triangles", "#a7c6a8", "#6b946e"),
    "boundary": ("Polygon", "Property outline", "transparent", "#1c3c4d"),
    "buildable": ("Polygon", "Inside setbacks", "transparent", "#00755a"),
    "footprint": ("Polygon", "Projected building", "#86c8d3", "#005d75"),
    "violation": ("Polygon", "Outside envelope", "#f59670", "#c53a12"),
    "setback": ("LineString", "Setback edges", None, "#26394b"),
    "spot": ("PointZ", "Spot elevations", "#ffe4a3", "#773d0e"),
}


def _crs(data):
    from qgis.core import Qgis, QgsCoordinateReferenceSystem

    meta = data.get("cad_workshop", {})
    if (
        meta.get("schema") != 1
        or meta.get("units") != "m"
        or meta.get("axes") != ["east", "north", "up"]
        or not meta.get("site")
    ):
        raise ValueError("Select a checked CAD Workshop site.geojson containing a site")
    epsg = meta.get("epsg")
    if epsg is None:
        if meta.get("mode") != "local" or data.get("crs") is not None:
            raise ValueError("Inconsistent local site metadata")
        crs = QgsCoordinateReferenceSystem()
        crs.createFromWkt(
            'LOCAL_CS["CAD Workshop local metres",LOCAL_DATUM["Unreferenced",0],UNIT["metre",1],AXIS["East",EAST],AXIS["North",NORTH]]'
        )
    else:
        expected = {"type": "name", "properties": {"name": f"EPSG:{epsg}"}}
        if (
            type(epsg) is not int
            or meta.get("mode") != "projected"
            or data.get("crs") != expected
        ):
            raise ValueError("Inconsistent projected site metadata")
        crs = QgsCoordinateReferenceSystem.fromEpsgId(epsg)
        if crs.type() not in (Qgis.CrsType.Projected, Qgis.CrsType.DerivedProjected):
            raise ValueError("Choose a valid projected EPSG CRS")
    if not crs.isValid() or crs.mapUnits() != Qgis.DistanceUnit.Meters:
        raise ValueError("Site CRS must use metres")
    return crs


def _layer(kind, rows, crs):
    from qgis.core import (
        Qgis,
        QgsFeature,
        QgsField,
        QgsFillSymbol,
        QgsJsonUtils,
        QgsLineSymbol,
        QgsMarkerSymbol,
        QgsPalLayerSettings,
        QgsVectorLayer,
        QgsVectorLayerSimpleLabeling,
    )
    from qgis.PyQt.QtCore import QVariant

    geom, name, fill, color = LAYERS[kind]
    layer = QgsVectorLayer(geom, name, "memory")
    layer.setCrs(crs)
    provider = layer.dataProvider()
    props = rows[0]["properties"]
    fields = [
        QgsField(k, QVariant.String if isinstance(v, str) else QVariant.Double)
        for k, v in props.items()
    ]
    if not layer.isValid() or not provider.addAttributes(fields):
        raise ValueError("Cannot create " + name)
    layer.updateFields()
    features = []
    for row in rows:
        geometry = QgsJsonUtils.geometryFromGeoJson(json.dumps(row["geometry"]))
        if (
            geometry.wkbType() != layer.wkbType()
            or geometry.isEmpty()
            or not geometry.isGeosValid()
        ):
            raise ValueError("Invalid or misplaced geometry in " + name)
        f = QgsFeature(layer.fields())
        f.setGeometry(geometry)
        f.setAttributes([row["properties"][k] for k in props])
        features.append(f)
    if not provider.addFeatures(features)[0] or layer.featureCount() != len(features):
        raise ValueError("Failed to import " + name)
    layer.updateExtents()
    if kind == "spot":
        symbol = QgsMarkerSymbol.createSimple(
            {"name": "circle", "size": "2.6", "color": fill, "outline_color": color}
        )
    elif kind == "setback":
        symbol = QgsLineSymbol.createSimple({"line_color": color, "line_width": "0.35"})
    else:
        symbol = QgsFillSymbol.createSimple(
            {
                "color": fill,
                "outline_color": color,
                "style": "no" if fill == "transparent" else "solid",
                "outline_style": "dash" if kind == "buildable" else "solid",
                "outline_width": "0.14" if kind == "terrain" else "0.5",
            }
        )
    layer.renderer().setSymbol(symbol)
    if kind in ("spot", "setback"):
        settings = QgsPalLayerSettings()
        settings.isExpression = True
        settings.placement = (
            Qgis.LabelPlacement.AroundPoint
            if kind == "spot"
            else Qgis.LabelPlacement.Line
        )
        settings.dist = 1.5
        font = settings.format()
        font.setSize(8)
        settings.setFormat(font)
        settings.fieldName = (
            """"id" || ' · ' || format_number("elevation_m", 3) || ' m' """
            if kind == "spot"
            else '''"edge" || ' · ' || format_number("required_mm"/1000, 2) || ' m · ' || "status"'''
        )
        layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
        layer.setLabelsEnabled(True)
    return layer


def load(path, project=None):
    """Build styled memory layers. Add the group only after all layers validate."""
    from qgis.core import QgsProject

    project = project or QgsProject.instance()
    data = json.loads(Path(path).read_bytes())
    crs = _crs(data)
    if project.mapLayers() and data["cad_workshop"]["mode"] == "local":
        raise ValueError("Use an empty QGIS project for a local, unreferenced site")
    grouped = {k: [] for k in LAYERS}
    for row in data["features"]:
        kind = row["properties"]["kind"]
        if kind not in grouped:
            raise ValueError("Unknown site feature type")
        grouped[kind].append(row)
    if not grouped["boundary"]:
        raise ValueError("Missing parcel boundary")
    layers = {k: _layer(k, rows, crs) for k, rows in grouped.items() if rows}
    if not project.mapLayers():
        project.setCrs(crs)
    group = project.layerTreeRoot().addGroup("CAD Workshop site")
    for layer in layers.values():
        project.addMapLayer(layer, False)
        group.insertLayer(0, layer)
    return layers
