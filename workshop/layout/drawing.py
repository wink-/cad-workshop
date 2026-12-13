"""Sheet A-102. Plot the checked layout against the same wall and opening geometry."""

import itertools
from dataclasses import replace
from math import dist
from xml.etree import ElementTree

import ezdxf
from ezdxf.enums import TextEntityAlignment
from pypdf import PdfReader
from reportlab.graphics import renderPDF, renderSVG
from reportlab.pdfbase.pdfmetrics import stringWidth
from shapely import LineString, Polygon, box, get_parts, union_all

from ..plans import dxf, sheet
from ..plans.annotations import PT, annotations, room_label
from ..plans.inspect import segments
from ..plans.model import PAPERS, check
from ..plans.sheet import INK, MID, RULE, TEAL, WHITE

RED = "#AF381E"
AMBER = "#A05A13"
BLUE = "#5B86A8"
LAYERS = {"A-FURN": 4, "A-CLEAR": 30, "A-FURN-ID": 7, "A-FRONT": 3, "A-APPR": 5}


def front(obj):
    x, y, u, v = obj.body.bounds
    return {
        0: ((x, y), (u, y)),
        90: ((u, y), (u, v)),
        180: ((u, v), (x, v)),
        270: ((x, v), (x, y)),
    }[obj.angle]


def export_dxf(path, plan, notes, items, paths):
    dxf.write(path, plan, notes)
    doc = ezdxf.readfile(path)
    for name, color in LAYERS.items():
        doc.layers.add(name, color=color)
    m = doc.modelspace()
    for path_points in paths:
        m.add_lwpolyline(path_points, close=True, dxfattribs={"layer": "A-APPR"})
    for obj in items:
        for layer, shape in [("A-FURN", obj.body), ("A-CLEAR", obj.zone)]:
            m.add_lwpolyline(
                list(shape.exterior.coords)[:-1],
                close=True,
                dxfattribs={"layer": layer},
            )
        m.add_line(*front(obj), dxfattribs={"layer": "A-FRONT", "lineweight": 50})
        width, height = (
            obj.body.bounds[2] - obj.body.bounds[0],
            obj.body.bounds[3] - obj.body.bounds[1],
        )
        m.add_text(
            obj.id,
            height=min(plan.scale * 2, height * 0.5, width / (len(obj.id) + 1)),
            dxfattribs={"layer": "A-FURN-ID"},
        ).set_placement(obj.at, align=TextEntityAlignment.MIDDLE_CENTER)
    doc.saveas(path)

    report = dxf.verify(path, plan, notes)
    m = ezdxf.readfile(path).modelspace()
    for layer, attr in [("A-FURN", "body"), ("A-CLEAR", "zone")]:
        outlines = list(m.query(f'LWPOLYLINE[layer=="{layer}"]'))
        check(len(outlines) == len(items), f"Missing {layer} outlines")
        for poly, obj in zip(outlines, items):
            shape = Polygon(poly.get_points("xy"))
            check(
                poly.closed
                and shape.symmetric_difference(getattr(obj, attr)).area < 0.01,
                f"Incorrect DXF {layer} on {obj.id}",
            )
    strips = list(m.query('LWPOLYLINE[layer=="A-APPR"]'))
    check(
        len(strips) == len(paths)
        and all(
            poly.closed
            and Polygon(poly.get_points("xy"))
            .symmetric_difference(Polygon(points))
            .area
            < 0.01
            for poly, points in zip(strips, paths)
        ),
        "Incorrect DXF door approaches",
    )
    faces = list(m.query('LINE[layer=="A-FRONT"]'))
    labels = list(m.query('TEXT[layer=="A-FURN-ID"]'))
    check(len(labels) == len(faces) == len(items), "Missing DXF labels or front edges")
    for obj, edge, label in zip(items, faces, labels):
        a, b = front(obj)
        check(
            label.dxf.text == obj.id
            and dist(tuple(label.dxf.insert)[:2], obj.at) < 0.001
            and dist(tuple(edge.dxf.start)[:2], a) < 0.001
            and dist(tuple(edge.dxf.end)[:2], b) < 0.001,
            f"Incorrect DXF location or orientation for {obj.id}",
        )
    return {**report, "item_outlines": len(items), "clearance_outlines": len(items)}


def sidebar(pen, plan, items, conflicts, paths):
    w, h = PAPERS[plan.paper]
    x, right = w - 65, w - 13
    pen.line((x - 5, 29), (x - 5, h - 8), INK, 0.25)
    y = h - 18
    pen.text(x, y, "Equipment & furniture", 10, INK, True, max_width=52)
    y -= 8
    color = RED if conflicts else TEAL
    pen.rect(x - 1, y - 2, 54, 6.5, color)
    status = (
        (
            "1 ITEM TO REVIEW"
            if len(conflicts) == 1
            else f"{len(conflicts)} ITEMS TO REVIEW"
        )
        if conflicts
        else "CHECKED IN PLAN"
    )
    pen.text(x + 1, y, status, 7, WHITE, True)
    pen.text(right - 1, y, f"{len(items)} total", 7, WHITE, True, "end")
    y -= 9
    pen.text(x, y, "ID  /  ROOM", 6.8, MID, True)
    pen.text(right, y, "TYPE  /  W × D  (" + plan.units + ")", 6.8, MID, True, "end")
    count = max(1, int((y - 94) / 11))
    for obj in items[:count]:
        y -= 6
        pen.line((x, y + 3.9), (right, y + 3.9), RULE, 0.13)
        pen.text(
            x, y, obj.id, 7.8, RED if obj.id in conflicts else TEAL, True, max_width=22
        )
        pen.text(
            right,
            y,
            obj.kind.replace("-", " ").title(),
            7.8,
            INK,
            True,
            "end",
            max_width=28,
        )
        y -= 5
        room = obj.room or "Outside room"
        if stringWidth(room, "Vera", 6.8) / PT > 23:
            room = "See items.csv"
        pen.text(x, y, room, 6.8, MID)
        unit = 25.4 if plan.units == "in" else 1
        dims = " × ".join(f"{v / unit:.1f}".removesuffix(".0") for v in obj.size)
        if stringWidth(dims, "Vera", 6.8) / PT > 27:
            dims = "See items.csv"
        pen.text(right, y, dims, 6.8, MID, False, "end")
    if len(items) > count:
        pen.text(x, y - 6, f"+ {len(items) - count} more in items.csv", 7, MID, True)
    pen.line((x, 81), (right, 81), RULE)
    pen.line((x, 76), (x + 6, 76), TEAL, 0.9)
    pen.text(x + 8, 75, "Front edge", 7.3)
    pen.line((x, 70), (x + 6, 70), AMBER, 0.25)
    pen.text(x + 8, 69, "Service area", 7.3)
    if paths:
        pen.line((x + 29, 70), (x + 35, 70), BLUE, 0.25)
        pen.text(x + 37, 69, "Approach", 7)
    pen.line((x, 65), (right, 65), RULE)
    pen.text(x, 59, "PLOT CHECK", 6.8, TEAL, True)
    pen.text(x, 54, "Print at 100% / Actual size", 7.2)
    length, legend = sheet.bar(plan)
    pen.line((x, 44), (x + length, 44), INK, 0.24)
    for i in range(4):
        pen.rect(
            x + length * i / 4,
            44,
            length / 4,
            1.7,
            INK if i % 2 == 0 else WHITE,
            INK,
            0.15,
        )
    pen.text(x, 40, "0", 7)
    pen.text(x + length, 40, legend, 7, INK, True, "end")
    pen.text(x, 34.8, f"Bar measures {length:.2f} mm", 6.8, MID)
    pen.text(right - 5, 51, "N", 8.5, INK, True, "middle")
    pen.polygon(
        [(right - 5, 49), (right - 2, 38), (right - 5, 40.5), (right - 8, 38)], INK
    )


def write_sheet(stage, plan, notes, items, conflicts, paths):
    w, h = PAPERS[plan.paper]
    plot = sheet.frame(plan, notes)
    pen = sheet.Pen(w, h)
    pen.rect(8, 8, w - 16, h - 16, WHITE, INK, 0.32)
    pen.line((8, 29), (w - 8, 29), INK, 0.32)
    sheet.plan_view(pen, plan, notes, plot)
    for points in paths:
        for a, b in itertools.pairwise([*points, points[0]]):
            pen.line(plot(a), plot(b), BLUE, 0.22)
    frame = box(*plan.bounds)
    missing = []
    clipped = []
    label_boxes = []
    for obj in items:
        zone = frame.intersection(obj.zone)
        if not frame.covers(obj.zone):
            clipped.append(obj.id)
        if zone.area and any(obj.clearance):
            a, b, u, v = zone.bounds
            x, y = plot((a, b))
            pen.rect(
                x,
                y,
                (u - a) / plan.scale,
                (v - b) / plan.scale,
                None,
                RED if obj.id in conflicts else AMBER,
                0.23,
            )

    for obj in items:
        body = frame.intersection(obj.body)
        if not body.area:
            missing.append(obj.id)
            continue
        x, y, u, v = body.bounds
        a, b = plot((x, y))
        width, height = (u - x) / plan.scale, (v - y) / plan.scale
        error = obj.id in conflicts
        color = RED if error else TEAL
        if not error:
            pen.rect(a, b, width, height, "#CCE8E1")
        vertices = list(body.exterior.coords)
        for start, end in itertools.pairwise(vertices):
            pen.line(plot(start), plot(end), color, 0.42 if error else 0.25)
        edge = LineString(front(obj)).intersection(frame)
        if edge.length:
            pen.line(*map(plot, edge.coords), color, 0.94)
        vertical = height > width and width < 10
        length, thickness = (height, width) if vertical else (width, height)
        size = min(8, (length - 1.5) * PT / stringWidth(obj.id, "VeraBold", 1))
        if thickness > 4 and size >= 5.5:
            offset = 0.36 * size / PT
            span = stringWidth(obj.id, "VeraBold", size) / PT / 2 + 0.45
            dx, dy = (1.8, span) if vertical else (span, 1.8)
            for tx, ty in (
                (0.5, 0.5),
                (0.5, 0.75),
                (0.5, 0.25),
                (0.25, 0.5),
                (0.75, 0.5),
            ):
                cx, cy = a + width * tx, b + height * ty
                label = box(cx - dx, cy - dy, cx + dx, cy + dy)
                if box(a, b, a + width, b + height).covers(label) and all(
                    label.disjoint(prior) for prior in label_boxes
                ):
                    label_boxes.append(label)
                    pen.text(
                        cx + (offset if vertical else 0),
                        cy - (0 if vertical else offset),
                        obj.id,
                        size,
                        RED if error else INK,
                        True,
                        "middle",
                        vertical,
                    )
                    break
            else:
                missing.append(obj.id)
        else:
            missing.append(obj.id)

    sidebar(pen, plan, items, conflicts, paths)
    sheet.title_block(pen, plan, "A-102", "FURNITURE LAYOUT")
    (stage / "layout.pdf").write_bytes(renderPDF.drawToString(pen.drawing, invariant=1))
    svg = (
        renderSVG.drawToString(pen.drawing)
        .replace(
            "font-family: VeraBold;",
            "font-family: DejaVu Sans,sans-serif; font-weight:bold;",
        )
        .replace("font-family: Vera;", "font-family: DejaVu Sans,sans-serif;")
    )
    (stage / "review.svg").write_text(svg, encoding="utf8")
    check(
        ElementTree.parse(stage / "review.svg").getroot().tag.endswith("svg"),
        "Invalid layout preview",
    )
    return missing, clipped


def verify_pdf(path, plan, notes, items):
    w, h = PAPERS[plan.paper]
    reader = PdfReader(path)
    check(len(reader.pages) == 1, "Expected one layout sheet")
    page = reader.pages[0]
    check(page.user_unit == 1 and not page.rotation, "Invalid PDF orientation")
    for rect in (page.mediabox, page.cropbox):
        check(
            dist([float(c) / PT for c in rect], (0, 0, w, h)) < 0.01,
            "Incorrect layout page size",
        )
    text = page.extract_text()
    check(
        "A-102" in text and sheet.scale_label(plan) in text and plan.title in text,
        "Incorrect layout title or scale",
    )
    actual = list(segments(page))
    plot = sheet.frame(plan, notes)
    bar = sheet.bar(plan)[0]
    expected = [((w - 65, 44), (w - 65 + bar, 44))]
    expected.extend(tuple(map(plot, d.line)) for d in notes.dimensions)
    expected.extend((plot(a), plot(b)) for op in plan.openings for a, b in op.lines)
    # Reconstruct visible dimensions from input centers, local sizes and turns.
    # Drawing order and the direction of each exported line do not matter.
    left, bottom, right, top = plan.bounds
    edges = []
    for obj in items:
        x, y = obj.at
        width, depth = obj.size if obj.angle % 180 == 0 else obj.size[::-1]
        a, b = max(left, x - width / 2), max(bottom, y - depth / 2)
        u, v = min(right, x + width / 2), min(top, y + depth / 2)
        if u > a and v > b:
            corners = [
                plot(point) for point in ((a, b), (u, b), (u, v), (a, v), (a, b))
            ]
            edges.extend(itertools.pairwise(corners))
    for a, b in expected + edges:
        check(
            any(
                (dist(a, u) < 0.005 and dist(b, v) < 0.005)
                or (dist(a, v) < 0.005 and dist(b, u) < 0.005)
                for u, v in actual
            ),
            f"Incorrect plotted line at {a} to {b} mm",
        )
    return {
        "paper_mm": [w, h],
        "bar_mm": round(bar, 3),
        "footprint_edges": len(edges),
        "dimensions_verified": len(notes.dimensions),
        "openings_verified": len(plan.openings),
    }


def draw(stage, plan, items, conflicts, zones):
    paths = [
        list(ring.coords)[:-1]
        for zone in zones.values()
        for area in get_parts(zone)
        if area.area
        for ring in [area.exterior, *area.interiors]
    ]
    notes = annotations(plan)
    # Reflow room labels against furniture. The source sheet retains all original annotations.
    obstacles = [obj.zone.buffer(plan.scale * 1.5) for obj in items] + [
        op.sector for op in plan.openings if op.hinge
    ]
    obstacles.extend(zones.values())
    s = plan.scale
    obstacles.extend(
        box(x - 4 * s, y - 2.2 * s, x + 4 * s, y + 2.2 * s)
        for x, y in notes.tags.values()
    )
    obstacles.extend(LineString(d.line).buffer(3.5 * s) for d in plan.dimensions)
    avoid = union_all(obstacles)
    labels = []
    omitted = []
    for room in plan.rooms:
        x, y, u, v = room.polygon.bounds
        for anchor in (
            room.at,
            ((x + u) / 2, y + 0.16 * (v - y)),
            ((x + u) / 2, v - 0.16 * (v - y)),
        ):
            try:
                labels.append(room_label(plan, replace(room, at=anchor), avoid))
                break
            except ValueError:
                continue
        else:
            omitted.append(room.name)
    notes = replace(notes, labels=labels)
    cad = export_dxf(stage / "layout.dxf", plan, notes, items, paths)
    missing, clipped = write_sheet(stage, plan, notes, items, conflicts, paths)
    return {
        "dxf": cad,
        "pdf": verify_pdf(stage / "layout.pdf", plan, notes, items),
        "omitted_room_labels": omitted,
        "omitted_item_labels": missing,
        "clipped_to_plan": clipped,
        "omitted_opening_chains": notes.omitted,
    }
