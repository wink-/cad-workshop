"""Read vertex coordinates and estimate one connected footprint from a scan."""

import numpy as np
import shapely as sh
from scipy.spatial import cKDTree

from ...parts.catalog import require

MAX_POINTS = 2_000_000
MAX_HULL = 100_000
PLY_TYPES = {
    "char": "i1",
    "uchar": "u1",
    "short": "i2",
    "ushort": "u2",
    "int": "i4",
    "uint": "u4",
    "float": "f4",
    "double": "f8",
    "int8": "i1",
    "uint8": "u1",
    "int16": "i2",
    "uint16": "u2",
    "int32": "i4",
    "uint32": "u4",
    "float32": "f4",
    "float64": "f8",
}


def load(path):
    with path.open("rb") as stream:
        first = stream.readline(65536)
        if first.strip() == b"ply":
            return ply(stream)
        stream.seek(0)
        for line in stream:
            row = line.decode("utf-8-sig").strip()
            if row and not row.startswith("#"):
                break
        else:
            raise ValueError("Missing XYZ points")
        delimiter = "," if "," in row else None
        names = [field.strip().lower() for field in row.split(delimiter)]
        if all(k in names for k in "xyz"):
            cols = [names.index(k) for k in "xyz"]
        else:
            stream.seek(3 if first.startswith(b"\xef\xbb\xbf") else 0)
            cols = (0, 1, 2)
        pts = np.loadtxt(
            stream,
            delimiter=delimiter,
            usecols=cols,
            dtype=float,
            ndmin=2,
            max_rows=MAX_POINTS + 1,
        )
        require(3 <= len(pts) <= MAX_POINTS, "Use 3 to 2,000,000 XYZ points")
        return pts, "CSV" if delimiter else "XYZ"


def ply(stream):
    # Phone mesh exports often include colours or normals and a trailing face list.
    # Read only the declared vertex records, independent of property order.
    fmt = None
    count = None
    fields = []
    vertex = False
    for _ in range(2048):
        line = stream.readline(8192)
        require(line and stream.tell() <= 262144, "Incomplete or oversized PLY header")
        parts = line.decode("ascii").strip().split()
        if not parts or parts[0] in ("comment", "obj_info"):
            continue
        if parts == ["end_header"]:
            break
        if parts[0] == "format":
            require(
                len(parts) == 3 and parts[2] == "1.0" and fmt is None,
                "Invalid PLY format",
            )
            fmt = parts[1]
        elif parts[0] == "element":
            require(len(parts) == 3 and int(parts[2]) >= 0, "Invalid PLY element")
            vertex = parts[1] == "vertex"
            if vertex:
                require(count is None, "Expected one PLY vertex element")
                count = int(parts[2])
            else:
                require(
                    count is not None or int(parts[2]) == 0,
                    "PLY vertices must precede other data",
                )
        elif parts[0] == "property" and vertex:
            require(
                len(parts) == 3 and parts[1] in PLY_TYPES,
                "Unsupported PLY vertex property",
            )
            fields.append((parts[2], PLY_TYPES[parts[1]]))
    else:
        raise ValueError("Missing PLY end_header")
    require(
        fmt in ("ascii", "binary_little_endian", "binary_big_endian"),
        "Unsupported PLY encoding",
    )
    require(
        count is not None and 3 <= count <= MAX_POINTS,
        "Use 3 to 2,000,000 PLY vertices",
    )
    names = [name for name, _ in fields]
    require(
        len(set(names)) == len(names) and all(k in names for k in "xyz"),
        "Missing or duplicate PLY coordinates",
    )
    if fmt == "ascii":
        try:
            pts = np.loadtxt(
                stream, usecols=[names.index(k) for k in "xyz"], max_rows=count, ndmin=2
            )
        except ValueError as exc:
            raise ValueError("Truncated or invalid ASCII PLY vertices") from exc
    else:
        dtype = np.dtype(fields).newbyteorder(
            "<" if fmt == "binary_little_endian" else ">"
        )
        require(
            count * dtype.itemsize <= 128 * 1024**2, "Invalid PLY vertex byte count"
        )
        rows = np.fromfile(stream, dtype=dtype, count=count)
        pts = np.column_stack([rows[k] for k in "xyz"]).astype(float)
    require(len(pts) == count, "Truncated PLY vertex list")
    return pts, "PLY " + fmt


def clean(points):
    # Neighbour distances reject isolated specks without axis-aligned clipping.
    unique = np.unique(points, axis=0)
    require(len(unique) >= 3, "At least three distinct points are required")
    if len(unique) <= 4:
        return unique, 0
    k = min(5, len(unique) - 1)
    distances = cKDTree(unique).query(unique, k=[k])[0].ravel()
    median = np.median(distances)
    mad = np.median(np.abs(distances - median))
    keep = distances <= max(4 * median, median + 8 * mad)
    return unique[keep], int((~keep).sum())


def reconstruct(points, slice_mm, tolerance):
    notes = [
        "This footprint is an estimate. Check scale, perimeter and occluded edges against measurements. No holes are inferred.",
        "The tolerance sets outline simplification and slice half-width. It does not establish scanner accuracy.",
    ]
    pts, removed = clean(points)
    lo, hi = float(pts[:, 2].min()), float(pts[:, 2].max())
    span = hi - lo
    thickness = span
    if span <= 2 * tolerance:
        thickness = 3.0
        notes.append(
            "Scan depth is unresolved. A placeholder 3 mm thickness was used. Set --thickness-mm from measurements."
        )
    else:
        notes.append(
            "Thickness uses the retained full scan span along the selected axis, including when a slice is used. Override it for a footprint model."
        )
    if slice_mm is not None:
        pts = pts[np.abs(pts[:, 2] - slice_mm) <= tolerance]
        require(
            len(pts) >= 3,
            "Too few points in slice. Check --axis, --slice-mm and --tolerance-mm.",
        )
    else:
        notes.append(
            "All heights were projected together. Use --slice-mm to isolate a level."
        )
    xy = np.unique(pts[:, :2], axis=0)
    require(len(xy) >= 3, "At least three distinct projected points are required")
    if len(xy) > MAX_HULL:
        # Keep extremal coordinates and a repeatable unbiased sample of the rest.
        extremes = np.r_[xy.argmin(axis=0), xy.argmax(axis=0)]
        random = np.random.default_rng(0).choice(
            len(xy), size=MAX_HULL - 4, replace=False
        )
        xy = xy[np.unique(np.r_[extremes, random])]
        notes.append(
            "Large scan subsampled to 100,000 projected points for fitting. Inspect small details."
        )
    tree = cKDTree(xy)
    distances = tree.query(xy, k=[2])[0]
    spacing = float(np.median(distances))
    cloud = sh.multipoints(xy)
    envelope = cloud.convex_hull
    require(
        envelope.area > 0, "Projected cloud is collinear. Check the slice and axis."
    )
    density = len(xy) * spacing**2 / envelope.area
    # Uniformly sampled walls can use the tightest hull. Ragged samples need
    # a nonzero threshold so duplicate wall returns do not form hairline loops.
    p05, p95 = np.percentile(distances, [5, 95])
    uniform = density < 0.4 and p05 > 0.8 * spacing and p95 < 1.2 * spacing
    span_xy = np.ptp(xy, axis=0).max()
    ratio = (
        0.0 if uniform else min(0.25, max(0.065, 4 * max(spacing, tolerance) / span_xy))
    )
    hull = sh.concave_hull(cloud, ratio=float(ratio), allow_holes=False)
    if hull.length > 2 * envelope.length and ratio < 0.2:
        ratio = 0.2
        hull = sh.concave_hull(cloud, ratio=ratio, allow_holes=False)
        notes.append(
            "The first boundary was highly irregular. A wider hull was fitted. Check recesses and narrow traces carefully."
        )
    require(
        hull.geom_type == "Polygon" and hull.is_valid and hull.area > 0,
        "Could not fit a single footprint",
    )
    outline = hull.simplify(tolerance, preserve_topology=True)
    # Distances to observed points provide evidence for interpolated edges.
    boundary = outline.exterior
    sample = sh.line_interpolate_point(boundary, np.arange(512) / 512, normalized=True)
    gaps = tree.query(sh.get_coordinates(sample), k=1)[0]
    largest = float(gaps.max())
    if largest > max(4 * spacing, 2 * tolerance):
        notes.append(
            "Long unsupported boundary segments detected. Crop unrelated objects and inspect gaps before using this profile."
        )
    if removed:
        notes.append(f"Removed {removed} isolated samples by local neighbour spacing.")
    return {
        "outline_mm": [
            list(p) for p in sh.orient_polygons(outline).exterior.coords[:-1]
        ],
        "holes_mm": [],
        "thickness_mm": thickness,
        "notes": notes,
        "method": "Projected point cloud concave hull",
        "axis_range_mm": [lo, hi],
        "slice_mm": slice_mm,
        "points_read": len(points),
        "points_in_selection": len(pts),
        "projected_points": len(xy),
        "isolated_points": removed,
        "measured_span_mm": span,
        "placeholder_thickness": span <= 2 * tolerance,
        "profile_area_mm2": outline.area,
        "hull_area_mm2": hull.area,
        "hull_ratio": float(ratio),
        "median_spacing_mm": spacing,
        "boundary_gap_p95_mm": float(np.percentile(gaps, 95)),
        "boundary_gap_max_mm": largest,
    }
