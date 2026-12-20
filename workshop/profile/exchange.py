"""Read back the flat pattern, exact solid, and both geometry-only print meshes."""

import json
import math
from dataclasses import replace

import ezdxf
import numpy as np
from build123d import GeomType
from shapely import LineString, MultiLineString

from ..buildings.viewer import page
from ..parts import inspection
from ..parts.catalog import require
from ..review.assembly import Item
from ..review.delta import step_solid
from ..review.model import mesh
from .sheet import sheet


def drawing(stage, plate):
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    model = doc.modelspace()
    doc.layers.add("OUTLINE", color=7)
    doc.layers.add("BORES", color=4)
    model.add_lwpolyline(plate.polygon, close=True, dxfattribs={"layer": "OUTLINE"})
    for hole in plate.holes:
        model.add_circle(
            (hole.x, hole.y), hole.diameter / 2, dxfattribs={"layer": "BORES"}
        )
    doc.saveas(stage / "profile.dxf")
    (stage / "review.svg").write_text(sheet(plate), encoding="utf8")
    info = plate.info
    name = info["name"]
    body = step_solid((stage / "model.step").read_bytes())
    member = mesh(Item(name, body, "model"))
    summary = f"{plate.width:g} × {plate.depth:g} × {plate.height:g} mm    /    {len(plate.holes)} through holes"
    (stage / "model.html").write_text(
        page(json.dumps([[member]], separators=(",", ":")), name, summary),
        encoding="utf8",
    )
    (stage / "print.md").write_text(
        f"# {name} · {info['profile']}\n\n{summary}\n\n{info['limits']}\n\n"
        "1. Measure several independent spans and the through holes before relying on a trace.\n"
        "2. Import print.3mf at 100% in mm. Choose the actual printer, nozzle, material and layers.\n"
        "3. Center on the bed with the flat face down. Inspect the margins, narrow webs and layer preview.\n"
        "4. Check a cooled test piece against the original and record any fit corrections in the source.\n",
        encoding="utf8",
    )


def close(actual, expected):
    return np.allclose(actual, expected, rtol=0, atol=inspection.CAD_EPS)


def dxf_check(path, plate):
    doc = ezdxf.readfile(path)
    entities = list(doc.modelspace())
    require(
        doc.units == ezdxf.units.MM and len(entities) == 1 + len(plate.holes),
        "DXF units or entity count changed",
    )
    border = entities[0]
    require(
        border.dxftype() == "LWPOLYLINE"
        and border.dxf.layer == "OUTLINE"
        and border.closed
        and len(border) == len(plate.polygon)
        and close(list(border.get_points("xy")), plate.polygon)
        and not border.has_arc
        and not border.has_width
        and close(border.dxf.extrusion, (0, 0, 1))
        and close(border.dxf.elevation, 0),
        "DXF profile differs from the original polygon",
    )
    for item, h in zip(entities[1:], plate.holes, strict=True):
        require(
            item.dxftype() == "CIRCLE"
            and item.dxf.layer == "BORES"
            and close(item.dxf.extrusion, (0, 0, 1))
            and close(
                (*item.dxf.center, item.dxf.radius * 2), (h.x, h.y, 0, h.diameter)
            ),
            "DXF bore mismatch",
        )
    return {
        "units": "mm",
        "closed": True,
        "vertices": len(border),
        "verified_bores": len(plate.holes),
    }


def step_check(path, plate):
    body = step_solid(path.read_bytes())
    box = body.bounding_box()
    outline = LineString([*plate.polygon, plate.polygon[0]])
    left, bottom, right, top = outline.bounds
    require(
        close([*box.min, *box.max], [left, bottom, 0, right, top, plate.height]),
        "STEP placement mismatch",
    )
    require(
        math.isclose(body.volume, plate.volume, abs_tol=0.001, rel_tol=1e-7),
        "STEP volume mismatch",
    )
    edges = body.edges()
    rings = [
        (*e.arc_center, 2 * e.radius)
        for e in edges
        if e.geom_type == GeomType.CIRCLE and e.is_closed
    ]
    require(len(rings) == 2 * len(plate.holes), "STEP bore count changed")
    segments = [
        (e.start_point(), e.end_point()) for e in edges if e.geom_type == GeomType.LINE
    ]
    for z in (0, plate.height):
        perimeter = MultiLineString(
            [
                [(a.X, a.Y), (b.X, b.Y)]
                for a, b in segments
                if abs(a.Z - z) <= inspection.CAD_EPS
                and abs(b.Z - z) <= inspection.CAD_EPS
            ]
        )
        require(
            abs(perimeter.length - outline.length) <= inspection.CAD_EPS
            and perimeter.hausdorff_distance(outline) <= inspection.CAD_EPS,
            "STEP perimeter mismatch",
        )
        for hole in plate.holes:
            require(
                any(close(r, (hole.x, hole.y, z, hole.diameter)) for r in rings),
                "STEP bore position or diameter changed",
            )
    return {
        "solids": 1,
        "volume_mm3": round(body.volume, 6),
        "verified_bores": len(plate.holes),
        "verified_perimeters": 2,
    }


def mesh_check(triangles, plate, ox, oy):
    """Require the same outline even for substitutions of equal volume and bounds."""
    centered = replace(
        plate, holes=tuple(replace(h, x=h.x - ox, y=h.y - oy) for h in plate.holes)
    )
    result = inspection.mesh(triangles - [ox, oy, 0], centered)
    outline = LineString([*plate.polygon, plate.polygon[0]])
    eps = inspection.MESH_EPS
    heights = triangles[:, :, 2]
    require(
        (np.minimum(abs(heights), abs(heights - plate.height)) <= eps).all(),
        "Unexpected intermediate mesh layer",
    )
    for z in (0, plate.height):
        # Side triangles each have two vertices on one rim and a third on the
        # opposite face. Discard circular edges, already verified above.
        at = abs(heights - z) <= eps
        sides = at.sum(axis=1) == 2
        pairs = triangles[sides][at[sides]].reshape(-1, 2, 3)[:, :, :2]
        for hole in plate.holes:
            radius = np.linalg.norm(pairs - [hole.x, hole.y], axis=2)
            pairs = pairs[~(abs(radius - hole.diameter / 2) <= eps).all(axis=1)]
        perimeter = MultiLineString(pairs.tolist())
        require(
            perimeter.hausdorff_distance(outline) <= eps
            and abs(perimeter.length - outline.length) <= eps * len(plate.polygon),
            "Mesh perimeter mismatch",
        )
    return result | {"verified_perimeters": 2}


def inspect(stage, plate):
    # The existing mesh inspector expects centered coordinates. Translate both
    # sides of the comparison by the design datum, never by the observed mesh.
    ox = min(x for x, y in plate.polygon) + plate.width / 2
    oy = min(y for x, y in plate.polygon) + plate.depth / 2
    checks = {
        "dxf": dxf_check(stage / "profile.dxf", plate),
        "step": step_check(stage / "model.step", plate),
    }
    mesh_plate = plate.for_mesh()
    for fmt, read in (
        ("3mf", inspection.triangles_3mf),
        ("stl", inspection.triangles_stl),
    ):
        checks[fmt] = mesh_check(read(stage / f"print.{fmt}"), mesh_plate, ox, oy)
    return checks
