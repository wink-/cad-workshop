"""Fast geometry-only interactive previews with content-addressed sub-part caching."""

import time
import tomllib
from collections import Counter
from dataclasses import replace
from math import prod

from .. import intent
from ..parts.catalog import require
from ..review import assembly, model, records
from . import cache

SUPPORTED_KINDS = ("part", "cabinet", "wood", "custom", "building", "plan")


def _access_findings(access_info):
    warnings = []
    for label in access_info["unreachable"]:
        warnings.append(
            records.finding(
                "NO_DOOR_ROUTE",
                label,
                "No confirmed door path from outside",
                "Review the room and doors or document the intentional separation.",
            )
        )
    for door in access_info["unresolved_doors"]:
        warnings.append(
            records.finding(
                "UNKNOWN_DOOR_SIDES",
                door,
                "Could not identify both sides",
                "Check room boundaries and the host wall.",
            )
        )
    return warnings


def _plan_metrics(plan, access_info):
    x0, y0, x1, y1 = plan.bounds
    metrics = {
        "size_mm": [round(x1 - x0, 6), round(y1 - y0, 6)],
        "net_m2": round(plan.net / 1e6, 6),
        "footprint_m2": round(plan.envelope.area / 1e6, 6),
        "rooms": len(plan.rooms),
        "scale": plan.scale,
        "paper": plan.paper,
    }
    metrics.update(
        {
            "area_m2." + name: round(room.polygon.area / 1e6, 6)
            for name, room in zip(access_info["room_labels"], plan.rooms)
        }
    )
    return metrics


def _tessellate_cabinet_panel(local_panel, local_shape, role):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    built = model.mesh(assembly.Item(local_panel.id, local_shape, role))
    points = built["points"]
    edges = built["edges"]
    emap = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(local_shape.wrapped, TopAbs_EDGE, emap)
    for idx in range(1, emap.Extent() + 1):
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(emap.FindKey(idx)))
        kind = curve.GetType()
        u0 = curve.FirstParameter()
        u1 = curve.LastParameter()
        if kind == GeomAbs_Circle:
            n = 16
            start = len(points)
            step = (u1 - u0) / n
            for i in range(n + 1):
                pt = curve.Value(u0 + step * i)
                points.append([round(pt.X(), 6), round(pt.Y(), 6), round(pt.Z(), 6)])
            edges.extend([k, k + 1] for k in range(start, start + n))
        elif kind == GeomAbs_Line:
            p1 = curve.Value(u0)
            p2 = curve.Value(u1)
            if (
                0 < 0.5 * (p1.Y() + p2.Y()) < local_panel.size[1]
                and 0 < 0.5 * (p1.Z() + p2.Z()) < local_panel.size[2]
            ):
                continue
            start = len(points)
            points.append([round(p1.X(), 6), round(p1.Y(), 6), round(p1.Z(), 6)])
            points.append([round(p2.X(), 6), round(p2.Y(), 6), round(p2.Z(), 6)])
            edges.append([start, start + 1])
    return {"points": points, "faces": built["faces"], "edges": edges}


def _tessellate_wood_body(local_shape):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    from ..exchange import tessellate_shape

    pts, raw_faces = tessellate_shape(local_shape, 1.0, 0.8, relative=False)
    points = [[round(x, 6), round(y, 6), round(z, 6)] for x, y, z in pts]
    faces = [list(tri) for tri in raw_faces]
    edges = []
    emap = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(local_shape.wrapped, TopAbs_EDGE, emap)
    for idx in range(1, emap.Extent() + 1):
        edge = TopoDS.Edge_s(emap.FindKey(idx))
        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() == GeomAbs_Line:
            p1 = curve.Value(curve.FirstParameter())
            p2 = curve.Value(curve.LastParameter())
            k = len(points)
            points.append([round(p1.X(), 6), round(p1.Y(), 6), round(p1.Z(), 6)])
            points.append([round(p2.X(), 6), round(p2.Y(), 6), round(p2.Z(), 6)])
            edges.append([k, k + 1])
    return {"points": points, "faces": faces, "edges": edges}


def _preview_part(folder, config, before, data, cache_dir):
    from ..parts import catalog, design, geometry

    profile_name = before.report["profile"] if before else config["printer"]
    printer = catalog.profile(profile_name)
    nominal = design.layout(data, printer)
    printed = nominal.printable(printer)

    key = cache.part_key(
        "part",
        {
            "part": nominal.part,
            "width": round(float(nominal.width), 6),
            "depth": round(float(nominal.depth), 6),
            "height": round(float(nominal.height), 6),
            "dims": {
                k: (round(float(v), 6) if isinstance(v, float) else v)
                for k, v in nominal.dims.items()
            },
            "polygon": [
                [round(float(x), 6), round(float(y), 6)] for x, y in nominal.polygon
            ]
            if nominal.polygon
            else None,
            "holes": [
                [
                    round(float(h.x), 6),
                    round(float(h.y), 6),
                    round(float(h.diameter), 6),
                    h.role,
                ]
                for h in nominal.holes
            ],
        },
    )
    local_mesh = cache.get_part_mesh(key, cache_dir=cache_dir)
    if local_mesh is None:
        shape = geometry.solid(nominal)
        built = model.mesh(assembly.Item(folder.name, shape, "model"))
        local_mesh = {
            "points": built["points"],
            "faces": built["faces"],
            "edges": built["edges"],
        }
        cache.put_part_mesh(key, local_mesh, cache_dir=cache_dir)

    size_str = " × ".join(f"{s:.2f}" for s in nominal.size)
    meshes = [
        cache.translate_mesh(
            local_mesh,
            (0.0, 0.0, 0.0),
            id=folder.name,
            detail=f"{folder.name}  /  model  ·  {size_str} mm",
            role="model",
        )
    ]

    metrics = {
        "part": nominal.part,
        "fit": nominal.fit,
        "envelope_mm": list(nominal.size),
        "target_bores_mm": [h.diameter for h in nominal.holes],
        "mesh_bores_mm": [h.diameter for h in printed.holes],
        "min_wall_mm": round(min(nominal.min_web(upper=True), printed.min_web()), 6),
        "required_wall_mm": printer.wall,
        "bore_tolerance_mm": nominal.tolerance,
        "hardware": data["hardware"],
        "volume_mm3": round(nominal.volume, 6),
        **data["dimensions"],
    }
    clearances = [
        round(h.diameter - nominal.tolerance, 6) - nominal.hardware.shank_mm
        for h in nominal.holes
        if h.role == "fastener"
    ]
    if clearances:
        metrics["min_radial_clearance_mm"] = round(min(clearances) / 2, 6)

    return metrics, [], meshes, None


def _preview_cabinet(data, cache_dir):
    from ..cabinet import layout as cabinet_layout
    from ..cabinet import solids as cabinet_solids
    from ..cabinet.sheet import mm as cabinet_mm

    job = cabinet_layout.parse(data)
    width, depth, height = job.size
    spread = max(width, height, depth) * 0.14
    meshes = []
    for panel in job.panels:
        role = {"back": "model", "left": "joist", "right": "joist"}.get(
            panel.id, "gable"
        )
        detail = (
            f"{panel.id}  /  {panel.material}    •    "
            + " × ".join(cabinet_mm(n) for n in panel.stock)
            + " mm"
        )
        offset = {
            "left": [-spread, 0, 0],
            "right": [spread, 0, 0],
            "back": [0, spread, 0],
            "top": [0, 0, spread],
            "bottom": [0, 0, -spread],
        }.get(panel.id, [0, -spread, 0])
        if not panel.holes:
            meshes.append(
                cache.analytical_box_mesh(
                    panel.size,
                    panel.origin,
                    id=panel.id,
                    detail=detail,
                    role=role,
                    offset=offset,
                )
            )
            continue

        side = "x+" if panel.id == "left" else "x-"
        key = cache.part_key(
            "cabinet",
            {
                "size": [round(float(v), 6) for v in panel.size],
                "side": side,
                "holes": [
                    {
                        "y": round(float(h.y - panel.origin[1]), 6),
                        "z": round(float(h.z - panel.origin[2]), 6),
                        "diameter": round(float(h.diameter), 6),
                        "depth": round(float(h.depth), 6),
                        "through": bool(h.through),
                    }
                    for h in panel.holes
                ],
            },
        )
        local_mesh = cache.get_part_mesh(key, cache_dir=cache_dir)
        if local_mesh is None:
            local_holes = tuple(
                replace(h, y=h.y - panel.origin[1], z=h.z - panel.origin[2])
                for h in panel.holes
            )
            local_panel = replace(panel, origin=(0.0, 0.0, 0.0), holes=local_holes)
            local_shape = cabinet_solids.body(local_panel)
            local_mesh = _tessellate_cabinet_panel(local_panel, local_shape, role)
            cache.put_part_mesh(key, local_mesh, cache_dir=cache_dir)
        meshes.append(
            cache.translate_mesh(
                local_mesh,
                panel.origin,
                id=panel.id,
                detail=detail,
                role=role,
                offset=offset,
            )
        )

    metrics = {
        "size_mm": job.size,
        "panels": len(job.panels),
        "shelves": job.data["shelves"],
        "clear_width_mm": job.panels[2].size[0],
        "clear_heights_mm": list(job.openings),
        "estimated_mass_kg": round(job.mass, 3),
    }
    metrics.update(
        {
            k: v
            for k, v in data.items()
            if k.endswith("_mm") and isinstance(v, (int, float))
        }
    )
    return metrics, records.shop_findings("cabinet", data, records.CABINET_CONCEPT), meshes, None


def _preview_wood(data, cache_dir, *, include_cuts=False):
    from .. import wood
    from ..wood import instructions as wood_instructions
    from ..wood import params as wood_params
    from ..wood import solids as wood_solids
    from ..wood.appearance import resolve_piece_color
    from ..wood.hardware_meshes import (
        build_hardware_meshes,
        build_keepout_silhouette_meshes,
        is_tote_keepout,
    )

    d = wood_params.normalize(data)
    job = wood.parse(d)
    groups = wood_solids.features(job)
    bounds = [d[k + "_mm"] for k in ("width", "depth", "height")]
    if job.pieces:
        lo_all = [min(p.origin[k] for p in job.pieces) for k in range(3)]
        hi_all = [max(p.origin[k] + p.size[k] for p in job.pieces) for k in range(3)]
        center = [(lo_all[k] + hi_all[k]) / 2 for k in range(3)]
        span = [max(hi_all[k] - lo_all[k], bounds[k]) for k in range(3)]
    else:
        center = [bounds[k] / 2 for k in range(3)]
        span = list(bounds)

    meshes = []
    net_wood = 0.0
    for p in job.pieces:
        ops = groups[p.id]
        wood_solids.expected_bounds(p, ops)
        for op in ops:
            wood_solids.local(p, op)

        rect_ops = [op for op in ops if len(op.size) == 2]
        bore_ops = [op for op in ops if len(op.size) == 1]
        if rect_ops:
            piece_vol = sum(
                prod(hi[k] - lo[k] for k in range(3))
                for lo, hi in wood_instructions._blocks(p, rect_ops)
            )
        else:
            piece_vol = prod(p.size)
        for op in bore_ops:
            piece_vol -= wood_solids.bore_volume(op, bore_ops)
        net_wood += piece_vol

        size_label = " × ".join(f"{v:.2f}" for v in p.size)
        detail = (
            f"{p.id}  /  {p.role}  ·  {size_label} mm · {p.material} · {len(ops)} operations"
        )
        front = any(token in p.id for token in ("drawer", "door", "front"))
        role = (
            "joist"
            if p.stock == "board"
            else "model"
            if (front or p.role in ("wing", "wing-cleat"))
            else "bearing"
            if ("back" in p.id or p.role == "caster-block")
            else "gable"
        )
        delta = [(p.origin[k] + p.size[k] / 2 - center[k]) * 0.42 for k in range(3)]
        if front:
            delta[1] -= span[1] * 0.36
        if p.id.startswith("top"):
            delta[2] += span[2] * 0.28
        piece_color = resolve_piece_color(p, getattr(job, "appearance", None))
        color_meta = {"color": piece_color} if piece_color is not None else {}

        if not ops:
            meshes.append(
                cache.analytical_box_mesh(
                    p.size,
                    p.origin,
                    id=p.id,
                    detail=detail,
                    role=role,
                    offset=delta,
                    **color_meta,
                )
            )
            continue

        key = cache.part_key(
            "wood",
            {
                "size": [round(float(v), 6) for v in p.size],
                "ops": [
                    {
                        "face": op.face,
                        "kind": op.kind,
                        "uv": [round(float(v), 6) for v in op.uv],
                        "size": [round(float(v), 6) for v in op.size],
                        "depth": round(float(op.depth), 6),
                    }
                    for op in ops
                ],
            },
        )
        local_mesh = cache.get_part_mesh(key, cache_dir=cache_dir)
        if local_mesh is None:
            local_piece = replace(p, origin=(0.0, 0.0, 0.0))
            if not bore_ops:
                pts, faces, edges = wood_solids._rect_mesh(local_piece, ops)
                local_mesh = {"points": pts, "faces": faces, "edges": edges}
            else:
                local_shape = wood_solids.body(local_piece, ops)
                local_mesh = _tessellate_wood_body(local_shape)
            cache.put_part_mesh(key, local_mesh, cache_dir=cache_dir)
        meshes.append(
            cache.translate_mesh(
                local_mesh,
                p.origin,
                id=p.id,
                detail=detail,
                role=role,
                offset=delta,
                **color_meta,
            )
        )

    wood_solids.attach_cart_motion(job, meshes)
    for k in job.keepouts:
        if is_tote_keepout(k):
            continue
        k_size = " × ".join(f"{v:.2f}" for v in k.size)
        k_detail = f"{k.id}  /  keep-out ({k.label or k.id})  ·  {k_size} mm"
        if k.arsenal_ref:
            k_detail += f" · arsenal:{k.arsenal_ref}"
        meshes.append(
            cache.analytical_box_mesh(
                k.size,
                k.origin,
                id=k.id,
                detail=k_detail,
                role="keepout",
                color=[0.88, 0.34, 0.16],
                offset=[0.0, 0.0, 0.0],
            )
        )
    meshes.extend(build_hardware_meshes(job))
    meshes.extend(build_keepout_silhouette_meshes(job))

    net_wood_mm3 = round(net_wood, 3)
    metrics = {
        "size_mm": bounds,
        "family": d["family"],
        "panels": sum(p.stock == "sheet" for p in job.pieces),
        "boards": sum(p.stock == "board" for p in job.pieces),
        "pieces": len(job.pieces),
        "operations": len(job.operations),
        "hardware_count": len(job.hardware),
        "currency": d["currency"],
        "width_mm": d["width_mm"],
        "depth_mm": d["depth_mm"],
        "height_mm": d["height_mm"],
        "net_wood_mm3": net_wood_mm3,
    }
    if include_cuts:
        from ..wood.program import hardware_rows, stock_rows

        metrics["wood_cuts"] = {"rows": stock_rows(job.pieces), "hardware": hardware_rows(job.hardware)}
    findings = records.shop_findings(
        "wood",
        d,
        records.WOOD_CONCEPT,
        len(job.hardware),
        len(job.operations),
    )
    mobility = wood._mobility_report(job, d, net_wood_mm3)
    if isinstance(mobility, dict):
        tip = mobility.get("static_tipping_screening", {})
        metrics["finished_elevation_mm"] = mobility["finished_elevation_mm"]
        metrics["caster_count"] = mobility["caster_count"]
        metrics["caster_mounted_height_mm"] = mobility["mounted_height_mm"]
        metrics["rated_total_capacity_kg"] = mobility["rated_total_capacity_kg"]
        metrics["tipping_horizontal_force_kgf"] = tip["tipping_horizontal_force_kgf"]
        metrics["tipping_horizontal_force_n"] = tip["tipping_horizontal_force_n"]
        if "wing_edge_vertical_tip_load_kg" in tip:
            metrics["wing_edge_vertical_tip_load_kg"] = tip[
                "wing_edge_vertical_tip_load_kg"
            ]
        if (
            tip["effective_half_track_mm"] <= 0
            or tip["tipping_horizontal_force_kgf"] < 10
            or (
                "wing_edge_vertical_tip_load_kg" in tip
                and tip["wing_edge_vertical_tip_load_kg"] < 15
            )
        ):
            findings.append(
                records.finding(
                    "TIPPING_RISK",
                    "casters",
                    tip,
                    "Increase caster stance width, lower center of gravity, or shorten cantilevered wings.",
                )
            )
    return metrics, findings, meshes, None


def _preview_custom(folder, data, cache_dir):
    from ..custom import design as custom_design

    resolved = custom_design.resolve(data)
    info = resolved.info
    key = cache.part_key("custom", {"features": info["features"]})
    local_mesh = cache.get_part_mesh(key, cache_dir=cache_dir)
    if local_mesh is None:
        built = model.mesh(assembly.Item(folder.name, resolved.body, "model"))
        local_mesh = {
            "points": built["points"],
            "faces": built["faces"],
            "edges": built["edges"],
        }
        cache.put_part_mesh(key, local_mesh, cache_dir=cache_dir)

    size_str = " × ".join(f"{s:.2f}" for s in info["envelope_mm"])
    meshes = [
        cache.translate_mesh(
            local_mesh,
            (0.0, 0.0, 0.0),
            id=folder.name,
            detail=f"{folder.name}  /  model  ·  {size_str} mm",
            role="model",
        )
    ]

    metrics = {
        k: info[k]
        for k in ("envelope_mm", "volume_mm3", "profile", "required_wall_mm")
        if k in info
    }
    metrics.update(
        {
            "parameters." + k: v
            for k, v in data.get("parameters", {}).items()
            if type(v) in (int, float)
        }
    )
    metrics.update(
        {
            k: info["estimate"][k]
            for k in ("filament_g", "time_min", "total_cost", "currency")
        }
    )
    return metrics, [], meshes, None


def _preview_building(before, data):
    from ..buildings import sheets, viewer, views
    from ..buildings.model import parse_building
    from ..plans.annotations import annotations
    from ..plans.sheet import frame
    from ..review import access

    paper, scale = (
        before.report.get(k) if before and before.data.get(k) == data.get(k) else None
        for k in ("paper", "scale")
    )
    b = parse_building(data, paper, scale)
    notes = annotations(b.plan)
    frame(b.plan, notes)
    groups = list(views.groups(b))
    list(sheets.pagination(b.plan, groups))

    meshes = [{"id": p.id, **viewer.mesh(p, b.spec)} for p in b.shell]
    access_info = access.routes(b.plan)
    findings = _access_findings(access_info)
    findings.extend(records.shop_findings("building", data, records.BUILDING_CONCEPT))
    metrics = _plan_metrics(b.plan, access_info)
    metrics.update(
        roof_area_m2=round(b.roof_area / 1e6, 6),
        ridge_mm=round(b.peak, 5),
        pitch=b.spec.pitch,
        cuts=len(b.frame),
        waste_percent=b.spec.waste_percent,
    )
    metrics.update(
        {"count." + k: v for k, v in Counter(p.role for p in b.frame).items()}
    )
    return metrics, findings, meshes, None


def _preview_plan(before, data):
    from ..plans import sheet as plan_sheet
    from ..plans.annotations import annotations
    from ..plans.model import parse
    from ..review import access

    paper, scale = (
        before.report.get(k) if before and before.data.get(k) == data.get(k) else None
        for k in ("paper", "scale")
    )
    plan = parse(data, paper=paper, scale=scale)
    notes = annotations(plan)
    plot = plan_sheet.frame(plan, notes)
    w, h = plan_sheet.PAPERS[plan.paper]
    svg = plan_sheet.SvgPen(w, h)
    svg.rect(8, 8, w - 16, h - 16, plan_sheet.WHITE, plan_sheet.INK, 0.32)
    svg.line((8, 29), (w - 8, 29), plan_sheet.INK, 0.32)
    plan_sheet.plan_view(svg, plan, notes, plot)
    plan_sheet.schedule(svg, plan)
    plan_sheet.title_block(svg, plan, "A-101", "FLOOR PLAN")
    svg_str = svg.render()

    access_info = access.routes(plan)
    findings = _access_findings(access_info)
    metrics = _plan_metrics(plan, access_info)
    return metrics, findings, [], svg_str


def fast_preview(folder, request, config, before, raw, cache_dir=None):
    """Compute geometry-only preview without file exports when intent is unset."""
    t0 = time.perf_counter()
    if intent.current(folder) is not None or before.kind not in SUPPORTED_KINDS:
        return None
    data = tomllib.loads(raw.decode("utf-8-sig"))
    require(
        data.get("name") == folder.name,
        "design.toml name must match project directory",
    )
    require(
        data.get("kind") == before.kind,
        "Project kind cannot change during preview",
    )

    kind = before.kind
    if kind == "part":
        metrics, findings, meshes, drawing = _preview_part(
            folder, config, before, data, cache_dir
        )
    elif kind == "cabinet":
        metrics, findings, meshes, drawing = _preview_cabinet(data, cache_dir)
    elif kind == "wood":
        metrics, findings, meshes, drawing = _preview_wood(data, cache_dir)
    elif kind == "custom":
        metrics, findings, meshes, drawing = _preview_custom(folder, data, cache_dir)
    elif kind == "building":
        metrics, findings, meshes, drawing = _preview_building(before, data)
    else:
        metrics, findings, meshes, drawing = _preview_plan(before, data)

    return {
        "intent": None,
        "metrics": metrics,
        "findings": findings,
        "mesh": meshes,
        "drawing": drawing,
        "preview": records.sha(raw),
        "fast_preview": True,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
