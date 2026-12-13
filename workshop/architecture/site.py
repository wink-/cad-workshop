"""Local millimetre site analysis, clipped terrain and metric GIS exchange."""

import json
import math
from functools import lru_cache
from pathlib import Path

from shapely import (
    LineString,
    MultiPoint,
    Polygon,
    constrained_delaunay_triangles,
    delaunay_triangles,
    orient_polygons,
    union_all,
)
from shapely.geometry import shape

from ..parts.catalog import require
from .types import fields, number

HEADERS = {
    "site.csv": "crs area_m2 buildable_m2 footprint_m2 outside_m2 encroachment_m2 coverage_percent status terrain_m2 max_grade_percent",
    "setbacks.csv": "edge x1_mm y1_mm x2_mm y2_mm length_mm required_mm measured_mm residual_mm status",
    "spot-levels.csv": "id x_mm y_mm z_mm east_m north_m elevation_m",
    "terrain.csv": "id area_plan_m2 area_surface_m2 slope_percent min_z_mm max_z_mm",
}


def _point(row, n, label):
    require(isinstance(row, list) and len(row) == n, f"{label} needs {n} coordinates")
    return tuple(number(v, label, -1e8, 1e8) for v in row)


def _read(model):
    raw = model.data["site"]
    fields(raw, "boundary setbacks", "terrain epsg origin_m")
    vertices = raw["boundary"]
    require(
        isinstance(vertices, list) and 3 <= len(vertices) <= 256,
        "Supply 3 to 256 boundary vertices without repeating the start",
    )
    points = tuple(_point(v, 2, "site boundary") for v in vertices)
    parcel = Polygon(points)
    require(
        len(set(points)) == len(points) and parcel.is_valid and parcel.area >= 1,
        "Use a simple site boundary with distinct vertices",
    )
    require(
        parcel.minimum_clearance >= 0.01,
        "The parcel has coincident or very close corners",
    )
    values = raw["setbacks"]
    if not isinstance(values, list):
        values = [values] * len(points)
    require(
        len(values) == len(points), "Supply one setback or one per site boundary edge"
    )
    setbacks = tuple(number(d, "setback", 0, 1e8) for d in values)
    rows = raw.get("terrain", [])
    require(
        isinstance(rows, list) and (not rows or 3 <= len(rows) <= 2048),
        "Terrain needs 3 to 2048 XYZ points",
    )
    spots = tuple(_point(v, 3, "terrain") for v in rows)
    require(
        len({p[:2] for p in spots}) == len(spots), "Terrain XY samples must be unique"
    )
    require(
        ("epsg" in raw) == ("origin_m" in raw),
        "Supply projected epsg and origin_m together",
    )
    epsg = raw.get("epsg")
    if "epsg" in raw:
        require(
            type(epsg) is int
            and 1000 <= epsg <= 999999
            and epsg not in {4326, 4269, 4978, 4979},
            "Declare a projected EPSG code in metres",
        )
    origin = _point(raw.get("origin_m", [0, 0, 0]), 3, "origin_m")
    return parcel, setbacks, spots, epsg, origin


def _polygons(geom):
    if geom.is_empty:
        return
    if geom.geom_type == "Polygon":
        yield geom
    elif hasattr(geom, "geoms"):
        for part in geom.geoms:
            yield from _polygons(part)


def _edges(parcel, distances):
    points = list(parcel.exterior.coords)
    for a, b, d in zip(points[:-1], points[1:], distances, strict=True):
        yield LineString([a, b]), d


@lru_cache(maxsize=4)
def _buildable(parcel, distances):
    # Only the graphic uses chords at round ends. Checks measure distances
    # directly to the finite boundary segments, even at concave corners.
    bands = []
    for line, d in _edges(parcel, distances):
        if d:
            resolution = min(256, max(16, math.ceil(math.pi / 4 * math.sqrt(d))))
            bands.append(line.buffer(d, quad_segs=resolution))
    return parcel.difference(union_all(bands)) if bands else parcel


def plan(model):
    """Drawing geometry in local XY mm, including projected eaves and appendages."""
    if "site" not in model.data:
        return None
    parcel, setbacks, spots, epsg, origin = _read(model)
    geometry = [level.polygon for level in model.levels.values()]
    geometry.extend(element.footprint for element in model.elements)
    require(geometry, "A site check needs a building footprint")
    footprint = union_all(geometry, grid_size=1e-5)
    buildable = _buildable(parcel, setbacks)
    return {
        "boundary": parcel,
        "buildable": buildable,
        "footprint": footprint,
        "violation": footprint.difference(buildable),
        "spots": list(spots),
        "setbacks": setbacks,
        "epsg": epsg,
        "origin_m": origin,
    }


def _plane(triangle):
    """Derivatives dz/dx and dz/dy on the plane of a nonvertical triangle."""
    (x, y, z), (bx, by, bz), (cx, cy, cz) = triangle
    u, v, w = bx - x, by - y, bz - z
    a, b, c = cx - x, cy - y, cz - z
    det = u * b - v * a
    require(abs(det) > 1e-9, "Degenerate terrain triangle. Check sample spacing")
    return (w * b - v * c) / det, (u * c - w * a) / det, abs(det) / 2


@lru_cache(maxsize=4)
def _surface(parcel, spots):
    """Preserve source elevations and linearly interpolate new parcel-edge cuts."""
    if not spots:
        return ()
    levels = {(x, y): z for x, y, z in spots}
    points = MultiPoint(list(levels))
    faces = delaunay_triangles(points)
    require(not faces.is_empty, "Terrain samples must span a non-collinear area")
    triangles = []
    for face in faces.geoms:
        xyz = [(x, y, levels[x, y]) for x, y in list(face.exterior.coords)[:-1]]
        dx, dy, _ = _plane(xyz)
        x0, y0, z0 = xyz[0]
        for piece in _polygons(face.intersection(parcel)):
            for part in constrained_delaunay_triangles(piece).geoms:
                if part.area < 1e-7:
                    continue
                vertices = []
                for x, y in list(orient_polygons(part).exterior.coords)[:-1]:
                    z = levels.get((x, y), z0 + dx * (x - x0) + dy * (y - y0))
                    vertices.append((x, y, z))
                first = vertices.index(min(vertices))
                triangles.append(tuple(vertices[first:] + vertices[:first]))
    require(triangles, "The terrain sample hull does not cover any of the site")
    total = sum(_plane(t)[2] for t in triangles)
    require(
        math.isclose(
            total,
            parcel.intersection(points.convex_hull).area,
            abs_tol=0.01,
            rel_tol=1e-8,
        ),
        "Terrain triangles do not reconcile with surveyed area",
    )
    return tuple(sorted(triangles))


def terrain(model):
    """Return CCW triangles in local XYZ mm. Never extrapolate across survey gaps."""
    if "site" not in model.data:
        return []
    parcel, _, spots, _, _ = _read(model)
    return list(_surface(parcel, spots))


def _metres(point, origin):
    return [a + v / 1000 for a, v in zip(origin, point)]


def _schedule(data, triangles):
    parcel, fp = data["boundary"], data["footprint"]
    rows = {k: [] for k in HEADERS}
    warnings = []
    outside = fp.difference(parcel).area
    if outside > 1e-4:
        warnings.append(
            f"Footprint extends outside the property boundary by {outside / 1e6:.4f} m²."
        )
    if data["buildable"].is_empty:
        warnings.append("Setbacks consume the entire property.")
    for i, (edge, d) in enumerate(_edges(parcel, data["setbacks"]), 1):
        a, b = edge.coords
        gap = edge.distance(fp)
        short = gap + 1e-5 < d
        label = f"s{i}"
        if short:
            warnings.append(
                f"Setback {label} short by {d - gap:.2f} mm. Need {d:g} mm, measured {gap:.2f} mm."
            )
        rows["setbacks.csv"].append(
            {
                "edge": label,
                "x1_mm": a[0],
                "y1_mm": a[1],
                "x2_mm": b[0],
                "y2_mm": b[1],
                "length_mm": round(edge.length, 6),
                "required_mm": d,
                "measured_mm": round(gap, 6),
                "residual_mm": round(gap - d, 6),
                "status": "short" if short else "clear",
            }
        )
    status = "violation" if warnings else "clear"
    for i, pt in enumerate(data["spots"], 1):
        e, n, h = _metres(pt, data["origin_m"])
        rows["spot-levels.csv"].append(
            {
                "id": f"p{i}",
                "x_mm": pt[0],
                "y_mm": pt[1],
                "z_mm": pt[2],
                "east_m": e,
                "north_m": n,
                "elevation_m": h,
            }
        )
    area_plan = area_surface = 0
    for i, tri in enumerate(triangles, 1):
        dx, dy, area = _plane(tri)
        surface = area * math.hypot(1, dx, dy)
        area_plan += area
        area_surface += surface
        zs = [pt[2] for pt in tri]
        rows["terrain.csv"].append(
            {
                "id": f"t{i}",
                "area_plan_m2": round(area / 1e6, 8),
                "area_surface_m2": round(surface / 1e6, 8),
                "slope_percent": round(math.hypot(dx, dy) * 100, 5),
                "min_z_mm": round(min(zs), 6),
                "max_z_mm": round(max(zs), 6),
            }
        )
    if triangles and area_plan + max(0.01, parcel.area * 1e-8) < parcel.area:
        warnings.append(
            f"Terrain covers {100 * area_plan / parcel.area:.2f}% of the parcel. No elevations extrapolated beyond the sample hull."
        )
    rows["site.csv"].append(
        {
            "crs": f"EPSG:{data['epsg']}" if data["epsg"] else "local",
            "area_m2": round(parcel.area / 1e6, 6),
            "buildable_m2": round(data["buildable"].area / 1e6, 6),
            "footprint_m2": round(fp.area / 1e6, 6),
            "outside_m2": round(outside / 1e6, 6),
            "encroachment_m2": round(data["violation"].area / 1e6, 6),
            "coverage_percent": round(
                100 * fp.intersection(parcel).area / parcel.area, 5
            ),
            "status": status,
            "terrain_m2": round(area_surface / 1e6, 6) if triangles else None,
            "max_grade_percent": max(
                (row["slope_percent"] for row in rows["terrain.csv"]), default=None
            ),
        }
    )
    return rows, warnings


def populate(model):
    data = plan(model)
    if data is None:
        model.tables.update({k: [] for k in HEADERS})
        return
    rows, warnings = _schedule(data, terrain(model))
    model.tables.update(rows)
    model.warnings.extend(warnings)


def _collection(model):
    data = plan(model)
    epsg = data["epsg"] if data else None
    origin = data["origin_m"] if data else (0.0, 0.0, 0.0)
    features = []
    # Projected coordinates use the legacy GeoJSON CRS member. RFC 7946
    # readers assume geographic degrees and must not consume this file.
    result = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": f"EPSG:{epsg}"}}
        if epsg
        else None,
        "cad_workshop": {
            "schema": 1,
            "site": bool(data),
            "epsg": epsg,
            "origin_m": list(origin),
            "axes": ["east", "north", "up"],
            "units": "m",
            "source_units": "mm",
            "mode": "projected" if epsg else "local",
        },
        "features": features,
    }
    if data is None:
        return result

    def add(key, kind, geometry, coords, props):
        features.append(
            {
                "type": "Feature",
                "id": key,
                "geometry": {"type": geometry, "coordinates": coords},
                "properties": {**props, "kind": kind, "id": key},
            }
        )

    def ring(sequence):
        return [_metres(pt, origin) for pt in sequence]

    triangles = terrain(model)
    rows, _ = _schedule(data, triangles)
    for kind in ("boundary", "buildable", "footprint", "violation"):
        for i, p in enumerate(_polygons(orient_polygons(data[kind])), 1):
            coords = [ring(line.coords) for line in (p.exterior, *p.interiors)]
            add(f"{kind}-{i}", kind, "Polygon", coords, {"area_m2": p.area / 1e6})
    for row, (line, _) in zip(
        rows["setbacks.csv"], _edges(data["boundary"], data["setbacks"]), strict=True
    ):
        add(row["edge"], "setback", "LineString", ring(line.coords), row)
    for row, pt in zip(rows["spot-levels.csv"], data["spots"], strict=True):
        add(row["id"], "spot", "Point", _metres(pt, origin), row)
    for row, tri in zip(rows["terrain.csv"], triangles, strict=True):
        add(row["id"], "terrain", "Polygon", [ring((*tri, tri[0]))], row)
    return result


def write(path, model):
    Path(path).write_text(
        json.dumps(_collection(model), allow_nan=False, separators=(",", ":")) + "\n",
        encoding="utf8",
    )


def verify(path, model):
    """Reread both metadata and each geometry, including absolute XYZ placement."""
    data = json.loads(Path(path).read_bytes())
    require(
        data == _collection(model),
        "Site GeoJSON coordinates, CRS or properties differ from the model",
    )
    counts = {}
    for f in data["features"]:
        props = f["properties"]
        kind = props["kind"]
        geom = shape(f["geometry"])
        require(geom.is_valid and not geom.is_empty, "Invalid site feature " + f["id"])
        counts[kind] = counts.get(kind, 0) + 1
        if geom.geom_type == "Polygon":
            area = props["area_plan_m2"] if kind == "terrain" else props["area_m2"]
            require(
                math.isclose(geom.area, area, abs_tol=1e-6, rel_tol=1e-7),
                "Site map area mismatch",
            )
        elif kind == "setback":
            require(
                math.isclose(1000 * geom.length, props["length_mm"], abs_tol=0.001),
                "Mapped edge length mismatch",
            )
        require(
            geom.has_z == (kind in ("terrain", "spot")),
            "Missing or unexpected site elevation",
        )
    return {
        "features": len(data["features"]),
        "counts": counts,
        "units": "m",
        "epsg": data["cad_workshop"]["epsg"],
    }
