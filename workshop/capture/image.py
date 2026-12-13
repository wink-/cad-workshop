"""Convert one calibrated silhouette or closed line sketch into an XY profile."""

from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from shapely import Polygon

from ..parts.catalog import number, require

MAX_PIXELS = 24_000_000
MIN_AREA = 12


def sample(path, sketch=False):
    """A known test pattern with an 800 px span, three holes and two shoulders."""
    page = np.full((580, 900), 255, np.uint8)
    boundary = np.array(
        [
            [50, 540],
            [850, 540],
            [850, 300],
            [710, 300],
            [710, 150],
            [600, 40],
            [300, 40],
            [190, 150],
            [190, 300],
            [50, 300],
        ],
        np.int32,
    )
    if sketch:
        cv2.polylines(page, [boundary], True, 0, 3)
    else:
        cv2.fillPoly(page, [boundary], 0)
    for x, y, r in [(170, 420, 32), (730, 420, 32), (450, 200, 72)]:
        cv2.circle(page, (x, y), r, 0 if sketch else 255, 3 if sketch else -1)
    ok, encoded = cv2.imencode(".png", page)
    require(ok, "Sample generation failed")
    with Path(path).open("xb") as stream:
        stream.write(encoded.tobytes())
    return Path(path)


def gray_image(path, invert):
    """Decode only still rasters, using stored pixels before EXIF rotation."""
    with Path(path).open("rb") as stream:
        try:
            with Image.open(stream, formats=("PNG", "JPEG", "BMP", "WEBP")) as im:
                w, h = im.size
                require(
                    w * h <= MAX_PIXELS and min(w, h) >= 16,
                    "Supply a still image from 16 × 16 through 24 megapixels",
                )
                require(getattr(im, "n_frames", 1) == 1, "Supply a single still image")
                if "A" in im.getbands() or "transparency" in im.info:
                    rgba = im.convert("RGBA")
                    gray = Image.new("L", im.size, 0 if invert else 255)
                    gray.paste(rgba.convert("L"), mask=rgba.getchannel("A"))
                elif im.mode.startswith("I"):
                    gray = im.point(lambda v: v * (1 / 257)).convert("L")
                else:
                    gray = im.convert("L")
                return np.asarray(gray)
        except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
            raise ValueError(
                "Cannot decode the supplied still image. Try a cropped PNG or JPEG."
            ) from exc


def centerline(outer, inner):
    """Find the halfway curve between the inner and outer edges of an ink stroke."""
    x, y, w, h = cv2.boundingRect(outer)
    offset = (2 - x, 2 - y)

    def distance(contour, inside):
        mask = np.full((h + 4, w + 4), 0 if inside else 255, np.uint8)
        cv2.fillPoly(mask, [contour], 255 if inside else 0, offset=offset)
        return cv2.distanceTransform(mask, cv2.DIST_L2, 5)

    middle = cv2.compare(distance(outer, True), distance(inner, False), cv2.CMP_GT)
    lines, _ = cv2.findContours(
        middle, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE, offset=(x - 2, y - 2)
    )
    require(
        len(lines) == 1, "Use a simple, closed outline with a continuous narrow stroke"
    )
    return lines[0]


def fit_circle(contour):
    """Estimate center and radius by least squares and test the radial residuals."""
    xy = contour.reshape(-1, 2).astype(float)
    mean = xy.mean(axis=0)
    pts = xy - mean
    matrix = np.column_stack([2 * pts, np.ones(len(pts))])
    cx, cy, constant = np.linalg.lstsq(matrix, (pts**2).sum(axis=1), rcond=None)[0]
    center = mean + [cx, cy]
    radius = float(np.sqrt(max(0, constant + cx * cx + cy * cy)))
    error = np.linalg.norm(xy - center, axis=1) - radius
    rms = float(np.sqrt(np.mean(error**2)))
    require(
        radius >= 2.5
        and rms <= max(0.52, 0.055 * radius)
        and np.max(np.abs(error)) <= max(1.2, 0.14 * radius),
        "An interior mark is too small or non-circular. Use clean, round holes of at least 6 pixels diameter.",
    )
    return center, radius, rms


def trace(
    path,
    *,
    width_mm=None,
    mm_per_px=None,
    sketch=False,
    invert=False,
    threshold=None,
    simplify_px=1.5,
):
    """Use pixel centers. XY points right and up from the lower left bounds."""
    require(
        (width_mm is None) != (mm_per_px is None),
        "Supply exactly one of width_mm or mm_per_px",
    )
    if width_mm is not None:
        number(width_mm, "width_mm", 0.01, 10000)
    else:
        number(mm_per_px, "mm_per_px", 1e-7, 1000)
    number(simplify_px, "simplify_px", 0, 100)
    if threshold is not None:
        number(threshold, "threshold", 0, 255)
    gray = gray_image(path, invert)
    height, width = gray.shape
    polarity = cv2.THRESH_BINARY if invert else cv2.THRESH_BINARY_INV
    method = polarity | (cv2.THRESH_OTSU if threshold is None else 0)
    cutoff, mask = cv2.threshold(gray, threshold or 0, 255, method)
    # Bound work before materializing a large hierarchy of speck contours.
    transitions = np.count_nonzero(mask[1:, :] != mask[:-1, :]) + np.count_nonzero(
        mask[:, 1:] != mask[:, :-1]
    )
    require(
        transitions < 1_000_000, "Too much texture. Crop and simplify the background."
    )
    contours, tree = cv2.findContours(mask, cv2.RETR_TREE, cv2.CHAIN_APPROX_NONE)
    require(
        tree is not None and len(contours) <= 10000,
        "No clean silhouette. Check polarity, threshold and crop.",
    )
    children = {}
    areas = []
    for i, contour in enumerate(contours):
        children.setdefault(int(tree[0, i, 3]), []).append(i)
        area = cv2.contourArea(contour)
        if area < MIN_AREA:
            require(
                max(cv2.boundingRect(contour)[2:]) < 12,
                "Open line or narrow stray mark. Use closed outlines only.",
            )
        areas.append(area)

    def significant(parent):
        return [i for i in children.get(parent, []) if areas[i] >= MIN_AREA]

    roots = significant(-1)
    require(roots, "No closed outer contour. Check polarity or threshold.")
    root = max(roots, key=areas.__getitem__)
    outer = contours[root]
    x, y, w, h = cv2.boundingRect(outer)
    require(
        x > 0 and y > 0 and x + w < width and y + h < height,
        "Silhouette touches the frame. Leave a border or invert foreground polarity.",
    )
    require(min(w, h) >= 8 and areas[root] >= 64, "Use a larger, closed silhouette")
    require(
        len(roots) == 1, "Multiple objects or open strokes. Isolate one closed outline."
    )
    notes = [
        "Single uniform XY calibration. Check orientation, lens distortion, perspective and the actual dimensions.",
        "Circular holes are fitted to pixels. Verify each diameter and center, including marks that may not be holes.",
    ]
    ignored = sum(area < MIN_AREA for area in areas)
    if ignored:
        notes.append(
            f"Ignored {ignored} speck contours smaller than {MIN_AREA} px². Check small details."
        )
    if sketch:
        interior = significant(root)
        require(
            len(interior) == 1 and areas[interior[0]] > 0.5 * areas[root],
            "Sketch needs one closed outline with a narrow stroke",
        )
        parent = interior[0]
        outer = centerline(outer, contours[parent])
        notes.append("Sketch measurements use an estimated stroke centerline.")
    else:
        parent = root

    simplified = cv2.approxPolyDP(outer, simplify_px, True)
    require(
        3 <= len(simplified) <= 512,
        "Need 3 to 512 vertices. Adjust simplify_px or crop the image.",
    )
    points = simplified.reshape(-1, 2)
    require(
        Polygon(points).is_valid,
        "Ambiguous or crossing trace. Clean the outline or adjust simplify_px.",
    )
    left, top = map(int, points.min(axis=0))
    right, bottom = map(int, points.max(axis=0))
    factor = width_mm / (right - left) if width_mm is not None else mm_per_px
    notes.append(
        f"Each pixel spans {factor:.5g} mm. Outline simplification uses {simplify_px:g} px. Verify curved edges and small features."
    )
    if (
        max((w - 1) - (right - left), (h - 1) - (bottom - top)) > 2 * simplify_px + 1
        and not sketch
    ):
        notes.append(
            "Simplification changed the apparent span. Compare the bounds against the original."
        )

    def convert(x, y):
        return [
            round((float(x) - left) * factor, 8),
            round((bottom - float(y)) * factor, 8),
        ]

    outline = [convert(x, y) for x, y in points]
    if cv2.contourArea(simplified, oriented=True) > 0:
        outline.reverse()
    first = outline.index(min(outline))
    outline = outline[first:] + outline[:first]
    holes = []
    candidates = significant(parent)
    require(len(candidates) <= 96, "At most 96 holes are supported")
    for i in candidates:
        center, radius, rms = fit_circle(contours[i])
        inner = significant(i)
        if sketch and len(inner) == 1:
            require(not significant(inner[0]), "Nested marks inside a sketch hole")
            origin, r, err = fit_circle(contours[inner[0]])
            require(
                np.linalg.norm(center - origin) <= max(1, 0.08 * radius),
                "A hole stroke is not concentric",
            )
            center = (center + origin) / 2
            radius = (radius + r) / 2
            rms = max(rms, err)
        else:
            require(
                not inner,
                "Unsupported islands inside a hole. Use plain circular cutouts.",
            )
            # A light cutout's boundary lies on the neighboring dark pixels.
            # A filled ink dot's contour lies on its own outer row of pixels.
            radius += 0.5 if sketch else -0.5
        holes.append(
            ([*convert(*center), round(2 * radius * factor, 8)], round(rms, 5))
        )
    holes.sort(key=lambda pair: (round(pair[0][1] / factor), pair[0][0]))
    if any(row[2] / factor < 12 for row, _ in holes):
        notes.append(
            "Holes smaller than 12 pixels may be misclassified. Supply measured centers and diameters or a higher resolution image."
        )
    return {
        "outline_mm": outline,
        "width_mm": round((right - left) * factor, 8),
        "depth_mm": round((bottom - top) * factor, 8),
        "holes_mm": [h for h, _ in holes],
        "mm_per_px": factor,
        "notes": notes,
        "size_px": [width, height],
        "origin_px": [left, bottom],
        "span_px": [right - left, bottom - top],
        "threshold": int(cutoff),
        "simplify_px": simplify_px,
        "invert": invert,
        "hole_rms_px": [rms for _, rms in holes],
        "ignored_contours": ignored,
    }
