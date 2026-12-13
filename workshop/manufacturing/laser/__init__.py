"""Flat profile checks and kerf-compensated sheet layouts."""

import csv
from math import ceil, floor

from shapely import box

from ...cutting import packing
from ...parts.catalog import number, require, schema
from . import dxf, view
from .dxf import nominal_dxf as nominal_dxf
from .geometry import EPS, read

KINDS = ("profile", "part")


def _settings(config):
    keys = "quantity kerf_mm sheet_mm edge_margin_mm spacing_mm min_web_mm rotate"
    schema(config, keys.split(), "laser")
    qty = config["quantity"]
    require(
        type(qty) is int and 1 <= qty <= 100,
        "quantity must be an integer from 1 to 100",
    )
    require(type(config["rotate"]) is bool, "rotate must be true or false")
    size = config["sheet_mm"]
    require(
        isinstance(size, list) and len(size) == 2, "sheet_mm requires [width, height]"
    )
    for v in size:
        number(v, "sheet_mm", 1, 10000)
    number(config["kerf_mm"], "kerf_mm", 0.001, 5)
    number(config["edge_margin_mm"], "edge_margin_mm", 0, 1000)
    number(config["spacing_mm"], "spacing_mm", 0.01, 100)
    number(config["min_web_mm"], "min_web_mm", 0.01, 100)


def _table(path, columns, rows):
    values = [columns.split()] + [
        [str(round(x, 9) if isinstance(x, float) else x) for x in row] for row in rows
    ]
    with path.open("x", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerows(values)
    with path.open(encoding="utf-8", newline="") as stream:
        require(
            list(csv.reader(stream)) == values, f"Incorrect schedule in {path.name}"
        )


def _layout(cut, config):
    # Reserve the full swept beam envelope, rounding occupied sizes up and
    # available sizes down to the packing grid. Ignore only floating-point dust.
    def up(v):
        return ceil(v * packing.TICKS - 1e-6)

    kerf = config["kerf_mm"]
    x0, y0, x1, y1 = cut.outside.bounds
    w, h = up(x1 - x0 + kerf), up(y1 - y0 + kerf)
    pieces = [
        packing.Piece(f"P{i + 1:03d}", "laser", w, h, "none")
        for i in range(config["quantity"])
    ]
    size = tuple(floor(v * packing.TICKS + 1e-6) for v in config["sheet_mm"])
    rotate = config["rotate"]
    margin = up(config["edge_margin_mm"])
    gap = up(config["spacing_mm"])
    stocks = packing.sheets(pieces, size, margin, gap, rotate, search=True)
    packing.verify(stocks, pieces, gap, rotate)
    return stocks


def _place(cut, config, stock, name, rows):
    """Locate true DXF geometry and check its clearance in sheet coordinates."""
    width, height = config["sheet_mm"]
    kerf = config["kerf_mm"]
    shapes = []
    boxes = []
    for piece, rect, turn in stock.layouts:
        rx, ry, *_ = cut.outside.placed(turn, 0, 0).bounds
        dx = packing.mm(rect.x) + kerf / 2 - rx
        dy = packing.mm(rect.y) + kerf / 2 - ry
        outline = cut.outside.placed(turn, dx, dy)
        left, bottom, right, top = outline.bounds
        footprint = box(left, bottom, right, top)
        require(
            min(left, bottom, width - right, height - top) + EPS
            >= config["edge_margin_mm"] + kerf / 2,
            "Cut infringes the sheet edge margin",
        )
        require(
            all(
                footprint.distance(other) + EPS >= config["spacing_mm"] + kerf
                for other in boxes
            ),
            "Insufficient space between swept cuts",
        )
        boxes.append(footprint)
        shapes.append((tuple(h.placed(turn, dx, dy) for h in cut.holes), outline))
        rows.append((name, piece, 90 if turn else 0, dx, dy, left, bottom, right, top))
    return shapes


def _contours(part, cut, kerf):
    for i, (a, b) in enumerate(zip(part.paths, cut.paths, strict=True), 1):
        outer = a is part.outside
        yield (
            "outside" if outer else f"H{i:02d}",
            "CUT_OUTER" if outer else "CUT_INNER",
            a.length,
            kerf / 2 if outer else -kerf / 2,
            b.length,
            2 * a.radius if a.circle else "",
            2 * b.radius if b.circle else "",
            *(a.points[0] if a.circle else ("", "")),
        )


def run(config, source, output):
    """Create one nominal reference, compensated profiles and laid-out sheets."""
    _settings(config)
    part = read(source)
    kerf = config["kerf_mm"]
    cut = part.compensate(kerf, config["min_web_mm"])
    stocks = _layout(cut, config)
    qty = config["quantity"]
    width, height = config["sheet_mm"]
    perimeter = sum(loop.length for loop in cut.paths)
    length = qty * perimeter / 1000
    utilization = 100 * qty * part.area / (width * height * len(stocks))
    placements = []
    sheets = []
    for name, shape in (("nominal", part), ("compensated", cut)):
        dxf.write(output / (name + ".dxf"), [(shape.holes, shape.outside)])
    for i, stock in enumerate(stocks, 1):
        name = f"sheet-{i:03d}"
        shapes = _place(cut, config, stock, name, placements)
        dxf.write(output / (name + ".dxf"), shapes)
        n = len(shapes)
        sheets.append(
            (
                name,
                name + ".dxf",
                width,
                height,
                part.thickness,
                n,
                n * len(cut.paths),
                n * perimeter,
                n * part.area,
                100 * n * part.area / (width * height),
            )
        )
        if i == 1:
            view.preview(
                output / "preview.svg",
                part,
                cut,
                config,
                shapes,
                len(stocks),
                length,
                utilization,
            )
    _table(
        output / "contours.csv",
        "id layer nominal_length_mm offset_mm compensated_length_mm nominal_diameter_mm compensated_diameter_mm center_x_mm center_y_mm",
        _contours(part, cut, kerf),
    )
    _table(
        output / "placements.csv",
        "sheet piece turn_ccw_deg translate_x_mm translate_y_mm path_xmin_mm path_ymin_mm path_xmax_mm path_ymax_mm",
        placements,
    )
    _table(
        output / "sheets.csv",
        "sheet dxf width_mm height_mm thickness_mm pieces contours centerline_length_mm finished_area_mm2 utilization_percent",
        sheets,
    )
    return {
        "metrics": {
            "Compensated length (m)": round(length, 9),
            "Stock sheets": len(stocks),
            "Pieces": qty,
            "Stock utilization (%)": round(utilization, 6),
            "Required thickness (mm)": round(part.thickness, 9),
            "Kerf (mm)": kerf,
            "Closed contours": qty * len(cut.paths),
            "Finished area per part (mm²)": round(part.area, 9),
            "Nominal length per part (mm)": round(
                sum(loop.length for loop in part.paths), 9
            ),
        },
        "checks": {
            "Nominal bores, profile and extrusion agree with STEP": True,
            "Web, kerf clearance and offset topology": True,
            "Sheet identity, margins and swept path spacing": True,
            "Reopened DXF units, closed paths, coordinates and lengths": True,
            "Reopened preview and schedules": True,
        },
        "assumptions": [
            "Flat sheet matching the STEP thickness with constant kerf across the entire job.",
            "Spacing and margins apply beyond the swept cuts. Utilization counts the net finished area.",
            "Sheet origin is the lower left corner. Positive X runs right and positive Y runs up.",
        ],
        "limitations": [
            "Rectangular packing can leave usable stock. No common cuts or interlocking parts.",
            "Sharp internal corners will round. The neck screen cannot guarantee every local detail survives.",
            "Length excludes lead-ins and travel. No sequence, thermal model, settings or machine program.",
        ],
        "warnings": [
            "Verify material approval, thickness, shop clearances and kerf with a measured sample before use.",
            "Compensated and sheet DXFs include the offset. Applying a second offset changes the part size.",
        ],
    }
