"""Full-size, unmirrored machining faces with local XY datums and separate notes."""

import math
from collections import defaultdict
from dataclasses import dataclass

import ezdxf
from ezdxf import units, zoom

from ..parts.catalog import require
from .solids import local
from .types import Op, Piece

# XDATA links each contour to its piece, face and operation in the job.
APPID = "CADWORKSHOP"
LAYERS = {"STOCK": 7, "BORES": 4, "POCKETS": 3, "LABELS": 2, "SCHEDULE": 7}
EPS = 1e-7  # Exchange coordinates in mm, independent of stock or fit allowances.


def mm(n):
    return f"{n:.6f}".rstrip("0").rstrip(".")


@dataclass
class Face:
    piece: Piece
    side: str
    ops: list[Op]
    size: tuple
    labels: list
    width: float
    height: float
    origin: tuple = (0, 0)


def face_view(piece, side, ops, h):
    """Keep schedule columns outside the stock, including on narrow edges."""
    axis = "xyz".index(side[0])
    i, j = [k for k in range(3) if k != axis]
    w, d = piece.size[i], piece.size[j]
    title = f"{piece.id}   /   {side}   /   {mm(w)} x {mm(d)} mm"
    depth_axis = ("-" if side[1] == "+" else "+") + side[0].upper()
    datum = f"UV map     U +{'XYZ'[i]}     V +{'XYZ'[j]}     Depth {depth_axis}     Stock {mm(piece.size[axis])} mm"
    labels = [
        ("LABELS", title, 0, d + 4 * h, 1.4 * h),
        ("LABELS", datum, 0, d + 1.5 * h, h),
    ]
    if ops:
        rows = [("Operation", "Type", "U", "V", "Size", "Depth")]
        for op in ops:
            size = (
                "Dia " + mm(op.size[0])
                if len(op.size) == 1
                else " x ".join(map(mm, op.size))
            )
            rows.append((op.id, op.kind, *map(mm, op.uv), size, mm(op.depth)))
        x = 0
        for col in zip(*rows, strict=True):
            for index, value in enumerate(col, 1):
                labels.append(("SCHEDULE", value, x, -2.25 * index * h, h))
            # Reserve room for wide glyphs with the standard DXF text style.
            x += (max(map(len, col)) * 1.5 + 2.5) * h
        footer = "UV from lower left in mm     Bore center / pocket lower left"
        labels.append(("SCHEDULE", footer, 0, -2.25 * (len(rows) + 1) * h, h))
    else:
        labels.append(("SCHEDULE", "Plain stock", 0, -2.25 * h, h))
    right = max(x + len(value) * height * 1.55 for _, value, x, y, height in labels)
    bottom = min(y for _, value, x, y, height in labels) - h
    return Face(
        piece, side, ops, (w, d), labels, max(w, right) + 7 * h, d + 12 * h - bottom
    )


def layout(job):
    require(job.pieces, "Machining DXF requires stock")
    ids = {p.id for p in job.pieces}
    require(len(ids) == len(job.pieces), "Duplicate stock ID")
    require(
        len({o.id for o in job.operations}) == len(job.operations),
        "Duplicate operation ID",
    )
    groups = defaultdict(lambda: defaultdict(list))
    for op in job.operations:
        require(
            op.piece in ids and op.face in ("x-", "x+", "y-", "y+", "z-", "z+"),
            f"Invalid machining face on {op.id}",
        )
        require(len(op.uv) == 2, f"Invalid UV coordinates on {op.id}")
        groups[op.piece][op.face].append(op)

    h = min(10, max(2.5, max(max(p.size) for p in job.pieces) / 160))
    views = []
    for piece in job.pieces:
        require(
            sorted(piece.axes) == [0, 1, 2]
            and len(piece.size) == 3
            and min(piece.size) > 0,
            f"Invalid stock axes or dimensions on {piece.id}",
        )
        # An unmachined part still gets a dimensioned principal face.
        sides = groups[piece.id] or {"xyz"[piece.axes[2]] + "+": []}
        for side, ops in sorted(sides.items()):
            for op in ops:
                # Check the same stock limits and depth as the machined STEP.
                local(piece, op)
            views.append(face_view(piece, side, ops, h))

    # Try alternate row widths, keeping faces in assembly order. Prefer a
    # compact landscape arrangement, with stock tops aligned within a row.
    def pack(limit):
        x, top, row_height, width = 0, 0, 0, 0
        positions = []
        for view in views:
            if x and x + view.width > limit:
                top -= row_height
                x = row_height = 0
            positions.append((x, top - view.size[1]))
            row_height = max(row_height, view.height)
            x += view.width
            width = max(width, x)
        return max(width / 1.5, row_height - top), positions

    target = math.sqrt(1.5 * sum(v.width * v.height for v in views))
    _, positions = min(pack(target * s) for s in (0.75, 1, 1.25, 1.5, 1.75, 2))
    for view, origin in zip(views, positions, strict=True):
        view.origin = origin
    return views


def outline(x, y, w, d):
    return [(x, y), (x + w, y), (x + w, y + d), (x, y + d)]


def tags(view, op=None):
    result = [(1000, view.piece.id), (1000, view.side)]
    if op:
        result.extend([(1000, op.id), (1000, op.kind), (1040, op.depth)])
    return result


def write(path, job):
    doc = ezdxf.new("R2010", units=units.MM)
    doc.header["$MEASUREMENT"] = 1
    doc.header["$LUPREC"] = 6
    doc.appids.add(APPID)
    for name, color in LAYERS.items():
        doc.layers.add(name, color=color)
    model = doc.modelspace()
    xmin = ymin = math.inf
    xmax = ymax = -math.inf
    for view in layout(job):
        x, y = view.origin
        w, d = view.size
        xmin = min(xmin, x)
        ymin = min(ymin, y)
        xmax = max(xmax, x + w)
        ymax = max(ymax, y + d)
        border = model.add_lwpolyline(
            outline(x, y, w, d), close=True, dxfattribs={"layer": "STOCK"}
        )
        border.set_xdata(APPID, tags(view))
        for op in view.ops:
            u, v = op.uv
            if len(op.size) == 1:
                entity = model.add_circle(
                    (x + u, y + v), op.size[0] / 2, dxfattribs={"layer": "BORES"}
                )
            else:
                entity = model.add_lwpolyline(
                    outline(x + u, y + v, *op.size),
                    close=True,
                    dxfattribs={"layer": "POCKETS"},
                )
            entity.set_xdata(APPID, tags(view, op))
        for layer, value, dx, dy, h in view.labels:
            lx = x + dx
            ly = y + dy
            xmin = min(xmin, lx)
            ymin = min(ymin, ly)
            xmax = max(xmax, lx + len(value) * h * 1.55)
            ymax = max(ymax, ly + h)
            model.add_text(value, height=h, dxfattribs={"layer": layer}).set_placement(
                (lx, ly)
            )
    if xmin < xmax and ymin < ymax:
        cx = (xmin + xmax) / 2
        cy = (ymin + ymax) / 2
        hw = (xmax - xmin) * 1.08 / 2
        hh = (ymax - ymin) * 1.08 / 2
        zoom.window(model, (cx - hw, cy - hh), (cx + hw, cy + hh))
    doc.saveas(path)


def near(a, b):
    return abs(a - b) <= EPS


def rectangle(entity, layer, x, y, w, d):
    require(
        entity.dxftype() == "LWPOLYLINE"
        and entity.dxf.layer == layer
        and entity.closed
        and len(entity) == 4
        and not entity.has_arc
        and not entity.has_width
        and near(entity.dxf.elevation, 0),
        f"Invalid {layer} rectangle in machining DXF",
    )
    # Verify the four edges in local coordinates, including corner order.
    a, b, c, d0 = entity.get_points("xy")
    require(
        all(
            math.dist(pt, expected) <= EPS
            for pt, expected in [
                (a, (x, y)),
                (b, (x + w, y)),
                (c, (x + w, y + d)),
                (d0, (x, y + d)),
            ]
        ),
        f"Changed {layer} size or placement in machining DXF",
    )


def verify(path, job):
    doc = ezdxf.readfile(path)
    audit = doc.audit()
    require(
        doc.units == units.MM
        and doc.header["$MEASUREMENT"] == 1
        and not audit.has_errors
        and not audit.has_fixes,
        "Invalid machining DXF or units",
    )
    require(
        APPID in doc.appids
        and all(
            name in doc.layers
            and doc.layers.get(name).is_on()
            and not doc.layers.get(name).is_frozen()
            for name in LAYERS
        ),
        "Missing or hidden machining DXF layers or IDs",
    )
    geometry = {}
    labels = []
    for entity in doc.modelspace():
        attr = entity.dxf
        require(
            entity.dxftype() in ("TEXT", "CIRCLE", "LWPOLYLINE")
            and not attr.invisible
            and math.dist(attr.extrusion, (0, 0, 1)) <= EPS
            and near(attr.thickness, 0),
            "Unexpected, hidden or nonplanar machining DXF entity",
        )
        if entity.dxftype() == "TEXT":
            labels.append(attr)
        else:
            require(entity.has_xdata(APPID), "Missing machining geometry ID")
            data = entity.get_xdata(APPID)
            key = tuple(tag.value for tag in data if tag.code == 1000)
            require(key not in geometry, "Duplicate machining geometry ID")
            geometry[key] = entity

    def fetch(view, op=None):
        expected = tags(view, op)
        key = tuple(value for code, value in expected if code == 1000)
        entity = geometry.pop(key, None)
        require(
            entity is not None and list(entity.get_xdata(APPID)) == expected,
            f"Missing or changed machining ID or depth for {key}",
        )
        return entity

    views = layout(job)
    bores = 0
    expected_labels = []
    for view in views:
        x, y = view.origin
        rectangle(fetch(view), "STOCK", x, y, *view.size)
        for op in view.ops:
            item = fetch(view, op)
            u, v = op.uv
            if len(op.size) == 1:
                require(
                    item.dxftype() == "CIRCLE"
                    and item.dxf.layer == "BORES"
                    and math.dist(item.dxf.center, (x + u, y + v, 0)) <= EPS
                    and near(item.dxf.radius * 2, op.size[0]),
                    f"DXF bore center or diameter changed on {op.id}",
                )
                bores += 1
            else:
                rectangle(item, "POCKETS", x + u, y + v, *op.size)
        expected_labels.extend(
            (layer, value, (x + dx, y + dy, 0), h)
            for layer, value, dx, dy, h in view.labels
        )
    require(
        not geometry and len(labels) == len(expected_labels),
        "Unexpected DXF geometry or missing schedule",
    )
    for a, (layer, value, pt, h) in zip(labels, expected_labels, strict=True):
        require(
            a.layer == layer
            and a.text == value
            and math.dist(a.insert, pt) <= EPS
            and a.hasattr("align_point")
            and math.dist(a.align_point, pt) <= EPS
            and a.style == "Standard"
            and near(a.height, h)
            and near(a.rotation, 0)
            and near(a.width, 1)
            and not (a.halign or a.valign or a.oblique or a.text_generation_flag),
            "Machining DXF label or operation schedule changed",
        )
    return {
        "dxf_faces": len(views),
        "dxf_operations": len(job.operations),
        "dxf_bores": bores,
        "dxf_pockets": len(job.operations) - bores,
        "dxf_pieces": len(job.pieces),
        "dxf_units": "mm",
    }
