"""Bounded declarative parameters and single-solid features, in millimetres."""

import ast
import keyword
import math
import operator
import re
from dataclasses import asdict, dataclass

from .. import core
from ..parts.catalog import Profile, number, profile, require, schema

BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
AXES = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}


def expression(value, parameters):
    """Interpret only simple real arithmetic. No compiled or executed expressions."""

    def bounded(x):
        return float(number(x, "expression", -1e6, 1e6))

    def calculate(node):
        if isinstance(node, ast.Name) and node.id in parameters:
            return bounded(parameters[node.id])
        if isinstance(node, ast.Constant):
            return bounded(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return calculate(node.operand) * (
                -1 if isinstance(node.op, ast.USub) else 1
            )
        if isinstance(node, ast.BinOp) and type(node.op) in BINARY:
            return bounded(
                BINARY[type(node.op)](calculate(node.left), calculate(node.right))
            )
        raise ValueError(f"Unknown parameter or unsupported expression {value!r}")

    if not isinstance(value, str):
        return bounded(value)
    require(
        value.isascii() and len(value) <= 160,
        "Dimension formulas allow up to 160 ASCII characters",
    )
    try:
        root = ast.parse(value.strip(), mode="eval")
        require(sum(1 for _ in ast.walk(root)) <= 80, "Dimension formula too complex")
        return calculate(root.body)
    except (ArithmeticError, SyntaxError) as exc:
        raise ValueError(f"Invalid dimension formula {value!r}") from exc


def estimate(volume, settings):
    schema(
        settings,
        [
            "density_g_cm3",
            "deposited_fraction",
            "extra_percent",
            "price_per_kg",
            "currency",
            "flow_mm3_s",
            "setup_min",
            "machine_per_hour",
        ],
        "estimate",
    )

    def field(key, low=0, high=1e6):
        return number(settings[key], key, low, high)

    require(
        isinstance(settings["currency"], str)
        and re.fullmatch("[A-Z]{3}", settings["currency"]),
        "Use a three-letter currency code",
    )
    full = volume * field("density_g_cm3", 0.01, 50) / 1000
    fraction = field("deposited_fraction", 0.001, 1)
    allowance = 1 + field("extra_percent", 0, 500) / 100
    grams = full * fraction * allowance
    minutes = (
        field("setup_min")
        + volume * fraction * allowance / field("flow_mm3_s", 0.001, 1000) / 60
    )
    material = grams * field("price_per_kg") / 1000
    machine = minutes / 60 * field("machine_per_hour")
    return {
        "inputs": settings,
        "solid_mass_g": round(full, 3),
        "part_mass_g": round(full * fraction, 3),
        "filament_g": round(grams, 3),
        "time_min": round(minutes, 2),
        "currency": settings["currency"],
        "material_cost": round(material, 2),
        "machine_cost": round(machine, 2),
        "total_cost": round(material + machine, 2),
    }


def _shell_estimate(body, printer, settings):
    """First-order perimeter/skin/20%-infill estimate matching mfg-fdm math."""
    lateral = 0.0
    horizontal = 0.0
    for face in body.faces():
        area = float(face.area)
        try:
            nz = abs(float(face.normal_at().Z))
        except Exception:
            nz = 0.0
        if nz >= 0.99:
            horizontal += area
        elif nz <= 0.05:
            lateral += area
        else:
            lateral += area * math.sqrt(max(0.0, 1.0 - nz * nz))
            horizontal += area * nz
    volume = float(body.volume)
    skin = min(volume, lateral * printer.wall + horizontal * printer.layer_mm * printer.min_layers)
    part_vol = skin + (volume - skin) * 0.20
    mass_g = part_vol * settings["density_g_cm3"] / 1000.0
    filament_area = math.pi * (1.75 / 2.0) ** 2
    return {
        "shell_infill_20_filament_g": round(mass_g, 3),
        "shell_infill_20_filament_m": round(part_vol / filament_area / 1000.0, 3),
    }


def primitive(row, params, body, printer, *, scale=1.0, bore_delta_mm=0.0):
    from build123d import Face, Plane, Pos, Solid, Wire

    def scalar(v):
        return expression(v, params)

    def dim(k):
        return number(scalar(row[k]) * scale, k, 0.01)

    def vector(key, count):
        v = row[key]
        require(
            isinstance(v, list) and len(v) == count,
            f"Expected {count} values for {key}",
        )
        return [number(scalar(x) * scale, key, -10000, 10000) for x in v]

    kind, op = row["shape"], row["op"]
    keys = ["id", "shape", "op"]
    if kind == "through":
        schema(row, keys + ["xy", "diameter"], kind)
        require(
            op == "cut" and body is not None,
            "Through holes require an existing solid and op=cut",
        )
        x, y = vector("xy", 2)
        bb = body.bounding_box()
        diameter = number(dim("diameter") + bore_delta_mm, "diameter", 0.01)
        tool = Pos(x, y, bb.min.Z - 1) * Solid.make_cylinder(
            diameter / 2, bb.size.Z + 2
        )
        return tool, {"xy": [x, y], "diameter": diameter}
    if kind in ("box", "tray"):
        schema(
            row,
            keys + ["size", "at"] + (["wall", "floor"] if kind == "tray" else []),
            kind,
        )
        at = vector("at", 3)
        sizes = vector("size", 3)
        for length in sizes:
            number(length, "box length", 0.01)
        w, d, h = sizes
        tool = Solid.make_box(w, d, h)
        values = {"at": at, "size": sizes}
        if kind == "tray":
            require(op == "add", "A tray must use op=add")
            t, base = dim("wall"), dim("floor")
            require(
                t >= printer.wall and 2 * t + 0.01 <= min(w, d),
                "Check tray wall against the printer profile and cavity width",
            )
            require(
                base + 1e-8 >= printer.layer_mm * printer.min_layers
                and base + 0.01 <= h,
                "Check tray floor thickness and cavity height",
            )
            tool = tool.cut(
                Pos(t, t, base) * Solid.make_box(w - 2 * t, d - 2 * t, h - base + 1)
            )
            values.update(wall=t, floor=base)
        return Pos(*at) * tool, values
    if kind == "cylinder":
        schema(
            row,
            keys + ["at", "diameter", "height"] + (["axis"] if "axis" in row else []),
            kind,
        )
        at = vector("at", 3)
        diameter, height = dim("diameter"), dim("height")
        axis = row.get("axis", "z")
        require(isinstance(axis, str) and axis in AXES, "Expected axis x, y or z")
        tool = Solid.make_cylinder(
            diameter / 2, height, plane=Plane(origin=tuple(at), z_dir=AXES[axis])
        )
        return tool, {"at": at, "diameter": diameter, "height": height, "axis": axis}
    if kind == "prism":
        from shapely import Polygon
        from shapely.geometry.polygon import orient

        schema(
            row,
            keys + ["at", "points", "height"] + (["axis"] if "axis" in row else []),
            kind,
        )
        at = vector("at", 3)
        height = dim("height")
        axis = row.get("axis", "z")
        require(isinstance(axis, str) and axis in AXES, "Expected axis x, y or z")
        raw_pts = row["points"]
        require(
            isinstance(raw_pts, list) and 3 <= len(raw_pts) <= 64,
            "Supply 3 to 64 [u, v] vertices for prism points",
        )
        pts = []
        for entry in raw_pts:
            require(
                isinstance(entry, list) and len(entry) == 2,
                "Each prism point must be [u, v]",
            )
            pts.append(
                [
                    number(scalar(entry[0]) * scale, "points", -10000, 10000),
                    number(scalar(entry[1]) * scale, "points", -10000, 10000),
                ]
            )
        if pts[0] == pts[-1]:
            pts.pop()
        require(len(pts) >= 3, "Supply at least 3 distinct prism vertices")
        poly = Polygon(pts)
        require(
            poly.is_valid and poly.is_simple and poly.area > 1e-4,
            "Prism points must form a simple, non-self-intersecting polygon",
        )
        ccw = list(orient(poly, sign=1.0).exterior.coords)[:-1]
        ccw = [[round(u, 6), round(v, 6)] for u, v in ccw]

        def _make_prism(verts):
            if axis == "z":
                world = [(at[0] + u, at[1] + v, at[2]) for u, v in verts]
                vec = (0.0, 0.0, height)
            elif axis == "x":
                world = [(at[0], at[1] + u, at[2] + v) for u, v in verts]
                vec = (height, 0.0, 0.0)
            else:
                world = [(at[0] + u, at[1], at[2] + v) for u, v in verts]
                vec = (0.0, height, 0.0)
            wire = Wire.make_polygon(world, close=True)
            return Solid.extrude(Face(wire), vec)

        tool = _make_prism(ccw)
        if tool.volume < 0:
            tool = _make_prism(list(reversed(ccw)))
        require(tool.volume > 1e-4, "Prism extrusion produced invalid volume")
        return tool, {"at": at, "points": ccw, "height": height, "axis": axis}
    raise ValueError(f"Unknown shape {kind!r}")


@dataclass
class Design:
    body: object
    printer: Profile
    info: dict
    mesh_body: object | None = None


def _build_features(features, params, printer, *, scale=1.0, bore_delta_mm=0.0):
    from OCP.BRepCheck import BRepCheck_Analyzer

    body = None
    before = 0.0
    ledger = {}
    for row in features:
        require(
            isinstance(row, dict) and {"id", "op", "shape"} <= row.keys(),
            "Each feature needs id, op and shape",
        )
        name = row["id"]
        require(
            isinstance(name, str) and name not in ledger, "Use distinct feature IDs"
        )
        core.valid_name(name)
        op = row["op"]
        require(
            op in ("add", "cut") and (body is not None or op == "add"),
            "Start with add, then use add or cut",
        )
        try:
            tool, values = primitive(
                row, params, body, printer, scale=scale, bore_delta_mm=bore_delta_mm
            )
            if body is None:
                updated = tool
            elif op == "add":
                updated = body.fuse(tool)
            else:
                updated = body.cut(tool)
            solids = updated.solids() if updated is not None else ()
            require(
                len(solids) == 1
                and BRepCheck_Analyzer(updated.wrapped, True, False).IsValid(),
                "Expected one connected, valid solid",
            )
            body = solids[0]
            vol = body.volume
            diff = vol - before
            require(
                diff > 1e-6 if op == "add" else diff < -1e-6,
                "Feature has no material effect",
            )
            before = vol
        except (ValueError, RuntimeError, TypeError) as exc:
            raise ValueError(f"Check feature {name}. {exc}") from exc
        ledger[name] = {
            "op": op,
            "shape": row["shape"],
            **values,
            "change_mm3": round(diff, 6),
        }
    return body, before, ledger


def resolve(data, overrides=None):
    schema(
        data,
        ["name", "kind", "units", "profile", "parameters", "features", "estimate"],
        "custom project",
    )
    require(
        data["kind"] == "custom" and data["units"] in ("mm", "in"),
        "A custom project uses kind=custom and units=mm or units=in",
    )
    source_units = data["units"]
    scale = 25.4 if source_units == "in" else 1.0
    require(
        isinstance(data["name"], str) and isinstance(data["profile"], str),
        "Expected project and profile names",
    )
    core.valid_name(data["name"])
    printer = profile(data["profile"])
    params = data["parameters"]
    require(
        isinstance(params, dict) and len(params) <= 64, "Supply up to 64 parameters"
    )
    overrides = overrides or {}
    require(
        overrides.keys() <= params.keys(), "Use existing parameter names for overrides"
    )
    params = params | overrides
    for key, v in params.items():
        require(
            re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", key)
            and not keyword.iskeyword(key),
            "Use simple names for parameters",
        )
        number(v, key, -1e6, 1e6)
    features = data["features"]
    require(
        isinstance(features, list) and 1 <= len(features) <= 96,
        "Supply 1 to 96 features in order",
    )
    body, before, ledger = _build_features(features, params, printer, scale=scale)
    box = body.bounding_box()
    require(abs(box.min.Z) <= 1e-5, "Place the bottom of the model on Z = 0")
    require(
        box.size.Z + 1e-8 >= printer.layer_mm * printer.min_layers,
        "Part below minimum layer count",
    )
    usable = [
        dim - (2 * printer.margin_mm if i < 2 else 0)
        for i, dim in enumerate(printer.build_mm)
    ]
    for axis, actual, limit in zip("XYZ", box.size, usable, strict=True):
        require(
            actual <= limit + 1e-5,
            f"Part exceeds usable printer {axis} dimension of {limit:g} mm",
        )
    through_info = bores(body, ledger, printer.wall)
    mesh_body = None
    mesh_bores = None
    bore_comp = 0.0
    if through_info and printer.hole_correction_mm != 0:
        bore_comp = printer.hole_correction_mm
        mesh_body, _, mesh_ledger = _build_features(
            features, params, printer, scale=scale, bore_delta_mm=bore_comp
        )
        mesh_bores = bores(mesh_body, mesh_ledger, printer.wall)
    est = estimate(before, data["estimate"])
    est["method"] = "bulk_fraction"
    est.update(_shell_estimate(body, printer, data["estimate"]))
    limits_msg = (
        f"Nominal STEP geometry; print.3mf/print.stl include {bore_comp:+g} mm vertical through-bore compensation. Verify fit, thin regions, supports, placement, slicer time and actual cost."
        if bore_comp != 0
        else "Nominal geometry. Verify fit, thin regions, supports, placement, slicer time and actual cost."
    )
    info = {
        "kind": "custom",
        "name": data["name"],
        "units": "mm",
        "profile": data["profile"],
        "printer": asdict(printer),
        "required_wall_mm": printer.wall,
        "parameters": params,
        "features": ledger,
        "through_bores": through_info,
        "envelope_mm": [round(n, 6) for n in box.size],
        "usable_bed_mm": usable,
        "volume_mm3": round(before, 6),
        "estimate": est,
        "limits": limits_msg,
    }
    if source_units == "in":
        info["source_units"] = "in"
    if bore_comp != 0:
        info["bore_compensation_mm"] = bore_comp
        info["mesh_through_bores"] = mesh_bores
    return Design(body, printer, info, mesh_body=mesh_body)


def bores(body, ledger, wall):
    """Require full circular rims and an unobstructed vertical path after later edits."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Circle
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape
    from build123d import Compound, Pos, Solid

    from ..review.delta import volume

    if not any(row["shape"] == "through" for row in ledger.values()):
        return {}
    bb = body.bounding_box()
    emap = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(body.wrapped, TopAbs_EDGE, emap)
    circles = []
    for idx in range(1, emap.Extent() + 1):
        edge = TopoDS.Edge_s(emap.FindKey(idx))
        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() != GeomAbs_Circle:
            continue
        if not (
            BRep_Tool.IsClosed_s(edge)
            or abs((curve.LastParameter() - curve.FirstParameter()) - 2 * math.pi)
            < 1e-5
        ):
            continue
        circ = curve.Circle()
        if abs(circ.Axis().Direction().Z()) <= 0.999999:
            continue
        loc = circ.Location()
        circles.append((loc.X(), loc.Y(), loc.Z(), circ.Radius()))
    result = {}
    tools = []
    for key, row in ledger.items():
        if row["shape"] != "through":
            continue
        x, y = row["xy"]
        r = row["diameter"] / 2
        rings = [
            (z, radius)
            for cx, cy, z, radius in circles
            if abs(cx - x) < 1e-5 and abs(cy - y) < 1e-5
        ]
        zs = sorted({round(z, 6) for z, radius in rings if abs(radius - r) < 1e-5})
        require(len(zs) >= 2, f"{key} needs full circular rims")
        tool = Pos(x, y, bb.min.Z - 1) * Solid.make_cylinder(r - 1e-5, bb.size.Z + 2)
        tools.append((key, tool))
        widths = [
            radius - r for z, radius in rings if radius > r + 1e-5 and round(z, 6) in zs
        ]
        if widths:
            require(min(widths) + 1e-6 >= wall, f"{key} has a thin concentric wall")
        # The bounding rectangle only sets an upper bound on possible web
        # thickness. A pocket or notch can leave less material locally.
        edge = min(x - bb.min.X, bb.max.X - x, y - bb.min.Y, bb.max.Y - y) - r
        require(edge + 1e-6 >= wall, f"{key} too close to the part envelope")
        for other, prior in result.items():
            web = math.dist([x, y], prior["xy"]) - r - prior["diameter"] / 2
            require(web + 1e-6 >= wall, f"Thin web between {key} and {other}")
        result[key] = {
            "xy": [x, y],
            "diameter": 2 * r,
            "rims_z": zs,
            "concentric_wall_mm": round(min(widths), 6) if widths else None,
        }
    if len(tools) == 1:
        key, tool = tools[0]
        require(volume(body.intersect(tool)) < 1e-6, f"{key} through path blocked")
    elif len(tools) > 1:
        if volume(body.intersect(Compound(children=[t for _, t in tools]))) >= 1e-6:
            for key, tool in tools:
                require(
                    volume(body.intersect(tool)) < 1e-6,
                    f"{key} through path blocked",
                )
    return result
