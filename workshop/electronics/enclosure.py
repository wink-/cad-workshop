"""Generate validated CAD Workshop custom enclosure projects from parsed KiCad PCBs."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .. import core
from ..parts import catalog
from ..parts.catalog import number, require

_ID_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")


def _slug(text: str, fallback: str) -> str:
    cleaned = _ID_CLEAN_RE.sub("-", text.lower()).strip("-_")
    return cleaned[:24] or fallback


def _fmt_num(val: float) -> str:
    rounded = round(float(val), 6)
    if rounded == 0:
        return "0"
    if float(rounded).is_integer():
        return str(int(rounded))
    return f"{rounded:g}"


def plan_enclosure(
    parsed_pcb: dict,
    name: str,
    *,
    clearance_mm: float = 1.0,
    wall_mm: float = 2.4,
    floor_mm: float = 2.4,
    standoff_height_mm: float = 5.0,
    standoff_od_mm: float = 6.0,
    lid_clearance_mm: float = 3.0,
    profile: str = catalog.DEFAULT_PROFILE,
) -> dict:
    """Compute bounded enclosure parameters and ordered custom features for a KiCad PCB."""
    core.valid_name(name)
    require(isinstance(parsed_pcb, dict) and "board" in parsed_pcb, "Expected parsed PCB dict")
    board = parsed_pcb["board"]
    board_w = number(float(board["width_mm"]), "board.width_mm", 1.0, 2000.0)
    board_d = number(float(board["depth_mm"]), "board.depth_mm", 1.0, 2000.0)
    board_t = number(float(board["thickness_mm"]), "board.thickness_mm", 0.1, 20.0)
    comp_h = number(
        float(board.get("max_component_height_mm", 12.0)),
        "board.max_component_height_mm",
        0.5,
        500.0,
    )

    clearance = number(float(clearance_mm), "clearance_mm", 0.2, 50.0)
    wall = number(float(wall_mm), "wall_mm", 0.4, 50.0)
    floor = number(float(floor_mm), "floor_mm", 0.4, 50.0)
    standoff_h = number(float(standoff_height_mm), "standoff_height_mm", 1.0, 100.0)
    standoff_d = number(float(standoff_od_mm), "standoff_od_mm", 2.0, 50.0)
    lid_clearance = number(float(lid_clearance_mm), "lid_clearance_mm", 0.5, 200.0)

    printer = catalog.profile(profile)
    min_wall = printer.wall
    min_floor = round(printer.layer_mm * printer.min_layers, 6)
    adjustments: list[str] = []
    warnings: list[str] = []

    if wall < min_wall:
        adjustments.append(
            f"Raised wall from {wall:g} mm to profile minimum {min_wall:g} mm ({profile})."
        )
        wall = min_wall
    if floor < min_floor:
        adjustments.append(
            f"Raised floor from {floor:g} mm to profile minimum {min_floor:g} mm ({profile})."
        )
        floor = min_floor

    connectors = list(parsed_pcb.get("connectors", []))
    if connectors:
        max_conn_h = max(float(c["height_mm"]) for c in connectors)
        if comp_h < max_conn_h:
            comp_h = max_conn_h

    cavity_w = round(board_w + 2.0 * clearance, 6)
    cavity_d = round(board_d + 2.0 * clearance, 6)
    cavity_h = round(standoff_h + board_t + comp_h + lid_clearance, 6)
    shell_w = round(cavity_w + 2.0 * wall, 6)
    shell_d = round(cavity_d + 2.0 * wall, 6)
    shell_h = round(floor + cavity_h, 6)
    pcb_z = round(floor + standoff_h + board_t, 6)

    usable = [
        dim - (2.0 * printer.margin_mm if i < 2 else 0.0)
        for i, dim in enumerate(printer.build_mm)
    ]
    for axis, actual, limit in zip("XYZ", (shell_w, shell_d, shell_h), usable, strict=True):
        require(
            actual <= limit + 1e-5,
            f"Enclosure {axis} ({actual:g} mm) exceeds usable {profile} bed ({limit:g} mm)",
        )

    raw_holes = list(parsed_pcb.get("mounting_holes", []))
    accepted_holes: list[dict] = []
    for hole in raw_holes:
        hx = float(hole["x_rel_mm"])
        hy = float(hole["y_rel_mm"])
        hd = float(hole["drill_mm"])
        sx = wall + clearance + hx
        sy = wall + clearance + hy
        edge_margin = min(sx, shell_w - sx, sy, shell_d - sy) - hd / 2.0
        if edge_margin < min_wall + 0.05:
            warnings.append(
                f"Skipped mounting hole {hole.get('ref', '?')} near edge ({edge_margin:.2f} mm margin < {min_wall:g} mm)."
            )
            continue
        if any(
            math.hypot(sx - prev["shell_x"], sy - prev["shell_y"])
            - hd / 2.0
            - prev["drill_mm"] / 2.0
            < min_wall + 0.05
            for prev in accepted_holes
        ):
            warnings.append(
                f"Skipped overlapping mounting hole {hole.get('ref', '?')} (web < {min_wall:g} mm)."
            )
            continue
        accepted_holes.append(
            {
                "ref": hole.get("ref", f"H{len(accepted_holes) + 1}"),
                "x_rel_mm": hx,
                "y_rel_mm": hy,
                "drill_mm": hd,
                "shell_x": round(sx, 6),
                "shell_y": round(sy, 6),
            }
        )

    if accepted_holes:
        max_drill = max(h["drill_mm"] for h in accepted_holes)
        min_standoff = round(max_drill + 2.0 * min_wall + 0.1, 6)
        if standoff_d < min_standoff:
            adjustments.append(
                f"Raised standoff_d from {standoff_d:g} mm to {min_standoff:g} mm to keep >= {min_wall:g} mm concentric wall around {max_drill:g} mm bores."
            )
            standoff_d = min_standoff

    port_margin = 0.5
    port_margin_z = round(min(0.25, board_t * 0.25, lid_clearance * 0.4), 6)

    # Fit within custom/design.py limits (<= 64 parameters, <= 96 features).
    max_total_features = 1 + 2 * len(accepted_holes) + len(connectors)
    require(
        max_total_features <= 96,
        f"Enclosure needs {max_total_features} features (custom limit is 96)",
    )

    parameters: dict[str, float] = {
        "board_w": round(board_w, 6),
        "board_d": round(board_d, 6),
        "board_t": round(board_t, 6),
        "comp_h": round(comp_h, 6),
        "clearance": round(clearance, 6),
        "lid_clearance": round(lid_clearance, 6),
        "wall": round(wall, 6),
        "floor": round(floor, 6),
        "standoff_h": round(standoff_h, 6),
        "standoff_d": round(standoff_d, 6),
        "cavity_w": cavity_w,
        "cavity_d": cavity_d,
        "cavity_h": cavity_h,
        "shell_w": shell_w,
        "shell_d": shell_d,
        "shell_h": shell_h,
        "pcb_z": pcb_z,
        "port_margin": port_margin,
        "port_margin_z": port_margin_z,
    }
    inline_extra = len(parameters) + 3 * len(accepted_holes) + 3 * len(connectors) > 64

    features: list[dict] = [
        {
            "id": "shell",
            "shape": "tray",
            "op": "add",
            "at": [0, 0, 0],
            "size": ["shell_w", "shell_d", "shell_h"],
            "wall": "wall",
            "floor": "floor",
        }
    ]

    for idx, hole in enumerate(accepted_holes, 1):
        if not inline_extra:
            kx, ky, kd = f"mh_{idx}_x", f"mh_{idx}_y", f"mh_{idx}_d"
            parameters[kx] = round(hole["x_rel_mm"], 6)
            parameters[ky] = round(hole["y_rel_mm"], 6)
            parameters[kd] = round(hole["drill_mm"], 6)
            x_expr = f"wall+clearance+{kx}"
            y_expr = f"wall+clearance+{ky}"
            d_expr: str | float = kd
        else:
            x_expr = round(hole["shell_x"], 6)
            y_expr = round(hole["shell_y"], 6)
            d_expr = round(hole["drill_mm"], 6)

        features.append(
            {
                "id": f"standoff-{idx}",
                "shape": "cylinder",
                "op": "add",
                "at": [x_expr, y_expr, "floor"],
                "diameter": "standoff_d",
                "height": "standoff_h",
            }
        )

    for idx, hole in enumerate(accepted_holes, 1):
        if not inline_extra:
            kx, ky, kd = f"mh_{idx}_x", f"mh_{idx}_y", f"mh_{idx}_d"
            x_expr = f"wall+clearance+{kx}"
            y_expr = f"wall+clearance+{ky}"
            d_expr = kd
        else:
            x_expr = round(hole["shell_x"], 6)
            y_expr = round(hole["shell_y"], 6)
            d_expr = round(hole["drill_mm"], 6)

        features.append(
            {
                "id": f"hole-{idx}",
                "shape": "through",
                "op": "cut",
                "xy": [x_expr, y_expr],
                "diameter": d_expr,
            }
        )

    used_port_ids: set[str] = set()
    for idx, conn in enumerate(connectors, 1):
        edge = conn["edge"]
        require(edge in ("left", "right", "front", "back"), f"Unsupported edge {edge!r}")
        offset = float(conn["offset_mm"])
        cw = float(conn["width_mm"])
        ch = float(conn["height_mm"])
        base_id = f"port-{_slug(str(conn.get('ref', '')), str(idx))}"
        port_id = base_id if base_id not in used_port_ids else f"{base_id}-{idx}"
        used_port_ids.add(port_id)

        if not inline_extra:
            ko, kw, kh = f"conn_{idx}_offset", f"conn_{idx}_w", f"conn_{idx}_h"
            parameters[ko] = round(offset, 6)
            parameters[kw] = round(cw, 6)
            parameters[kh] = round(ch, 6)
            along_expr = f"wall+clearance+{ko}-{kw}/2-port_margin"
            span_expr: str | float = f"{kw}+2*port_margin"
            z_expr = "pcb_z-port_margin_z"
            h_expr: str | float = f"{kh}+2*port_margin_z"
        else:
            along_expr = round(wall + clearance + offset - cw / 2.0 - port_margin, 6)
            span_expr = round(cw + 2.0 * port_margin, 6)
            z_expr = round(pcb_z - port_margin_z, 6)
            h_expr = round(ch + 2.0 * port_margin_z, 6)

        # Keep corner posts intact if a connector sits extremely close to a corner.
        edge_span = shell_d if edge in ("left", "right") else shell_w
        nominal_start = wall + clearance + offset - cw / 2.0 - port_margin
        nominal_span = cw + 2.0 * port_margin
        if nominal_start < 0.5 or nominal_start + nominal_span > edge_span - 0.5:
            clamped_start = max(0.5, min(nominal_start, edge_span - 1.5))
            clamped_end = min(edge_span - 0.5, max(clamped_start + 1.0, nominal_start + nominal_span))
            along_expr = round(clamped_start, 6)
            span_expr = round(clamped_end - clamped_start, 6)
            warnings.append(
                f"Clamped corner cutout {port_id} along {edge} edge to preserve corner wall."
            )

        if edge == "left":
            at = [-1, along_expr, z_expr]
            size = ["wall+2", span_expr, h_expr]
        elif edge == "right":
            at = ["shell_w-wall-1", along_expr, z_expr]
            size = ["wall+2", span_expr, h_expr]
        elif edge == "front":
            at = [along_expr, -1, z_expr]
            size = [span_expr, "wall+2", h_expr]
        else:  # back
            at = [along_expr, "shell_d-wall-1", z_expr]
            size = [span_expr, "wall+2", h_expr]

        features.append(
            {
                "id": port_id,
                "shape": "box",
                "op": "cut",
                "at": at,
                "size": size,
            }
        )

    return {
        "name": name,
        "kind": "custom",
        "units": "mm",
        "profile": profile,
        "parameters": parameters,
        "estimate": {
            "density_g_cm3": 1.24,
            "deposited_fraction": 0.75,
            "extra_percent": 8,
            "price_per_kg": 22,
            "currency": "USD",
            "flow_mm3_s": 4.5,
            "setup_min": 7,
            "machine_per_hour": 0.30,
        },
        "features": features,
        "adjustments": adjustments,
        "warnings": warnings,
        "source_sha256": parsed_pcb.get("source_sha256"),
        "assumptions": list(parsed_pcb.get("assumptions", [])) + adjustments,
    }


def _toml_value(val) -> str:
    if isinstance(val, str):
        return json.dumps(val, ensure_ascii=False)
    if isinstance(val, list):
        return "[" + ", ".join(_toml_value(item) for item in val) + "]"
    return _fmt_num(float(val))


def render_toml(plan: dict) -> str:
    """Serialize an enclosure plan into idiomatic CAD Workshop custom TOML."""
    lines = [
        "# Generated from parsed KiCad PCB geometry. Coordinates are in mm.",
        "# Origin (0, 0, 0) is the outer bottom front-left corner (+X right, +Y back, +Z up).",
        f"name = {json.dumps(plan['name'])}",
        'kind = "custom"',
        'units = "mm"',
        f"profile = {json.dumps(plan['profile'])}",
        "",
        "[parameters]",
    ]
    for key, val in plan["parameters"].items():
        lines.append(f"{key} = {_fmt_num(val)}")

    lines.extend(
        [
            "",
            "# Illustrative shop estimate inputs; replace with actual printer and filament values.",
            "[estimate]",
        ]
    )
    for key, val in plan["estimate"].items():
        if isinstance(val, str):
            lines.append(f"{key} = {json.dumps(val)}")
        else:
            lines.append(f"{key} = {_fmt_num(val)}")

    for feat in plan["features"]:
        lines.append("")
        lines.append("[[features]]")
        for key, val in feat.items():
            lines.append(f"{key} = {_toml_value(val)}")

    return "\n".join(lines) + "\n"


def enclosure_toml(parsed_pcb: dict, name: str, **kwargs) -> str:
    """Build custom enclosure TOML string directly from a parsed PCB dictionary."""
    return render_toml(plan_enclosure(parsed_pcb, name, **kwargs))


def create_enclosure_project(
    pcb_path: Path | str,
    name: str,
    *,
    base: Path | None = None,
    clearance_mm: float = 1.0,
    wall_mm: float = 2.4,
    floor_mm: float = 2.4,
    standoff_height_mm: float = 5.0,
    standoff_od_mm: float = 6.0,
    lid_clearance_mm: float = 3.0,
    profile: str = catalog.DEFAULT_PROFILE,
) -> Path:
    """Parse a KiCad PCB and create an exclusive CAD Workshop custom enclosure project."""
    from .kicad import parse_pcb

    core.valid_name(name)
    parsed = parse_pcb(pcb_path)
    plan = plan_enclosure(
        parsed,
        name,
        clearance_mm=clearance_mm,
        wall_mm=wall_mm,
        floor_mm=floor_mm,
        standoff_height_mm=standoff_height_mm,
        standoff_od_mm=standoff_od_mm,
        lid_clearance_mm=lid_clearance_mm,
        profile=profile,
    )
    toml_text = render_toml(plan)

    target_base = base if base is not None else (core.data_root() / "projects")
    target_base.mkdir(exist_ok=True)
    folder = target_base / name
    folder.mkdir()  # Exclusive creation; raises FileExistsError if project already exists.
    (folder / "design.toml").write_text(toml_text, encoding="utf8")

    board = parsed["board"]
    brief_lines = [
        f"# Electronics enclosure brief: {name}",
        "",
        f"- Source PCB SHA-256: `{parsed['source_sha256']}`",
        f"- Board envelope: {board['width_mm']:g} x {board['depth_mm']:g} x {board['thickness_mm']:g} mm",
        f"- Mounting holes: {len(parsed['mounting_holes'])}, edge connectors: {len(parsed['connectors'])}",
        f"- Printer profile: `{profile}` (nominal geometry, no automatic bore correction)",
        "- Origin and build orientation: bottom front-left at (0, 0, 0) in mm (+X right, +Y rear, +Z up)",
        "",
        "## Assumptions and verification checklist",
    ]
    for item in plan["assumptions"]:
        brief_lines.append(f"- {item}")
    for warn in plan["warnings"]:
        brief_lines.append(f"- Warning: {warn}")
    brief_lines.append(
        "- Print a test shell and verify PCB drop-in clearance, standoff alignment, connector plug access, and thermal dissipation before final build."
    )
    (folder / "brief.md").write_text("\n".join(brief_lines) + "\n", encoding="utf8")
    for sub in ("src", "references"):
        (folder / sub).mkdir()
    return folder
