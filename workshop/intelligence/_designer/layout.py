"""Wood layout solver, resolved dimensions, provenance formatting, and overrides."""

from __future__ import annotations

import copy
import math
from pathlib import Path

from ...parts.catalog import require
from .spec import (
    PROP_PRESETS,
    _BOTTOM_CLR_MM,
    _CASTER_HEIGHT_MM,
    _FRAMED_FAMILIES,
    _FRONT_CLR_MM,
    _MIN_CLR_MM,
    _REAR_CLR_MM,
    _SIDE_CLR_MM,
    _TOP_CLR_MM,
    normalize_spec,
    spec_domain,
)


def _compute_layout(spec: dict) -> dict:
    """Compute exact outer dimensions, bay/tier clearances, extra_panels, and keepouts."""
    spec = normalize_spec(spec)
    if "wood_program" in spec:
        from ...wood.program import DIMENSIONS, resolve

        layout = resolve(spec["wood_program"], spec["material"]).checked()
        return {
            **{k: spec[k] for k in DIMENSIONS},
            "pieces": layout.fixed, "drawer_stacks": layout.drawers, "pocket_holes": layout.pockets,
            "purchase": layout.purchase, "connections": layout.joints,
            "requirements": layout.requirements,
            "edge_profiles": layout.profiles,
            "framed": False, "keepouts": [], "bay_clear_w_mm": None, "tier_clear_h_mm": None,
            "side_clearance_mm": None, "top_clearance_mm": None, "rear_clearance_mm": None,
            "warnings": layout.warnings,
        }
    family = spec["family"]
    cols = spec["cols"]
    rows = spec["rows"]
    t = spec["thickness_mm"]
    back_mm = spec["back_mm"]
    prop = spec.get("prop")
    casters = spec["casters"]
    plinth = spec["plinth_mm"]
    warnings: list[str] = []

    if prop and prop in PROP_PRESETS:
        tote_w, tote_d, tote_h = [float(v) for v in PROP_PRESETS[prop]["size_mm"]]
        prop_label = PROP_PRESETS[prop]["label"]
    else:
        tote_w, tote_d, tote_h = (360.0, 260.0, 300.0)
        prop_label = ""

    if family in _FRAMED_FAMILIES:
        bays = spec.get("frame_bays") or ["shelves"] * cols
        open_frame = all(bay == "open" for bay in bays)
        narrow = 38.1
        wide = 88.9
        inset = 25.4
        z0 = 18.0 if casters else 0.0
        sill = max(70.0, z0)
        z_cab = sill + wide
        clr = 2.0
        min_cab_w = max(
            200.0, (tote_w + 2.0 * _MIN_CLR_MM + 2.0 * t) if prop else 200.0
        )
        min_span = 150.0 if open_frame else min_cab_w + 2.0 * clr
        auto_cab_w = max(
            200.0,
            (tote_w + 2.0 * _SIDE_CLR_MM + 2.0 * t) if prop else (360.0 + 2.0 * t),
        )
        auto_span = auto_cab_w + 2.0 * clr
        top_sections = 2 if cols % 2 == 0 else 1
        min_top_w = top_sections * (2.0 * (inset + wide) + 25.0)
        if cols == 1:
            auto_w = max(min_top_w, auto_span + 2.0 * (inset + wide))
            min_w = max(min_top_w, min_span + 2.0 * (inset + wide)) + 0.5
        else:
            auto_w = max(min_top_w, cols * (auto_span + inset + 1.5 * wide))
            min_w = max(min_top_w, cols * (min_span + inset + 1.5 * wide)) + 0.5

        if spec["width_mm"] is not None:
            if spec["width_mm"] < min_w - 1e-3:
                warnings.append(
                    f"Width expanded from {spec['width_mm']:.1f} mm to {min_w:.1f} mm to maintain >= 2 mm clearance around {cols} bays."
                )
                w = round(min_w, 3)
            else:
                w = round(float(spec["width_mm"]), 3)
        else:
            w = round(auto_w, 3)

        auto_d = (tote_d + _FRONT_CLR_MM + _REAR_CLR_MM + back_mm if prop else 500.0) + 2.0 * inset
        min_d = max(
            2.0 * (narrow + inset) + 120.0,
            (
                tote_d + 2.0 * _MIN_CLR_MM + back_mm
                if prop
                else max(200.0, 160.5 + back_mm)
            )
            + 2.0 * inset,
        )
        if spec["depth_mm"] is not None:
            if spec["depth_mm"] < min_d - 1e-3:
                warnings.append(
                    f"Depth expanded from {spec['depth_mm']:.1f} mm to {min_d:.1f} mm to fit totes cleanly."
                )
                d = round(min_d, 3)
            else:
                d = round(float(spec["depth_mm"]), 3)
        else:
            d = round(auto_d, 3)

        auto_tier_h = (tote_h + _BOTTOM_CLR_MM + _TOP_CLR_MM) if prop else 350.0
        min_tier_h = max(92.0, (tote_h + 2.0 * _MIN_CLR_MM) if prop else 150.0)
        auto_cab_h = (rows + 1) * t + rows * auto_tier_h
        min_cab_h = max(160.5, (rows + 1) * t + rows * min_tier_h)
        auto_h = z_cab + auto_cab_h + 2.0 * clr + wide + t
        min_h = z_cab + min_cab_h + 2.0 * clr + wide + t + 0.5
        if open_frame:
            min_h = z0 + 150.5 + wide + t
        if spec["height_mm"] is not None:
            if spec["height_mm"] < min_h - 1e-3:
                warnings.append(
                    f"Height expanded from {spec['height_mm']:.1f} mm to {min_h:.1f} mm to clear {rows} tiers."
                )
                h = round(min_h, 3)
            else:
                h = round(float(spec["height_mm"]), 3)
        else:
            h = round(auto_h, 3)

        rail_z = h - t - wide
        cab_h = rail_z - z_cab - 2.0 * clr
        tier_clear_h = rail_z - z0 if open_frame else (cab_h - (rows + 1) * t) / rows
        posts = [inset] + [w * i / cols - wide / 2 for i in range(1, cols)] + [w - inset - wide]
        clear_spans = [posts[i + 1] - posts[i] - wide for i in range(cols)]
        body_d = d - 2.0 * inset - back_mm

        keepouts = []
        side_clrs = []
        if prop and prop in PROP_PRESETS:
            tote_y0 = inset + max(_MIN_CLR_MM, min(_FRONT_CLR_MM, (body_d - tote_d) / 2.0))
            for r in range(rows):
                tier_floor_z = z_cab + t + r * (tier_clear_h + t)
                tote_z0 = tier_floor_z + min(_BOTTOM_CLR_MM, max(_MIN_CLR_MM, (tier_clear_h - tote_h) * 0.25))
                for c in range(cols):
                    cab_x0 = posts[c] + wide + clr + t
                    cab_inner_w = clear_spans[c] - 2.0 * clr - 2.0 * t
                    s_clr = (cab_inner_w - tote_w) / 2.0
                    side_clrs.append(s_clr)
                    tote_x0 = cab_x0 + s_clr
                    keepouts.append(
                        {
                            "id": f"tote-b{c + 1:02d}-r{r + 1:02d}",
                            "label": prop_label,
                            "origin_mm": [
                                round(tote_x0, 4),
                                round(tote_y0, 4),
                                round(tote_z0, 4),
                            ],
                            "size_mm": [tote_w, tote_d, tote_h],
                            "mode": "both",
                        }
                    )

        return {
            "framed": True,
            "width_mm": w,
            "depth_mm": d,
            "height_mm": h,
            "thickness_mm": t,
            "back_mm": back_mm,
            "case_z_mm": z_cab,
            "case_h_mm": cab_h,
            "case_shelves": rows - 1 if "shelves" in bays or "doors" in bays else 0,
            "bay_clear_w_mm": round(min(clear_spans) - (0 if open_frame else 2.0 * clr + 2.0 * t), 3),
            "tier_clear_h_mm": round(tier_clear_h, 3),
            "side_clearance_mm": round(min(side_clrs), 3) if side_clrs else 0.0,
            "top_clearance_mm": round(tier_clear_h - tote_h - _BOTTOM_CLR_MM, 3) if prop else 0.0,
            "rear_clearance_mm": round(body_d - tote_d - max(_MIN_CLR_MM, min(_FRONT_CLR_MM, (body_d - tote_d) / 2.0)), 3) if prop else 0.0,
            "extra_panels": [],
            "keepouts": keepouts,
            "frame": {
                "material": "spf",
                "thickness_mm": narrow,
                "width_mm": wide,
                "inset_mm": inset,
                "bays": bays,
                "top_sections": 2 if cols % 2 == 0 else 1,
                "lower_rail_z_mm": sill,
            },
            "warnings": warnings,
        }

    # Unframed carcase layout (shelves, garage, workshop, kitchen)
    min_bay_w = (tote_w + 2.0 * _MIN_CLR_MM) if prop else 160.0
    auto_bay_w = (tote_w + 2.0 * _SIDE_CLR_MM) if prop else 380.0
    auto_w = (cols + 1) * t + cols * auto_bay_w
    min_w = max(200.5, (cols + 1) * t + cols * min_bay_w)

    if spec["width_mm"] is not None:
        if spec["width_mm"] < min_w - 1e-3:
            warnings.append(
                f"Width expanded from {spec['width_mm']:.1f} mm to {min_w:.1f} mm to maintain >= 2 mm side clearance for {cols} bay(s)."
            )
            w = round(min_w, 3)
        else:
            w = round(float(spec["width_mm"]), 3)
    else:
        w = round(auto_w, 3)

    bay_clear_w = (w - (cols + 1) * t) / cols

    auto_d = (tote_d + _FRONT_CLR_MM + _REAR_CLR_MM + back_mm) if prop else 360.0
    min_d = max(
        160.5 + back_mm,
        (tote_d + 2.0 * _MIN_CLR_MM + back_mm) if prop else 200.0,
    )
    if spec["depth_mm"] is not None:
        if spec["depth_mm"] < min_d - 1e-3:
            warnings.append(
                f"Depth expanded from {spec['depth_mm']:.1f} mm to {min_d:.1f} mm to maintain >= 2 mm front/back clearance."
            )
            d = round(min_d, 3)
        else:
            d = round(float(spec["depth_mm"]), 3)
    else:
        d = round(auto_d, 3)

    body = d - back_mm
    z0 = 18.0 if casters else 0.0
    case_z = z0 + plinth

    auto_tier_h = (tote_h + _BOTTOM_CLR_MM + _TOP_CLR_MM) if prop else 340.0
    min_tier_h = max(92.0 if cols == 1 else 60.0, (tote_h + 2.0 * _MIN_CLR_MM) if prop else 150.0)
    auto_case_h = (rows + 1) * t + rows * auto_tier_h
    min_case_h = max(160.5, (rows + 1) * t + rows * min_tier_h)

    if spec["height_mm"] is not None:
        if spec["height_mm"] < case_z + min_case_h - 1e-3:
            min_total_h = case_z + min_case_h
            warnings.append(
                f"Height expanded from {spec['height_mm']:.1f} mm to {min_total_h:.1f} mm to fit {rows} tier(s)."
            )
            h = round(min_total_h, 3)
        else:
            h = round(float(spec["height_mm"]), 3)
    else:
        h = round(case_z + auto_case_h, 3)

    case_h = h - case_z
    tier_clear_h = (case_h - (rows + 1) * t) / rows

    extra_panels: list[dict] = []
    if cols == 1:
        case_shelves = rows - 1
    else:
        # Keep shared contact faces coincident through compilation. Rounding each
        # part to 0.0001 mm here changes stock such as 23/32 in (18.25625 mm).
        case_shelves = 0
        for c in range(1, cols):
            div_x = t + c * bay_clear_w + (c - 1) * t
            extra_panels.append(
                {
                    "id": f"divider-{c:02d}",
                    "material": spec["material"],
                    "role": "divider",
                    "grain": "height",
                    "axes": [1, 2, 0],
                    "origin_mm": [div_x, 0.0, case_z + t],
                    "size_mm": [t, body, case_h - 2.0 * t],
                }
            )
        for c in range(cols):
            bay_x0 = t + c * (bay_clear_w + t)
            for r in range(1, rows):
                shelf_z = case_z + r * (tier_clear_h + t)
                extra_panels.append(
                    {
                        "id": f"shelf-b{c + 1:02d}-r{r:02d}",
                        "material": spec["material"],
                        "role": "shelf",
                        "grain": "width",
                        "axes": [0, 1, 2],
                        "origin_mm": [bay_x0, 0.0, shelf_z],
                        "size_mm": [bay_clear_w, body, t],
                    }
                )

    keepouts: list[dict] = []
    tote_y0 = max(_MIN_CLR_MM, min(_FRONT_CLR_MM, (body - tote_d) / 2.0)) if prop else 0.0
    bottom_clr = min(_BOTTOM_CLR_MM, max(_MIN_CLR_MM, (tier_clear_h - tote_h) * 0.25)) if prop else 0.0
    if prop and prop in PROP_PRESETS:
        for r in range(rows):
            tier_floor_z = case_z + t + r * (tier_clear_h + t)
            tote_z0 = tier_floor_z + bottom_clr
            for c in range(cols):
                bay_x0 = t + c * (bay_clear_w + t)
                tote_x0 = bay_x0 + (bay_clear_w - tote_w) / 2.0
                keepouts.append(
                    {
                        "id": f"tote-b{c + 1:02d}-r{r + 1:02d}",
                        "label": prop_label,
                        "origin_mm": [
                            round(tote_x0, 4),
                            round(tote_y0, 4),
                            round(tote_z0, 4),
                        ],
                        "size_mm": [tote_w, tote_d, tote_h],
                        "mode": "both",
                    }
                )

    return {
        "framed": False,
        "width_mm": w,
        "depth_mm": d,
        "height_mm": h,
        "thickness_mm": t,
        "back_mm": back_mm,
        "case_z_mm": round(case_z, 4),
        "case_h_mm": round(case_h, 4),
        "case_shelves": case_shelves,
        "bay_clear_w_mm": round(bay_clear_w, 3),
        "tier_clear_h_mm": round(tier_clear_h, 3),
        "side_clearance_mm": round((bay_clear_w - tote_w) / 2.0, 3) if prop else 0.0,
        "top_clearance_mm": round(tier_clear_h - tote_h - bottom_clr, 3) if prop else 0.0,
        "rear_clearance_mm": round(body - (tote_y0 + tote_d), 3) if prop else 0.0,
        "extra_panels": extra_panels,
        "keepouts": keepouts,
        "warnings": warnings,
    }


def resolved_dimensions(spec: dict) -> dict:
    """Return resolved outer dimensions and clearances for any domain spec."""
    spec = normalize_spec(spec)
    domain = spec_domain(spec)
    if domain == "part":
        dims = spec["dimensions"]
        part = spec["part"]
        if part == "plate":
            w, d, h = dims["width_mm"], dims["depth_mm"], dims["height_mm"]
        elif part == "flange":
            w = d = dims["outside_mm"]
            h = dims["height_mm"]
        elif part == "spacer":
            w = d = dims["outside_mm"]
            h = dims["height_mm"]
        elif part == "standoff":
            d = dims["across_flats_mm"]
            w = round(d * 2.0 / math.sqrt(3.0), 3)
            h = dims["height_mm"]
        else:
            w = round(5.0 * dims["pitch_mm"], 3)
            d = round(1.5 * dims["pitch_mm"], 3)
            h = dims["height_mm"]
        return {"width_mm": float(w), "depth_mm": float(d), "height_mm": float(h), "warnings": []}
    if domain == "profile":
        return {
            "width_mm": float(spec["width_mm"]),
            "depth_mm": float(spec["depth_mm"]),
            "height_mm": float(spec["thickness_mm"]),
            "warnings": [],
        }
    if domain == "custom":
        w = spec["diameter_mm"] if spec["shape_kind"] == "cylinder" else spec["width_mm"]
        d = spec["diameter_mm"] if spec["shape_kind"] == "cylinder" else spec["depth_mm"]
        return {
            "width_mm": float(w),
            "depth_mm": float(d),
            "height_mm": float(spec["height_mm"]),
            "warnings": [],
        }
    if domain == "plan":
        return {
            "width_mm": float(spec["width_mm"]),
            "depth_mm": float(spec["depth_mm"]),
            "height_mm": 2438.4,
            "warnings": [],
        }

    if "wood_packet" in spec:
        return {k: spec[k] for k in ("width_mm", "depth_mm", "height_mm")}
    layout = _compute_layout(spec)
    return {
        "width_mm": layout["width_mm"],
        "depth_mm": layout["depth_mm"],
        "height_mm": layout["height_mm"],
        "bay_clear_w_mm": layout["bay_clear_w_mm"],
        "tier_clear_h_mm": layout["tier_clear_h_mm"],
        "side_clearance_mm": layout["side_clearance_mm"],
        "top_clearance_mm": layout["top_clearance_mm"],
        "rear_clearance_mm": layout["rear_clearance_mm"],
        "tote_count": len(layout["keepouts"]),
        "warnings": layout["warnings"],
    }


def format_dim_display(value_mm: float, units: str = "mm") -> str:
    """Format a millimeter value cleanly in the requested display units."""
    val = float(value_mm)
    if units == "in":
        return f'{val / 25.4:.2f}" ({val:.1f} mm)'
    return f"{val:.1f} mm"


def _dim_entry(
    key: str,
    label: str,
    value_mm: float,
    units: str,
    prov_map: dict,
    *,
    default_prov: str = "estimated",
    default_evidence: str = "Inferred from standard design proportions",
) -> dict:
    meta = prov_map.get(key) if isinstance(prov_map, dict) else None
    prov = (
        meta["provenance"]
        if isinstance(meta, dict) and meta.get("provenance") in ("measured", "estimated", "revised")
        else default_prov
    )
    ev = meta["evidence"] if isinstance(meta, dict) and meta.get("evidence") else default_evidence
    return {
        "key": key,
        "label": label,
        "value_mm": round(float(value_mm), 3),
        "display": format_dim_display(value_mm, units),
        "provenance": prov,
        "evidence": ev,
    }


def spec_dimensions(spec: dict, *, for_prompt: bool = False) -> list[dict]:
    """Return structured dimension items with provenance for any domain spec."""
    spec = normalize_spec(spec)
    domain = spec_domain(spec)
    units = spec.get("units", "mm")
    prov_map = spec.get("dimension_provenance") or {}
    items: list[dict] = []

    if domain == "wood":
        res = resolved_dimensions(spec)
        for key, label in (
            ("width_mm", "Overall width"),
            ("depth_mm", "Overall depth"),
            ("height_mm", "Wood height" if for_prompt and spec["casters"] else "Overall height"),
            ("thickness_mm", "Sheet thickness"),
            ("back_mm", "Back panel thickness"),
            ("drawer_mm", "Drawer stock thickness"),
            ("plinth_mm", "Plinth height"),
        ):
            if "wood_packet" in spec and key not in res:
                continue
            if "wood_program" in spec and key not in ("width_mm", "depth_mm", "height_mm"):
                continue
            if key == "drawer_mm" and not (for_prompt and spec.get("case_drawers")):
                continue
            if key == "plinth_mm" and not (for_prompt and spec.get("plinth_mm")):
                continue
            val = res.get(key) if key in res else spec.get(key)
            if val is not None:
                items.append(_dim_entry(key, label, float(val), units, prov_map))
        if for_prompt and spec["casters"]:
            items.append(_dim_entry("caster_height_mm", "Mounted caster height", _CASTER_HEIGHT_MM, units, prov_map))
            items.append(_dim_entry("finished_height_mm", "Height with casters",
                                    res["height_mm"] + _CASTER_HEIGHT_MM, units, prov_map))
    elif domain == "part":
        labels_map = {
            "width_mm": "Width",
            "depth_mm": "Depth",
            "height_mm": "Thickness / height",
            "pitch_x_mm": "Hole pitch X",
            "pitch_y_mm": "Hole pitch Y",
            "corner_mm": "Corner radius",
            "outside_mm": "Outer diameter",
            "center_bore_mm": "Center bore diameter",
            "bolt_circle_mm": "Bolt circle diameter",
            "across_flats_mm": "Across flats",
            "pitch_mm": "Hole pitch",
            "step_mm": "Step increment",
        }
        for key, val in spec["dimensions"].items():
            if key == "bolt_count":
                continue
            items.append(_dim_entry(key, labels_map.get(key, key), float(val), units, prov_map))
    elif domain == "profile":
        for key, label in (
            ("width_mm", "Outline width"),
            ("depth_mm", "Outline depth"),
            ("thickness_mm", "Extrusion thickness"),
        ):
            items.append(_dim_entry(key, label, float(spec[key]), units, prov_map))
    elif domain == "custom":
        if spec["shape_kind"] == "cylinder":
            fields = [("diameter_mm", "Outer diameter"), ("height_mm", "Height")]
        elif spec["shape_kind"] == "tray":
            fields = [
                ("width_mm", "Width"),
                ("depth_mm", "Depth"),
                ("height_mm", "Height"),
                ("wall_mm", "Wall thickness"),
                ("floor_mm", "Floor thickness"),
            ]
        else:
            fields = [("width_mm", "Width"), ("depth_mm", "Depth"), ("height_mm", "Height")]
        for key, label in fields:
            items.append(_dim_entry(key, label, float(spec[key]), units, prov_map))
    elif domain == "plan":
        for key, label in (
            ("width_mm", "Plan width"),
            ("depth_mm", "Plan depth"),
            ("wall_thickness_mm", "Wall thickness"),
        ):
            items.append(_dim_entry(key, label, float(spec[key]), units, prov_map))
        if for_prompt:
            for feature in ("door", "window"):
                widths = {item["width_mm"] for item in spec[feature + "s"]}
                if len(widths) == 1:
                    items.append(_dim_entry(f"_{feature}_width_mm", feature.title() + " width", widths.pop(), units, prov_map))
    return items


def set_program_size(candidate, key, value):
    """Change a driving overall parameter. Revalidation checks every affected cut."""
    from ...wood.program import DIMENSIONS

    require(key in DIMENSIONS, "Confirm overall width, depth or height for a wood assembly.")
    require(type(value) in (int, float) and 25 <= value <= 10000, "Give an overall size from 25 to 10000 mm.")
    if abs(value - candidate[key]) <= 0.001:
        return
    program = candidate["wood_program"]
    param = key.removesuffix("_mm")
    scale = 25.4 if program["units"] == "in" else 1.0
    old = program.get("params", {}).get(param)
    require(type(old) in (float, int) and abs(old * scale - candidate[key]) <= 0.001,
            f"Change the piece layout to revise the {param}. Stock sizes are fixed.")
    program["params"][param] = value / scale
    candidate[key] = value


def apply_dimension_overrides(
    spec: dict,
    overrides: dict,
    *,
    units: str | None = None,
    cache_dir: Path | None = None,
) -> dict:
    """Update a multi-domain spec with user-confirmed dimensions and rebuild its preview."""
    from .compile import preview_spec

    require(isinstance(spec, dict), "Designer spec must be an object.")
    require(isinstance(overrides, dict), "overrides must be an object.")
    cand = copy.deepcopy(normalize_spec(spec))
    require("wood_packet" not in cand,
            "Edit the individual stock positions in the saved explicit design.")
    domain = spec_domain(cand)
    if units is not None:
        require(units in ("in", "mm"), "Units must be 'in' or 'mm'.")
        cand["units"] = units

    prov = dict(cand.get("dimension_provenance") or {})
    warnings: list[str] = []

    for raw_key, raw_val in overrides.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            continue
        key = raw_key.strip()
        if raw_val is None or raw_val == "":
            continue
        require(
            isinstance(raw_val, (int, float))
            and type(raw_val) is not bool
            and math.isfinite(float(raw_val)),
            f"Dimension {key} must be a finite number.",
        )
        val = float(raw_val)
        require(
            val > 0 or (domain == "wood" and key == "plinth_mm" and val >= 0),
            f"Dimension {key} must be positive.",
        )

        if domain == "wood" and "wood_program" in cand:
            set_program_size(cand, key, val)
            prov[key] = {"provenance": "measured", "evidence": "Confirmed by user"}
        elif domain == "wood":
            if key in ("cols", "rows"):
                cand[key] = max(1, min(8 if key == "cols" else 6, int(round(val))))
            elif key in ("width_mm", "depth_mm", "height_mm", "thickness_mm", "back_mm", "plinth_mm"):
                cand[key] = val
                prov[key] = {"provenance": "measured", "evidence": "Confirmed by user"}
            else:
                warnings.append(f"Ignored unsupported dimension key {key!r} for wood domain.")
        elif domain == "part":
            if key in cand["dimensions"]:
                if key == "bolt_count":
                    cand["dimensions"][key] = max(2, min(48, int(round(val))))
                else:
                    cand["dimensions"][key] = val
                    prov[key] = {"provenance": "measured", "evidence": "Confirmed by user"}
            elif key == "bore_tolerance_mm":
                cand["bore_tolerance_mm"] = val
            else:
                warnings.append(f"Ignored unsupported dimension key {key!r} for part {cand['part']}.")
        elif domain == "profile":
            if key in ("width_mm", "depth_mm", "thickness_mm", "scale"):
                cand[key] = val
                prov[key] = {"provenance": "measured", "evidence": "Confirmed by user"}
            elif key.startswith("hole_") and key.endswith("_diameter_mm"):
                try:
                    idx = int(key.split("_")[1]) - 1
                    if 0 <= idx < len(cand["holes_mm"]):
                        cand["holes_mm"][idx][2] = val
                        prov[key] = {"provenance": "measured", "evidence": "Confirmed by user"}
                except (ValueError, IndexError):
                    warnings.append(f"Ignored unknown hole override {key!r}.")
            else:
                warnings.append(f"Ignored unsupported dimension key {key!r} for profile domain.")
        elif domain == "custom":
            if key in ("width_mm", "depth_mm", "height_mm", "wall_mm", "floor_mm", "diameter_mm"):
                cand[key] = val
                prov[key] = {"provenance": "measured", "evidence": "Confirmed by user"}
            else:
                warnings.append(f"Ignored unsupported dimension key {key!r} for custom domain.")
        elif domain == "plan":
            if key in ("width_mm", "depth_mm", "wall_thickness_mm"):
                cand[key] = val
                cand["_rebuild_rect_walls"] = True
                prov[key] = {"provenance": "measured", "evidence": "Confirmed by user"}
            else:
                warnings.append(f"Ignored unsupported dimension key {key!r} for plan domain.")

    if prov:
        cand["dimension_provenance"] = prov

    updated = normalize_spec(cand)
    preview = preview_spec(updated, cache_dir=cache_dir)
    dims_list = spec_dimensions(updated)
    res = resolved_dimensions(updated)
    disp_units = updated.get("units", "mm")
    summary = (
        f"Updated {updated['title']}: "
        f"{format_dim_display(res['width_mm'], disp_units)} × "
        f"{format_dim_display(res['depth_mm'], disp_units)} × "
        f"{format_dim_display(res['height_mm'], disp_units)}."
    )
    all_warnings = list(dict.fromkeys([*warnings, *(preview.get("warnings") or [])]))
    return {
        "ok": True,
        "spec": updated,
        "dimensions": dims_list,
        "preview_meshes": preview["meshes"],
        "preview_metrics": preview["metrics"],
        "summary": summary,
        "warnings": all_warnings,
    }
