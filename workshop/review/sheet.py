"""An offline comparison sheet. Draw coordinates from checked tables, never inline file HTML."""

import base64
import json
from html import escape
from math import hypot
from pathlib import Path

from .records import describe


def overlay(a, b, delta):
    """Orthographic mark-up in model coordinates, same frame for both revisions."""
    points = []
    layers = []
    for rec, ink in ((a, "#ae4a18"), (b, "#00776d")):
        layer = []
        features = describe(rec)["features"]
        if rec.kind in ("custom", "cabinet", "profile", "wood", "architecture"):
            from OCP.BRepAdaptor import BRepAdaptor_Curve
            from OCP.GeomAbs import GeomAbs_Line
            from OCP.TopAbs import TopAbs_EDGE
            from OCP.TopExp import TopExp
            from OCP.TopoDS import TopoDS
            from OCP.TopTools import TopTools_IndexedMapOfShape

            from .delta import step_solids

            is_front = rec.kind in ("cabinet", "wood", "architecture")
            for body in step_solids(rec.files["model.step"]):
                emap = TopTools_IndexedMapOfShape()
                TopExp.MapShapes_s(body.wrapped, TopAbs_EDGE, emap)
                for idx in range(1, emap.Extent() + 1):
                    curve = BRepAdaptor_Curve(TopoDS.Edge_s(emap.FindKey(idx)))
                    u0, u1 = curve.FirstParameter(), curve.LastParameter()
                    count = 1 if curve.GetType() == GeomAbs_Line else 24
                    coords = []
                    for i in range(count + 1):
                        pt = curve.Value(u0 + (u1 - u0) * i / count)
                        x = pt.X()
                        y = pt.Z() if is_front else pt.Y()
                        points.append((x, y))
                        coords.append(f"{x:.5f},{-y:.5f}")
                    layer.append(
                        f'<polyline points="{" ".join(coords)}" stroke="{ink}" vector-effect="non-scaling-stroke" stroke-width="1.5"/>'
                    )
            layers.append("<g>" + "".join(layer) + "</g>")
            continue
        if rec.kind == "part":
            w, h, _ = rec.report["envelope_mm"]
            points.extend([(-w / 2, -h / 2), (w / 2, h / 2)])
            layer.append(
                f'<rect x="{-w / 2}" y="{-h / 2}" width="{w}" height="{h}" stroke="#9caaac" stroke-dasharray="4 4"/>'
            )
        for label, value in features.items():
            color = ink if label in delta["features"] else "#829699"
            if label.startswith("bore."):
                x, y, d = value
                layer.append(
                    f'<circle cx="{x}" cy="{-y}" r="{d / 2}" stroke="{color}"/>'
                )
            else:
                if label.startswith("wall."):
                    x, y, u, v = [
                        value[k + "_mm"]
                        for k in ("start_x", "start_y", "end_x", "end_y")
                    ]
                    points.extend([(x, y), (u, v)])
                    width = 2
                else:
                    host = features["wall." + value["wall"]]
                    x, y, u, v = [
                        host[k + "_mm"]
                        for k in ("start_x", "start_y", "end_x", "end_y")
                    ]
                    length = hypot(u - x, v - y)
                    dx, dy = (u - x) / length, (v - y) / length
                    x += dx * value["offset_mm"]
                    y += dy * value["offset_mm"]
                    u, v = x + dx * value["width_mm"], y + dy * value["width_mm"]
                    width = 10 if label in delta["features"] else 6
                layer.append(
                    f'<line x1="{x}" y1="{-y}" x2="{u}" y2="{-v}" stroke="{color}" stroke-width="{width}"/>'
                )
        layers.append("<g>" + "".join(layer) + "</g>")
    xs, ys = zip(*points)
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    pad = max(width, height) * 0.06
    label = (
        "Bore centers and diameters within the overall bounds"
        if a.kind == "part"
        else "Wall centerlines and opening spans"
    )
    if a.kind in ("custom", "cabinet", "profile", "wood", "architecture"):
        label = "Projected STEP edges, including hidden detail"
    view = "Front" if a.kind in ("cabinet", "wood", "architecture") else "Top"
    return f'<svg viewBox="{min(xs) - pad} {-max(ys) - pad} {width + 2 * pad} {height + 2 * pad}" role="img" aria-label="{label}">{"".join(layers)}</svg><p>{label} · {view} view · mm</p>'


def table(data):
    def show(value):
        if value is None:
            return "—"
        if isinstance(value, dict):
            value = " · ".join(f"{k} {v}" for k, v in value.items() if v != "")
        return escape(str(value))

    rows = "".join(
        f"<tr><th>{escape(k)}</th><td>{show(v['before'])}</td><td>{show(v['after'])}</td></tr>"
        for k, v in data.items()
    )
    if not rows:
        return ""
    return f"<table><thead><tr><th>Item</th><th>Before</th><th>After</th></tr></thead><tbody>{rows}</tbody></table>"


def render(a, b, delta):
    styles = Path(__file__).with_name("review.css").read_text(encoding="utf8")
    top = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>{escape(a.folder.name)} | Revision review</title><style>{styles}</style>
<main><header>CAD WORKSHOP &nbsp; / &nbsp; DESIGN REVIEW</header><h1>{escape(a.folder.name)}</h1>
<p>{a.directory.name} &nbsp; → &nbsp; {b.directory.name}</p>"""
    findings = "".join(
        f"<aside><b>{escape(r['location'])} · {escape(r['code'])}</b><br>{escape(str(r['evidence']))}. {escape(r['action'])}</aside>"
        for r in delta["findings"]
    )
    toggles = '<input type="radio" name="view" id="both" checked><label for="both">Overlay</label>'
    toggles += "".join(
        f'<input type="radio" name="view" id="{id}"><label for="{id}">{text}</label>'
        for id, text in [("left", "Before"), ("right", "After")]
    )
    body = top + findings + "<section>" + toggles + overlay(a, b, delta) + "</section>"
    if "material" in delta:
        m = delta["material"]
        body += f"<p><b>Nominal STEP</b> &nbsp; {m['added_mm3']:.3f} mm³ added &nbsp; / &nbsp; {m['removed_mm3']:.3f} mm³ removed</p>"
    for key, title in [
        ("metrics", "Measurements"),
        ("features", "Features in mm"),
        ("routes", "Door routes"),
        ("takeoff", "Takeoff · net, with allowance, unit"),
        ("changed_assumptions", "Process assumptions"),
    ]:
        if delta.get(key):
            body += "<h2>" + title + "</h2>" + table(delta[key])
    if delta.get("cuts"):
        body += "<h2>Cut changes</h2><p>Face, depth, long and short lengths in mm, then end angles in degrees</p>"
        body += table(
            {
                k: {"before": v["removed"], "after": v["added"]}
                for k, v in delta["cuts"].items()
            }
        )
    body += (
        "<p><b>Unchanged measurements</b> &nbsp; "
        + escape(", ".join(delta["unchanged"]) or "None")
        + "</p>"
    )
    body += (
        "<p><b>Changed inputs</b> &nbsp; "
        + escape(", ".join(delta["input_sections"]) or "None")
        + "</p>"
    )
    body += (
        "<p>"
        + escape(" · ".join(str(v) for v in delta["assumptions"].values()))
        + "</p>"
    )
    for rec, caption in [(a, "Original drawing"), (b, "Revised drawing")]:
        uri = base64.b64encode(rec.files["review.svg"]).decode("ascii")
        body += f'<details><summary>{caption}</summary><img alt="{caption}" src="data:image/svg+xml;base64,{uri}"></details>'
    return (
        body
        + "<details><summary>Review data and source digests</summary><pre>"
        + escape(json.dumps(delta, indent=2))
        + "</pre></details></main></html>"
    )
