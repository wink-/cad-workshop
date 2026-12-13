"""Keep the observations distinct from the dimensions an operator supplies."""

from html import escape
import math

from ..parts.catalog import number, require


def rectify(path, dest, settings):
    """Map the four measured corners of a flat reference rectangle to a metric grid."""
    from PIL import Image
    import cv2
    import numpy as np

    require(
        isinstance(settings, dict) and settings.keys() == {"pixels", "size_mm"},
        "rectify needs pixels and size_mm",
    )
    pts = settings["pixels"]
    require(
        isinstance(pts, list)
        and len(pts) == 4
        and all(isinstance(p, list) and len(p) == 2 for p in pts),
        "Supply four reference corners",
    )
    size = settings["size_mm"]
    require(
        isinstance(size, list) and len(size) == 2,
        "Reference size must be width and depth in mm",
    )
    w, h = [number(v, "reference size", 0.001, 1000000) for v in size]
    with Image.open(path) as im:
        require(
            im.width * im.height <= 24_000_000, "Rectification limited to 24 megapixels"
        )
        src = np.array(im.convert("RGB"))
    points = np.float32(
        [
            [number(v, "pixel", 0, src.shape[1 - i] - 1) for i, v in enumerate(p)]
            for p in pts
        ]
    )
    require(
        cv2.isContourConvex(points) and cv2.contourArea(points, oriented=True) > 64,
        "List a convex frame clockwise from top left",
    )
    pitch = math.sqrt(w * h / cv2.contourArea(points))
    nx, ny = round(w / pitch), round(h / pitch)
    require(
        min(nx, ny) > 12 and max(nx, ny) <= 12000 and (nx + 1) * (ny + 1) <= 24_000_000,
        "Invalid rectified image size",
    )
    M = cv2.getPerspectiveTransform(
        points, np.float32([[0, 0], [nx, 0], [nx, ny], [0, ny]])
    )
    Image.fromarray(cv2.warpPerspective(src, M, (nx + 1, ny + 1))).save(dest)
    return w / nx


def resolve(meta, measurements, thickness, scale):
    """Model in a reproducible XY datum. Never silently displace the bore pattern."""
    outline = meta["outline_mm"]
    holes = meta["holes_mm"]
    xmin, ymin = map(min, zip(*outline))
    xmax, ymax = map(max, zip(*outline))
    spans = [xmax - xmin, ymax - ymin]
    require(min(spans) > 0, "Degenerate outline")
    depth = meta.get("thickness_mm")
    if thickness is not None:
        require("thickness_mm" not in measurements, "Set thickness only once")
        measurements = {**measurements, "thickness_mm": thickness}
    require(
        depth is not None or "thickness_mm" in measurements,
        "Supply measured --thickness-mm for a flat image",
    )
    evidence = []

    def value(key, inferred):
        basis = "measured" if key in measurements else "inferred"
        actual = number(measurements.get(key, inferred), key, -1e7, 1e7)
        evidence.append(
            dict(
                field=key,
                basis=basis,
                observed_mm=inferred,
                adopted_mm=actual,
                model_mm=round(actual * scale, 8),
            )
        )
        return actual

    xspan = value("width_mm", spans[0])
    yspan = value("depth_mm", spans[1])
    t = value("thickness_mm", depth)
    require(min(xspan, yspan, t) > 0, "Width, depth and thickness must be positive")
    xratio, yratio = xspan / spans[0], yspan / spans[1]

    def xy(x, y):
        return [xmin + (x - xmin) * xratio, ymin + (y - ymin) * yratio]

    def scaled(row):
        return [round(v * scale, 8) for v in row]

    polygon = [scaled(xy(x, y)) for x, y in outline]
    result = []
    for i, (x, y, d) in enumerate(holes, 1):
        row = []
        for key, original, adjusted in zip(
            ("x_mm", "y_mm", "diameter_mm"), [x, y, d], [*xy(x, y), d]
        ):
            field = f"hole_{i}_{key}"
            actual = value(field, adjusted)
            evidence[-1]["observed_mm"] = original
            row.append(actual)
        result.append(scaled(row))
    require(
        not measurements.keys() - {r["field"] for r in evidence},
        "Unknown measured field or hole index",
    )
    return polygon, result, round(t * scale, 8), evidence


def overlay(path, meta, design, scale):
    """A vector comparison, with the scan kept as a separate local file."""
    left, bottom = meta["origin_px"]
    pitch = meta["mm_per_px"]
    w, h = meta["size_px"]

    def px(x, y):
        return left + x / pitch / scale, bottom - y / pitch / scale

    shapes = []
    if design["kind"] == "profile":
        points = " ".join("%.4f,%.4f" % px(*point) for point in design["outline_mm"])
        shapes.append(f'<polygon points="{points}"/>')
        for i, (x, y, d) in enumerate(design["holes_mm"], 1):
            cx, cy = px(x, y)
            shapes.append(
                f'<circle cx="{cx}" cy="{cy}" r="{d / 2 / pitch / scale}"/><text font-size="{max(w, h) / 52}" x="{cx}" y="{cy}">{i}</text>'
            )
    else:
        for wall in design["walls"]:
            a, b = px(*wall["start"]), px(*wall["end"])
            shapes.append(f'<path d="M {a[0]},{a[1]} L {b[0]},{b[1]}"/>')
        for gap in meta.get("gaps", []):
            a, b = gap["start_px"], gap["end_px"]
            shapes.append(
                f'<path stroke="#ff9f12" stroke-width="{max(w, h) / 100}" d="M {a[0]},{a[1]} L {b[0]},{b[1]}"/>'
            )
    doc = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">
    <image href="view.png" width="{w}" height="{h}" opacity=".7"/>
    <g fill="none" stroke="#008381" stroke-width="{max(1.4, max(w, h) / 320)}">{"".join(shapes)}</g></svg>"""
    path.write_text(doc, encoding="utf8")


def page(report, directory):
    def fmt(n):
        return "—" if n is None else f"{n:.5f}".rstrip("0").rstrip(".")

    rows = "".join(
        f"<tr><td>{escape(r['field'])}</td><td>{r['basis']}</td><td>{fmt(r['observed_mm'])}</td><td>{fmt(r['adopted_mm'])}</td><td>{fmt(r['model_mm'])}</td></tr>"
        for r in report["evidence"]
    )
    notes = "".join(
        f"<li>{escape(str(item))}</li>" for item in report["trace"]["notes"]
    )
    group = f'<a href="../../out/{directory}/review.svg">Review drawing</a>'
    if report["kind"] == "profile":
        group += f' · <a href="../../out/{directory}/model.html">Explore in 3D</a>'
    if report["mode"] in ("photo", "sketch", "plan"):
        # Inline our numeric overlay so file:// browsers can show the local raster.
        graphic = report.get("_overlay", "")
        graphic += "<p>Teal marks the reconstructed geometry. Amber marks candidate openings. Toggle the original image to compare.</p>"
    else:
        graphic = (
            f'<img src="../../out/{directory}/review.svg" alt="Reconstructed profile">'
        )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file: data:; style-src 'unsafe-inline'">
    <title>{report["project"]} · Capture</title>
    <style>body{{font:16px/1.55 system-ui;color:#193943;background:#edf2f0;max-width:1024px;margin:0 auto;padding:3%}}main{{padding:4%;background:white;border-radius:12px}}header{{font:700 13px monospace;letter-spacing:.12em}}h1{{margin:.35em 0;overflow-wrap:anywhere}}a{{color:#096960}}svg,img{{width:100%;max-height:60vh;display:block;margin-top:14px}}input:not(:checked)~svg image{{opacity:0}}text{{text-anchor:middle;dominant-baseline:central;font-weight:700;font-family:sans-serif;stroke:none;fill:#b74714}}table{{width:100%;border-collapse:collapse;text-align:right;font-size:14px}}td,th{{padding:10px}}tr:nth-child(odd){{background:#eef5f3}}th:first-child,td:first-child{{text-align:left}}th{{color:white;background:#183942}}div{{overflow:auto}}li{{margin:.4em 0}}</style>
    <main><header>CAD WORKSHOP &nbsp; / &nbsp; {report["mode"].upper()} &nbsp; / &nbsp; MM</header><h1>{report["project"]}</h1>
    <p>{group} · <a href="evidence.json">Trace record</a></p>{graphic}
    <h2>Dimensions in mm</h2><p>Measured values were supplied by the operator. Inferred geometry needs confirmation. Model scale {report["scale"]:g}×.</p>
    <div><table><thead><tr><th>Field</th><th>Basis</th><th>Observed</th><th>Adopted</th><th>Model</th></tr></thead><tbody>{rows}</tbody></table></div>
    <h2>Review before use</h2><ul>{notes}</ul><p>This page records the initial import. Run <code>cad capture-check {report["project"]}</code> to check for later changes.</p></main></html>"""
