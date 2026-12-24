"""Domain specs, validation, normalization, bounds, and color intent helpers."""

from __future__ import annotations

import copy
import math
import re
import tomllib

from ... import core
from ...parts.catalog import require
from .wood_evidence import color_request
from ...wood.appearance import (
    FINISH_PRESETS,
    PROP_PRESETS,
    _WOOD_TONE_PRESETS,
    normalize_appearance,
    parse_color_phrase,
    material_tone,
)

SUPPORTED_DOMAINS = ("wood", "part", "custom", "profile", "plan")
_WOOD_FAMILIES = (
    "shelves",
    "garage",
    "workshop",
    "kitchen",
    "workbench",
    "bench",
    "desk",
    "table",
)
_FRAMED_FAMILIES = ("workbench", "bench", "desk", "table")
_PART_TYPES = ("plate", "flange", "spacer", "standoff", "coupon")
_CUSTOM_SHAPES = ("tray", "box", "cylinder")
_PLAN_PAPERS = ("letter", "tabloid", "a4", "a3", "a2", "arch-d")
_SAFE_INTAKE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")

_WOOD_BOUNDS: dict[str, tuple[float, float]] = {
    "thickness_mm": (15.0, 30.0),
    "back_mm": (3.0, 20.0),
    "plinth_mm": (0.0, 300.0),
    "width_mm": (200.0, 10000.0),
    "depth_mm": (200.0, 10000.0),
    "height_mm": (200.0, 10000.0),
    "cols": (1, 8),
    "rows": (1, 6),
}

_SIDE_CLR_MM = 32.0
_FRONT_CLR_MM = 10.0
_REAR_CLR_MM = 14.0
_BOTTOM_CLR_MM = 2.0
_TOP_CLR_MM = 50.0
_MIN_CLR_MM = 2.0
_CASTER_HEIGHT_MM = 100.0


def _fmt_num(val: float) -> str:
    if float(val).is_integer():
        return str(int(val))
    return f"{float(val):.4f}".rstrip("0").rstrip(".")


def _fmt_vec(vals: list[float] | tuple[float, ...]) -> str:
    return "[" + ", ".join(_fmt_num(v) for v in vals) + "]"


def _fmt_dim(mm: float) -> str:
    return f'{mm / 25.4:.1f}" ({mm:.0f} mm)'


def w_in_str(mm: float) -> str:
    return f'{mm / 25.4:.1f}"'


def _default_caster_count(spec: dict, width_mm: float) -> int:
    if spec.get("caster_count") in (4, 6, 8):
        return int(spec["caster_count"])
    if spec["family"] == "workbench" and spec["cols"] >= 2:
        return min(8, max(6, 2 * (spec["cols"] + 1)))
    if spec["cols"] >= 4 and width_mm >= 1800.0:
        return 6
    return 4


def spec_domain(spec: dict | None) -> str:
    """Return the normalized domain name for a Designer spec."""
    if not isinstance(spec, dict):
        return "wood"
    dom = spec.get("domain") or spec.get("kind") or "wood"
    require(
        isinstance(dom, str) and dom in SUPPORTED_DOMAINS,
        f"Domain must be one of {', '.join(SUPPORTED_DOMAINS)}.",
    )
    return dom


def _finite_num(val: object, label: str, lo: float, hi: float) -> float:
    require(
        isinstance(val, (int, float))
        and type(val) is not bool
        and math.isfinite(float(val))
        and lo <= float(val) <= hi,
        f"{label} must be between {lo:g} and {hi:g}.",
    )
    return float(val)


def _normalize_provenance_map(raw: object) -> dict | None:
    if not isinstance(raw, dict) or not raw:
        return None
    out: dict[str, dict] = {}
    for k, v in list(raw.items())[:48]:
        if not isinstance(k, str) or not k.strip() or not isinstance(v, dict):
            continue
        prov = v.get("provenance")
        if prov not in ("measured", "estimated", "revised"):
            continue
        ev = str(v.get("evidence") or "")[:240]
        out[k.strip()[:64]] = {"provenance": prov, "evidence": ev}
    return out or None


def _attach_common_meta(spec: dict, raw: dict) -> dict:
    intake_id = raw.get("intake_id")
    if isinstance(intake_id, str) and intake_id.strip():
        clean_id = intake_id.strip()
        require(_SAFE_INTAKE_ID_RE.fullmatch(clean_id) is not None, "Invalid intake_id.")
        spec["intake_id"] = clean_id
    prov = _normalize_provenance_map(raw.get("dimension_provenance"))
    if prov:
        spec["dimension_provenance"] = prov
    return spec


def _ascii_label(text: str, limit: int, fallback: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9 _.-]+", " ", str(text or "")).strip()
    clean = " ".join(clean.split())[:limit].strip()
    return clean or fallback


def default_spec(domain: str = "wood") -> dict:
    """Return the default Zen Visual Designer specification for the requested domain."""
    require(domain in SUPPORTED_DOMAINS, f"Domain must be one of {', '.join(SUPPORTED_DOMAINS)}.")
    if domain == "part":
        return {
            "domain": "part",
            "kind": "part",
            "part": "plate",
            "hardware": "M4",
            "fit": "normal",
            "bore_tolerance_mm": 0.1,
            "units": "mm",
            "profile": "generic-pla",
            "dimensions": {
                "width_mm": 80.0,
                "depth_mm": 50.0,
                "height_mm": 5.0,
                "pitch_x_mm": 60.0,
                "pitch_y_mm": 30.0,
                "corner_mm": 5.0,
            },
            "title": "Mounting Plate (M4)",
        }
    if domain == "profile":
        return {
            "domain": "profile",
            "kind": "profile",
            "units": "mm",
            "profile": "generic-pla",
            "scale": 1.0,
            "thickness_mm": 4.0,
            "width_mm": 80.0,
            "depth_mm": 40.0,
            "outline_mm": [
                [0.0, 0.0],
                [80.0, 0.0],
                [80.0, 28.0],
                [68.0, 40.0],
                [12.0, 40.0],
                [0.0, 28.0],
            ],
            "holes_mm": [[12.0, 15.0, 5.0], [68.0, 15.0, 5.0], [40.0, 22.0, 12.0]],
            "title": "Extruded Profile",
        }
    if domain == "custom":
        return {
            "domain": "custom",
            "kind": "custom",
            "units": "mm",
            "profile": "generic-pla",
            "shape_kind": "tray",
            "width_mm": 92.0,
            "depth_mm": 62.0,
            "height_mm": 27.0,
            "wall_mm": 2.4,
            "floor_mm": 3.0,
            "diameter_mm": 60.0,
            "holes_mm": [],
            "cutouts": [],
            "title": "Custom Enclosure",
        }
    if domain == "plan":
        w, d, t = 7315.2, 5486.4, 152.4
        h = t / 2.0
        return {
            "domain": "plan",
            "kind": "plan",
            "units": "in",
            "paper": "letter",
            "scale": 48,
            "width_mm": w,
            "depth_mm": d,
            "wall_thickness_mm": t,
            "walls": [
                {"id": "south", "start": [h, h], "end": [w - h, h], "thickness_mm": t},
                {"id": "north", "start": [h, d - h], "end": [w - h, d - h], "thickness_mm": t},
                {"id": "west", "start": [h, h], "end": [h, d - h], "thickness_mm": t},
                {"id": "east", "start": [w - h, h], "end": [w - h, d - h], "thickness_mm": t},
            ],
            "doors": [
                {
                    "id": "D1",
                    "wall": "south",
                    "offset_mm": 914.4,
                    "width_mm": 914.4,
                    "height_mm": 2032.0,
                    "hinge": "start",
                    "swing": "left",
                }
            ],
            "windows": [
                {
                    "id": "W1",
                    "wall": "north",
                    "offset_mm": 1828.8,
                    "width_mm": 1219.2,
                    "height_mm": 1219.2,
                    "sill_mm": 914.4,
                }
            ],
            "rooms": [{"name": "Main Space", "at": [w / 2.0, d / 2.0]}],
            "title": "Floor Plan",
        }
    return {
        "kind": "wood",
        "family": "shelves",
        "units": "in",
        "currency": "USD",
        "material": "birch-ply",
        "thickness_mm": 18.0,
        "back_mm": 6.0,
        "cols": 3,
        "rows": 3,
        "prop": "tote-27gal",
        "casters": False,
        "plinth_mm": 0.0,
        "width_mm": None,
        "depth_mm": None,
        "height_mm": None,
        "appearance": {
            "frame_color": "natural-birch",
            "panel_color": "natural-birch",
            "accent_color": "natural-birch",
            "finish": "clear-coat",
            "sheen": "satin",
        },
        "title": "3x3 27-gal Tote Shelf",
    }


def _normalize_part_spec(raw: dict) -> dict:
    from ...parts import catalog as parts_catalog, design as parts_design

    base = default_spec("part")
    part = str(raw.get("part") or base["part"]).strip().lower()
    require(part in _PART_TYPES, f"Part must be one of {', '.join(_PART_TYPES)}.")
    hw_id = str(raw.get("hardware") or base["hardware"]).strip()
    hw = parts_catalog.lookup(hw_id)
    fit = str(raw.get("fit") or base["fit"]).strip().lower()
    require(fit in parts_catalog.FITS, f"Fit must be one of {', '.join(parts_catalog.FITS)}.")
    tol = _finite_num(raw.get("bore_tolerance_mm", base["bore_tolerance_mm"]), "bore_tolerance_mm", 0.001, 1.0)
    units = raw.get("units", "mm")
    require(units in ("in", "mm"), "Units must be 'in' or 'mm'.")
    prof_name = str(raw.get("profile") or "generic-pla").strip()
    core.valid_name(prof_name)
    printer = parts_catalog.profile(prof_name)

    usable_x = printer.build_mm[0] - 2.0 * printer.margin_mm
    usable_y = printer.build_mm[1] - 2.0 * printer.margin_mm
    usable_z = printer.build_mm[2]
    min_h = max(1.0, printer.min_layers * printer.layer_mm)
    bore_d = hw.clearance(fit)
    min_margin = max(hw.head_od_mm / 2.0, (bore_d + tol) / 2.0 + printer.wall + 0.5)

    defaults_dims = parts_design.defaults(hw)[part]
    raw_dims = raw.get("dimensions") if isinstance(raw.get("dimensions"), dict) else {}
    dims: dict[str, float | int] = {}

    if part == "plate":
        min_w = max(25.0, hw.head_od_mm + printer.wall + 2.0 * min_margin + 1.0)
        w = min(usable_x, max(min_w, float(raw_dims.get("width_mm", defaults_dims["width_mm"]))))
        d = min(usable_y, max(min_w, float(raw_dims.get("depth_mm", defaults_dims["depth_mm"]))))
        h = min(usable_z, max(min_h, float(raw_dims.get("height_mm", defaults_dims["height_mm"]))))
        max_px = max(hw.head_od_mm + printer.wall + 0.5, w - 2.0 * min_margin)
        max_py = max(hw.head_od_mm + printer.wall + 0.5, d - 2.0 * min_margin)
        min_p = min(max_px, hw.head_od_mm + printer.wall + 0.5)
        px_def = raw_dims.get("pitch_x_mm", max(min_p, w - 2.0 * max(10.0, min_margin)))
        py_def = raw_dims.get("pitch_y_mm", max(min(max_py, hw.head_od_mm + printer.wall + 0.5), d - 2.0 * max(10.0, min_margin)))
        px = min(max_px, max(min_p, float(px_def)))
        min_py = min(max_py, hw.head_od_mm + printer.wall + 0.5)
        py = min(max_py, max(min_py, float(py_def)))
        corner_max = max(0.5, min(w, d) * 0.45)
        corner = min(corner_max, max(0.5, float(raw_dims.get("corner_mm", defaults_dims["corner_mm"]))))
        dims = {
            "width_mm": round(w, 3),
            "depth_mm": round(d, 3),
            "height_mm": round(h, 3),
            "pitch_x_mm": round(px, 3),
            "pitch_y_mm": round(py, 3),
            "corner_mm": round(corner, 3),
        }
    elif part == "flange":
        min_out = max(36.0, 2.0 * (hw.head_od_mm + printer.wall + min_margin))
        out_d = min(min(usable_x, usable_y), max(min_out, float(raw_dims.get("outside_mm", defaults_dims["outside_mm"]))))
        h = min(usable_z, max(min_h, float(raw_dims.get("height_mm", defaults_dims["height_mm"]))))
        cb = float(raw_dims.get("center_bore_mm", defaults_dims["center_bore_mm"]))
        cb = min(max(4.0, cb), max(4.0, out_d - 2.0 * (hw.head_od_mm + 2.0 * printer.wall + 1.0)))
        bc_min = cb + hw.head_od_mm + 2.0 * printer.wall + 0.5
        bc_max = max(bc_min, out_d - 2.0 * min_margin)
        bc = min(bc_max, max(bc_min, float(raw_dims.get("bolt_circle_mm", (bc_min + bc_max) * 0.5))))
        bcount_raw = int(round(float(raw_dims.get("bolt_count", defaults_dims["bolt_count"]))))
        max_bolts = max(2, int(math.floor(math.pi * bc / max(1.0, hw.head_od_mm + printer.wall + 0.5))))
        bcount = max(2, min(min(24, max_bolts), bcount_raw))
        dims = {
            "outside_mm": round(out_d, 3),
            "height_mm": round(h, 3),
            "center_bore_mm": round(cb, 3),
            "bolt_circle_mm": round(bc, 3),
            "bolt_count": bcount,
        }
    elif part == "spacer":
        min_out = max(12.0, bore_d + tol + 2.0 * printer.wall + 1.0, hw.head_od_mm + 1.0)
        out_d = min(min(usable_x, usable_y), max(min_out, float(raw_dims.get("outside_mm", defaults_dims["outside_mm"]))))
        h = min(usable_z, max(min_h, float(raw_dims.get("height_mm", defaults_dims["height_mm"]))))
        dims = {"outside_mm": round(out_d, 3), "height_mm": round(h, 3)}
    elif part == "standoff":
        min_af = max(12.0, bore_d + tol + 2.0 * printer.wall + 1.5, hw.head_od_mm + 1.0)
        af = min(min(usable_x * math.sqrt(3) / 2.0, usable_y), max(min_af, float(raw_dims.get("across_flats_mm", defaults_dims["across_flats_mm"]))))
        h = min(usable_z, max(min_h, float(raw_dims.get("height_mm", defaults_dims["height_mm"]))))
        dims = {"across_flats_mm": round(af, 3), "height_mm": round(h, 3)}
    else:  # coupon
        pitch = min(usable_x / 5.0, max(defaults_dims["pitch_mm"], float(raw_dims.get("pitch_mm", defaults_dims["pitch_mm"]))))
        h = min(usable_z, max(min_h, float(raw_dims.get("height_mm", defaults_dims["height_mm"]))))
        step = min(0.5, max(0.05, float(raw_dims.get("step_mm", defaults_dims["step_mm"]))))
        dims = {"pitch_mm": round(pitch, 3), "height_mm": round(h, 3), "step_mm": round(step, 3)}

    title = raw.get("title")
    clean_title = (
        str(title).strip()[:80]
        if isinstance(title, str) and title.strip()
        else f"Mounting {part.title()} ({hw.id})"
    )
    out = {
        "domain": "part",
        "kind": "part",
        "part": part,
        "hardware": hw.id,
        "fit": fit,
        "bore_tolerance_mm": round(tol, 4),
        "units": units,
        "profile": prof_name,
        "dimensions": dims,
        "title": clean_title,
    }
    return _attach_common_meta(out, raw)


def _normalize_profile_spec(raw: dict) -> dict:
    from shapely import Point, Polygon
    from ...parts import catalog as parts_catalog

    base = default_spec("profile")
    units = raw.get("units", "mm")
    require(units in ("in", "mm"), "Units must be 'in' or 'mm'.")
    prof_name = str(raw.get("profile") or "generic-pla").strip()
    core.valid_name(prof_name)
    printer = parts_catalog.profile(prof_name)
    scale = _finite_num(raw.get("scale", base["scale"]), "scale", 0.000001, 10000.0)
    min_h = max(1.0, printer.min_layers * printer.layer_mm)
    thickness = _finite_num(raw.get("thickness_mm", base["thickness_mm"]), "thickness_mm", min_h, printer.build_mm[2])

    raw_outline = raw.get("outline_mm")
    if not isinstance(raw_outline, list) or len(raw_outline) < 3:
        w = _finite_num(raw.get("width_mm") or base["width_mm"], "width_mm", 6.0, printer.build_mm[0] - 2 * printer.margin_mm)
        d = _finite_num(raw.get("depth_mm") or base["depth_mm"], "depth_mm", 6.0, printer.build_mm[1] - 2 * printer.margin_mm)
        outline = [[0.0, 0.0], [round(w, 4), 0.0], [round(w, 4), round(d, 4)], [0.0, round(d, 4)]]
    else:
        outline = [
            [round(float(pt[0]), 4), round(float(pt[1]), 4)]
            for pt in raw_outline[:512]
            if isinstance(pt, (list, tuple)) and len(pt) == 2 and all(math.isfinite(float(v)) for v in pt)
        ]
        if len(outline) >= 2 and outline[0] == outline[-1]:
            outline.pop()
        require(3 <= len(outline) <= 512, "Profile outline must have 3 to 512 vertices.")

    poly = Polygon(outline)
    require(poly.is_valid and poly.area > 0, "Profile outline must be a simple valid polygon.")
    ox, oy, xmax, ymax = poly.bounds
    if abs(ox) > 1e-6 or abs(oy) > 1e-6:
        outline = [[round(x - ox, 4), round(y - oy, 4)] for x, y in outline]
        poly = Polygon(outline)
        ox, oy, xmax, ymax = poly.bounds
    cur_w, cur_d = xmax - ox, ymax - oy

    usable_x = printer.build_mm[0] - 2.0 * printer.margin_mm
    usable_y = printer.build_mm[1] - 2.0 * printer.margin_mm
    target_w = raw.get("width_mm")
    target_d = raw.get("depth_mm")
    sx = 1.0
    sy = 1.0
    if isinstance(target_w, (int, float)) and type(target_w) is not bool and math.isfinite(float(target_w)) and float(target_w) > 0:
        clamped_w = min(usable_x, max(6.0, float(target_w)))
        if cur_w > 1e-6 and abs(clamped_w - cur_w) > 1e-4:
            sx = clamped_w / cur_w
    if isinstance(target_d, (int, float)) and type(target_d) is not bool and math.isfinite(float(target_d)) and float(target_d) > 0:
        clamped_d = min(usable_y, max(6.0, float(target_d)))
        if cur_d > 1e-6 and abs(clamped_d - cur_d) > 1e-4:
            sy = clamped_d / cur_d

    if abs(sx - 1.0) > 1e-6 or abs(sy - 1.0) > 1e-6:
        outline = [[round(x * sx, 4), round(y * sy, 4)] for x, y in outline]
        poly = Polygon(outline)
        ox, oy, xmax, ymax = poly.bounds
        cur_w, cur_d = xmax - ox, ymax - oy

    fit_ratio = min(1.0, usable_x / max(cur_w, 1e-6), usable_y / max(cur_d, 1e-6))
    if fit_ratio < 1.0 - 1e-6:
        outline = [[round(x * fit_ratio, 4), round(y * fit_ratio, 4)] for x, y in outline]
        poly = Polygon(outline)
        ox, oy, xmax, ymax = poly.bounds
        cur_w, cur_d = xmax - ox, ymax - oy
        sx *= fit_ratio
        sy *= fit_ratio

    raw_holes = raw.get("holes_mm") if isinstance(raw.get("holes_mm"), list) else []
    holes: list[list[float]] = []
    for h in raw_holes[:96]:
        if not (isinstance(h, (list, tuple)) and len(h) == 3):
            continue
        hx, hy, hd = float(h[0]) * sx, float(h[1]) * sy, float(h[2])
        if not (math.isfinite(hx) and math.isfinite(hy) and math.isfinite(hd)) or hd <= 0.5:
            continue
        pt = Point(hx, hy)
        if not poly.contains(pt):
            continue
        if poly.exterior.distance(pt) - hd / 2.0 + 1e-7 < printer.wall:
            continue
        if any(math.hypot(hx - ph[0], hy - ph[1]) - (hd + ph[2]) / 2.0 + 1e-7 < printer.wall for ph in holes):
            continue
        holes.append([round(hx, 4), round(hy, 4), round(hd, 4)])

    title = raw.get("title")
    clean_title = (
        str(title).strip()[:80]
        if isinstance(title, str) and title.strip()
        else "Extruded Profile"
    )
    out = {
        "domain": "profile",
        "kind": "profile",
        "units": units,
        "profile": prof_name,
        "scale": round(scale, 6),
        "thickness_mm": round(thickness, 3),
        "width_mm": round(cur_w, 3),
        "depth_mm": round(cur_d, 3),
        "outline_mm": outline,
        "holes_mm": holes,
        "title": clean_title,
    }
    return _attach_common_meta(out, raw)


def _normalize_custom_spec(raw: dict) -> dict:
    from ...parts import catalog as parts_catalog

    base = default_spec("custom")
    units = raw.get("units", "mm")
    require(units in ("in", "mm"), "Units must be 'in' or 'mm'.")
    prof_name = str(raw.get("profile") or "generic-pla").strip()
    core.valid_name(prof_name)
    printer = parts_catalog.profile(prof_name)
    shape_kind = str(raw.get("shape_kind") or base["shape_kind"]).strip().lower()
    require(shape_kind in _CUSTOM_SHAPES, f"shape_kind must be one of {', '.join(_CUSTOM_SHAPES)}.")

    usable_x = printer.build_mm[0] - 2.0 * printer.margin_mm
    usable_y = printer.build_mm[1] - 2.0 * printer.margin_mm
    usable_z = printer.build_mm[2]
    min_h = max(1.0, printer.min_layers * printer.layer_mm)

    w = min(usable_x, max(12.0, float(raw.get("width_mm") or base["width_mm"])))
    d = min(usable_y, max(12.0, float(raw.get("depth_mm") or base["depth_mm"])))
    h = min(usable_z, max(min_h, float(raw.get("height_mm") or base["height_mm"])))
    wall = min(min(w, d) * 0.25, max(printer.wall, float(raw.get("wall_mm") or base["wall_mm"])))
    floor = min(max(min_h, h - 1.0), max(min_h, float(raw.get("floor_mm") or base["floor_mm"])))
    diam = min(min(usable_x, usable_y), max(12.0, float(raw.get("diameter_mm") or base["diameter_mm"])))

    if shape_kind == "tray" and h < floor + 2.0:
        h = min(usable_z, floor + 2.0)

    raw_holes = raw.get("holes_mm") if isinstance(raw.get("holes_mm"), list) else []
    holes: list[list[float]] = []
    for item in raw_holes[:32]:
        if not (isinstance(item, (list, tuple)) and len(item) == 3):
            continue
        hx, hy, hd = float(item[0]), float(item[1]), float(item[2])
        if not (math.isfinite(hx) and math.isfinite(hy) and math.isfinite(hd)) or hd <= 0.5:
            continue
        r = hd / 2.0
        if shape_kind == "cylinder":
            if math.hypot(hx, hy) + r + printer.wall + 0.5 > diam / 2.0:
                continue
        else:
            margin = (wall if shape_kind == "tray" else 0.0) + printer.wall + r + 0.5
            if hx < margin or hx > w - margin or hy < margin or hy > d - margin:
                continue
        if any(math.hypot(hx - ph[0], hy - ph[1]) - (hd + ph[2]) / 2.0 < printer.wall + 0.2 for ph in holes):
            continue
        holes.append([round(hx, 3), round(hy, 3), round(hd, 3)])

    raw_cuts = raw.get("cutouts") if isinstance(raw.get("cutouts"), list) else []
    cutouts: list[dict] = []
    if shape_kind == "tray":
        for c in raw_cuts[:8]:
            if not isinstance(c, dict):
                continue
            cw = max(3.0, min(w - 2 * wall - 2.0, float(c.get("width_mm", 14.0))))
            ch = max(2.0, min(h - floor - 1.0, float(c.get("height_mm", 8.0))))
            z0 = max(floor + 0.5, min(h - ch - 0.5, float(c.get("z_mm", floor + 2.0))))
            if cw >= 3.0 and ch >= 2.0:
                cutouts.append(
                    {
                        "id": f"port-{len(cutouts) + 1}",
                        "width_mm": round(cw, 3),
                        "height_mm": round(ch, 3),
                        "z_mm": round(z0, 3),
                    }
                )

    title = raw.get("title")
    clean_title = (
        str(title).strip()[:80]
        if isinstance(title, str) and title.strip()
        else f"Custom {shape_kind.title()}"
    )
    out = {
        "domain": "custom",
        "kind": "custom",
        "units": units,
        "profile": prof_name,
        "shape_kind": shape_kind,
        "width_mm": round(w, 3),
        "depth_mm": round(d, 3),
        "height_mm": round(h, 3),
        "wall_mm": round(wall, 3),
        "floor_mm": round(floor, 3),
        "diameter_mm": round(diam, 3),
        "holes_mm": holes,
        "cutouts": cutouts,
        "title": clean_title,
    }
    return _attach_common_meta(out, raw)


def _build_rect_plan_geometry(
    w: float,
    d: float,
    t: float,
    rooms_in: list | None = None,
    *,
    door_width_mm: float | None = None,
    door_count: int = 1,
    window_count: int = 1,
    window_width_mm: float | None = None,
) -> dict:
    h = t / 2.0
    walls = [
        {"id": "south", "start": [round(h, 3), round(h, 3)], "end": [round(w - h, 3), round(h, 3)], "thickness_mm": round(t, 3)},
        {"id": "north", "start": [round(h, 3), round(d - h, 3)], "end": [round(w - h, 3), round(d - h, 3)], "thickness_mm": round(t, 3)},
        {"id": "west", "start": [round(h, 3), round(h, 3)], "end": [round(h, 3), round(d - h, 3)], "thickness_mm": round(t, 3)},
        {"id": "east", "start": [round(w - h, 3), round(h, 3)], "end": [round(w - h, 3), round(d - h, 3)], "thickness_mm": round(t, 3)},
    ]
    doors: list[dict] = []
    windows: list[dict] = []
    south_len = w - 2.0 * h
    north_len = w - 2.0 * h
    side_len = d - 2.0 * h
    desired_door_w = float(door_width_mm) if door_width_mm is not None and math.isfinite(float(door_width_mm)) and float(door_width_mm) > 0 else 914.4
    door_w = min(desired_door_w, max(600.0, south_len * 0.45)) if door_width_mm is not None else min(914.4, max(600.0, south_len * 0.28))
    if door_count and south_len > door_count * door_w + 2.0 * t + 100.0 and d - 2.0 * t > door_w + 150.0:
        offset = max(t + 50.0, (south_len - door_w) * 0.25)
        if door_count == 2:
            offset = (south_len - 2 * door_w) / 3
            require(offset > t, "Increase the plan width to space two entry doors.")
        doors.append(
            {
                "id": "D1",
                "wall": "south",
                "offset_mm": round(offset, 3),
                "width_mm": round(door_w, 3),
                "height_mm": 2032.0,
                "hinge": "start",
                "swing": "left",
            }
        )
        if door_count == 2:
            doors.append(dict(doors[0], id="D2", offset_mm=round(south_len - offset - door_w, 3)))
    target_wins = max(0, min(6, int(window_count)))
    win_candidates = [
        ("north", north_len),
        ("east", side_len),
        ("west", side_len),
    ]
    # Try each free wall before pairing windows on a wall. Reserve room for
    # wall ends and between openings. Never shrink an explicit window width.
    by_wall = {}
    for count in (1, 2):
        for wall_id, wall_len in win_candidates:
            if sum(n for n, _ in by_wall.values()) >= target_wins:
                break
            available = (wall_len - (count + 1) * (t + 50.0)) / count
            win_w = window_width_mm or min(1219.2, max(500.0, wall_len * 0.35), available)
            if win_w <= available and (window_width_mm or win_w >= 500.0):
                by_wall[wall_id] = (count, win_w)
    for wall_id, wall_len in win_candidates:
        count, win_w = by_wall.get(wall_id, (0, 0))
        gap = (wall_len - count * win_w) / (count + 1)
        for idx in range(count):
            windows.append({
                "id": f"W{len(windows) + 1}",
                "wall": wall_id,
                "offset_mm": round(gap + idx * (win_w + gap), 3),
                "width_mm": round(win_w, 3),
                "height_mm": 1219.2,
                "sill_mm": 914.4,
            })
    room_name = "Main Space"
    if isinstance(rooms_in, list) and rooms_in and isinstance(rooms_in[0], dict):
        room_name = _ascii_label(rooms_in[0].get("name", ""), 28, "Main Space")
    rooms = [{"name": room_name, "at": [round(w / 2.0, 3), round(d / 2.0, 3)]}]
    return {"walls": walls, "doors": doors, "windows": windows, "rooms": rooms}


def _normalize_plan_spec(raw: dict) -> dict:
    base = default_spec("plan")
    units = raw.get("units", base["units"])
    require(units in ("in", "mm"), "Units must be 'in' or 'mm'.")
    paper = str(raw.get("paper") or ("letter" if units == "in" else "a4")).strip().lower()
    require(paper in _PLAN_PAPERS, f"Paper must be one of {', '.join(_PLAN_PAPERS)}.")
    scale_raw = raw.get("scale", 48 if units == "in" else 50)
    scale = int(round(_finite_num(scale_raw, "scale", 1, 1000)))
    t = _finite_num(raw.get("wall_thickness_mm", base["wall_thickness_mm"]), "wall_thickness_mm", 50.0, 600.0)
    w = _finite_num(raw.get("width_mm", base["width_mm"]), "width_mm", 1500.0, 100_000.0)
    d = _finite_num(raw.get("depth_mm", base["depth_mm"]), "depth_mm", 1500.0, 100_000.0)

    walls = raw.get("walls")
    doors = raw.get("doors")
    windows = raw.get("windows")
    rooms = raw.get("rooms")
    use_supplied = (
        isinstance(walls, list)
        and len(walls) >= 4
        and not raw.get("_rebuild_rect_walls")
    )
    if use_supplied:
        geom = {
            "walls": walls,
            "doors": doors if isinstance(doors, list) else [],
            "windows": windows if isinstance(windows, list) else [],
            "rooms": rooms if isinstance(rooms, list) and rooms else [{"name": "Main Space", "at": [w / 2.0, d / 2.0]}],
        }
        try:
            from ...plans import model as plans_model
            from .compile import _compile_plan_toml

            cand = {
                "domain": "plan",
                "kind": "plan",
                "units": units,
                "paper": paper,
                "scale": scale,
                "width_mm": round(w, 3),
                "depth_mm": round(d, 3),
                "wall_thickness_mm": round(t, 3),
                **geom,
                "title": _ascii_label(raw.get("title") or base["title"], 42, "Floor Plan"),
            }
            plans_model.parse(tomllib.loads(_compile_plan_toml("concept-preview", cand)))
            return _attach_common_meta(cand, raw)
        except Exception:
            pass

    door_width_hint = raw.get("_door_width_mm")
    door_count_hint = raw.get("_door_count")
    if door_count_hint is not None:
        require(type(door_count_hint) is int and 0 <= door_count_hint <= 2,
                "The rectangular starter takes zero, one or two entry doors.")
    window_count_hint = raw.get("_window_count")
    window_width = raw.get("_window_width_mm")
    if window_width is not None:
        window_width = _finite_num(window_width, "Window width", 1.0, 100_000.0)
    geom = _build_rect_plan_geometry(
        w,
        d,
        t,
        rooms if isinstance(rooms, list) else None,
        door_count=door_count_hint if door_count_hint is not None else 1,
        door_width_mm=float(door_width_hint) if isinstance(door_width_hint, (int, float)) and type(door_width_hint) is not bool else None,
        window_width_mm=window_width,
        window_count=int(window_count_hint) if isinstance(window_count_hint, (int, float)) and type(window_count_hint) is not bool else 1,
    )
    if (isinstance(doors, list) and doors) or (isinstance(windows, list) and windows):
        if all(k is None for k in (door_width_hint, door_count_hint, window_width, window_count_hint)):
            rect_walls = geom["walls"]
            try:
                from ...plans import model as plans_model
                from .compile import _compile_plan_toml

                cand = {
                    "domain": "plan",
                    "kind": "plan",
                    "units": units,
                    "paper": paper,
                    "scale": scale,
                    "width_mm": round(w, 3),
                    "depth_mm": round(d, 3),
                    "wall_thickness_mm": round(t, 3),
                    "walls": rect_walls,
                    "doors": doors if isinstance(doors, list) else geom["doors"],
                    "windows": windows if isinstance(windows, list) else geom["windows"],
                    "rooms": geom["rooms"],
                    "title": _ascii_label(raw.get("title") or base["title"], 42, "Floor Plan"),
                }
                plans_model.parse(tomllib.loads(_compile_plan_toml("concept-preview", cand)))
                return _attach_common_meta(cand, raw)
            except Exception:
                pass
    out = {
        "domain": "plan",
        "kind": "plan",
        "units": units,
        "paper": paper,
        "scale": scale,
        "width_mm": round(w, 3),
        "depth_mm": round(d, 3),
        "wall_thickness_mm": round(t, 3),
        **geom,
        "title": _ascii_label(raw.get("title") or base["title"], 42, "Floor Plan"),
    }
    return _attach_common_meta(out, raw)


def _program_spec(raw, base):
    """An explicit assembly has no implicit case, sheet, rack or hardware."""
    from ...wood.program import DIMENSIONS, resolve

    require(not any(raw.get(k) for k in ("casters", "caster_count", "prop", "plinth_mm",
                                        "frame_bays", "case_doors", "case_drawers", "wall_case")),
            "Place all pieces in wood_program. Remove template options and unmodeled hardware.")
    material = raw.get("material", "wood")
    layout = resolve(raw["wood_program"], material).checked()
    spec = {**base, "family": "workshop", "material": material, "prop": None, "cols": 1,
            "rows": 1, "wood_program": copy.deepcopy(raw["wood_program"]),
            "piece_count": len(layout.pieces)}
    spec["units"] = raw.get("units", raw["wood_program"]["units"])
    # Use the actual common section when the primary stock has a single
    # thickness in the native family range. Individual blanks remain authoritative.
    thicknesses = {min(p.size) for p in layout.fixed if p.material == material}
    if len(thicknesses) == 1 and 15 <= min(thicknesses) <= 30:
        spec["thickness_mm"] = min(thicknesses)
    require(spec["units"] in ("mm", "in"), "Choose mm or in for the display units.")
    currency = raw.get("currency", base["currency"])
    require(isinstance(currency, str) and currency.isascii() and currency.isalpha() and len(currency) == 3,
            "Use a three-letter currency code.")
    spec["currency"] = currency.upper()
    for key, actual in zip(DIMENSIONS, layout.size_mm):
        if raw.get(key) is not None:
            wanted = _finite_num(raw[key], key, 25, 10000)
            require(abs(wanted - actual) <= 0.001,
                    f"The pieces span {actual:g} mm in {key[:-3]}. The requested {wanted:g} mm "
                    "requires changing the piece sizes or positions.")
        spec[key] = actual
    app = normalize_appearance(raw.get("appearance")) or {}
    from ...wood.appearance import check_targets

    check_targets(layout.pieces, app)
    palette = ("frame_color", "panel_color", "accent_color")
    if not set(app).intersection(palette) or app.get("color_source") == "material":
        tone = material_tone(material)
        for key, stock in (("frame_color", "board"), ("panel_color", "sheet")):
            tones = [material_tone(p.material) for p in layout.pieces if p.stock == stock]
            app[key] = next((c for c in tones if c), None) or tone or base["appearance"][key]
        if not any(p.stock == "sheet" for p in layout.pieces):
            app["panel_color"] = app["frame_color"]
        if not any(p.stock == "board" for p in layout.pieces):
            app["frame_color"] = app["panel_color"]
        app.update(accent_color=app["panel_color"], color_source="material")
    elif any(key in app for key in palette):
        tone = material_tone(material)
        if app.get("frame_color") == app.get("panel_color") and app.get("frame_color"):
            app.setdefault("accent_color", app["frame_color"])
        for key in palette:
            app.setdefault(key, tone or app.get("panel_color") or app.get("frame_color") or app.get("accent_color"))
    spec["appearance"] = normalize_appearance({**base["appearance"], **app})
    title = raw.get("title")
    spec["title"] = title.strip()[:80] if isinstance(title, str) and title.strip() else _build_title(spec)
    return _attach_common_meta(spec, raw)


def normalize_spec(raw: dict | None) -> dict:
    """Validate and normalize a Zen Designer spec dictionary across supported domains."""
    if raw is None:
        return default_spec("wood")
    require(isinstance(raw, dict), "Designer spec must be an object.")
    domain = spec_domain(raw)
    if "wood_program" in raw:
        require(domain == "wood", "Wood programs require the wood domain.")
        require("wood_packet" not in raw, "Choose one layout source, wood_program or wood_packet.")
        return _program_spec(raw, default_spec("wood"))
    if domain == "part":
        return _normalize_part_spec(raw)
    if domain == "profile":
        return _normalize_profile_spec(raw)
    if domain == "custom":
        return _normalize_custom_spec(raw)
    if domain == "plan":
        return _normalize_plan_spec(raw)

    base = default_spec("wood")
    spec = copy.deepcopy(base)
    if "wood_packet" in raw:
        from .._wood_packet import normalize_packet, primary_stock

        packet = normalize_packet(raw["wood_packet"], raw.get("units"))
        material, gauge = primary_stock(packet)
        scale = 25.4 if raw["units"] == "in" else 1
        dims = dict(zip(("width_mm", "depth_mm", "height_mm"),
                        [round(n * scale, 6) for n in packet["overall"]]))
        require(all(raw.get(k, v) == v for k, v in dims.items()),
                "Change individual stock sizes and placements in the explicit design.")
        spec.update(**dims, units=raw["units"], family=packet["family"], wood_packet=packet,
                    material=material, thickness_mm=round(gauge * scale, 6),
                    prop=None, cols=1, rows=1, title=_ascii_label(raw.get("title"), 80, "Drawing packet"))
        spec["dimension_provenance"] = {
            key: {"provenance": "estimated",
                  "evidence": f"Codex read page {packet['overall_page']}. Confirm against the original."}
            for key in dims
        }
        return _attach_common_meta(spec, {"intake_id": raw.get("intake_id")})
    family = raw.get("family", base["family"])
    require(
        isinstance(family, str) and family in _WOOD_FAMILIES,
        f"Family must be one of {', '.join(_WOOD_FAMILIES)}.",
    )
    spec["family"] = family
    units = raw.get("units", base["units"])
    require(units in ("in", "mm"), "Units must be 'in' or 'mm'.")
    spec["units"] = units
    currency = raw.get("currency", base["currency"])
    require(
        isinstance(currency, str) and len(currency) == 3 and currency.isalpha(),
        "Currency must be a 3-letter code.",
    )
    spec["currency"] = currency.upper()
    mat = raw.get("material", base["material"])
    require(isinstance(mat, str) and bool(mat.strip()), "Material is required.")
    core.valid_name(mat)
    spec["material"] = mat

    for key in ("thickness_mm", "back_mm", "plinth_mm"):
        lo, hi = _WOOD_BOUNDS[key]
        val = raw.get(key, base[key])
        require(
            isinstance(val, (int, float))
            and type(val) is not bool
            and math.isfinite(val)
            and lo <= float(val) <= hi,
            f"{key} must be between {lo:g} and {hi:g} mm.",
        )
        spec[key] = float(val)

    cols = raw.get("cols", base["cols"])
    rows = raw.get("rows", base["rows"])
    c_lo, c_hi = _WOOD_BOUNDS["cols"]
    r_lo, r_hi = _WOOD_BOUNDS["rows"]
    require(
        type(cols) is int and c_lo <= cols <= c_hi,
        f"Bay columns must be an integer from {int(c_lo)} to {int(c_hi)}.",
    )
    require(
        type(rows) is int and r_lo <= rows <= r_hi,
        f"Shelf tiers must be an integer from {int(r_lo)} to {int(r_hi)}.",
    )
    while cols * rows > 32:
        if cols >= rows and cols > 1:
            cols -= 1
        elif rows > 1:
            rows -= 1
        else:
            break
    spec["cols"] = cols
    spec["rows"] = rows

    prop = raw.get("prop", base["prop"])
    if prop in ("", "none"):
        prop = None
    require(
        prop is None or (isinstance(prop, str) and prop in PROP_PRESETS),
        f"Unsupported prop {prop!r}.",
    )
    spec["prop"] = prop
    bays = raw.get("frame_bays")
    if bays is not None:
        require(family in _FRAMED_FAMILIES and not prop, "Bay layouts require a frame without tote inserts.")
        require(
            isinstance(bays, list) and len(bays) == cols
            and all(b in ("open", "drawers", "shelves", "lower-shelf", "doors") for b in bays),
            "Give one bay per column, left to right, using open, drawers, shelves, lower-shelf or doors.",
        )
        spec["frame_bays"] = list(bays)
    if "case_doors" in raw or "case_drawers" in raw or bays is not None:
        n = raw.get("case_doors", 2 if bays and "doors" in bays else 0)
        drawers = raw.get("case_drawers", 2 if bays and "drawers" in bays else 0)
        require(type(n) is int and n in (0, 1, 2), "Choose zero, one or two cabinet doors.")
        require(type(drawers) is int and 0 <= drawers <= 8, "Choose up to eight drawers per stack.")
        hand = raw.get("hinge_side", "left")
        require(hand in ("left", "right"), "Choose a left or right hinge.")
        wall = raw.get("wall_case", False)
        require(type(wall) is bool, "Wall mounting must be true or false.")
        if bays:
            require(not wall, "A framed design cannot be a wall cabinet.")
            require(bool(n) == ("doors" in bays) and bool(drawers) == ("drawers" in bays),
                    "Match the door and drawer counts to the selected bays.")
        else:
            require(family not in _FRAMED_FAMILIES and cols == 1 and not prop,
                    "Use one cabinet bay without tote inserts for a door or pin-shelf layout.")
            require(not (drawers and (n or rows > 1)),
                    "A single cabinet can hold a drawer stack or shelves with optional doors. "
                    "Use separate frame bays for both.")
        spec.update(case_doors=n, hinge_side=hand, wall_case=wall)
        if drawers:
            spec["case_drawers"] = drawers
    spec["casters"] = raw.get("casters", base["casters"])
    require(type(spec["casters"]) is bool, "Casters must be true or false.")
    if spec.get("wall_case"):
        require(not spec["casters"] and not spec["plinth_mm"], "Remove casters and the plinth for a wall cabinet.")
    if "drawer_mm" in raw:
        spec["drawer_mm"] = _finite_num(raw["drawer_mm"], "Drawer stock", 11, 20)
    if raw.get("caster_count") is not None:
        cc = raw["caster_count"]
        require(type(cc) is int and cc in (4, 6, 8), "Caster count must be 4, 6, or 8.")
        spec["caster_count"] = cc

    for key in ("width_mm", "depth_mm", "height_mm"):
        lo, hi = _WOOD_BOUNDS[key]
        val = raw.get(key)
        if val is None or val == "":
            spec[key] = None
        else:
            require(
                isinstance(val, (int, float))
                and type(val) is not bool
                and math.isfinite(val)
                and lo <= float(val) <= hi,
                f"{key} must be between {lo:g} and {hi:g} mm.",
            )
            spec[key] = float(val)

    app_raw = raw.get("appearance", base["appearance"])
    if app_raw is None:
        spec["appearance"] = copy.deepcopy(base["appearance"])
    else:
        norm_app = normalize_appearance(app_raw) or copy.deepcopy(base["appearance"])
        merged_app = {**base["appearance"], **norm_app}
        spec["appearance"] = normalize_appearance(merged_app)

    title = raw.get("title")
    spec["title"] = (
        str(title).strip()[:80]
        if isinstance(title, str) and title.strip()
        else _build_title(spec)
    )
    return _attach_common_meta(spec, raw)


def _build_title(spec: dict) -> str:
    if "wood_program" in spec:
        return f"Wood assembly · {spec['piece_count']} pieces"
    if spec.get("frame_bays"):
        return f"{spec['family'].title()} · " + " / ".join(b.replace("-", " ") for b in spec["frame_bays"])
    if spec.get("case_drawers"):
        return f"Cabinet · {spec['case_drawers']} drawers"
    if spec["family"] == "shelves" and not spec.get("prop") and spec["cols"] == 1:
        return f"Bookcase · {spec['rows'] - 1} shelves"
    if "case_doors" in spec:
        doors = spec["case_doors"]
        return ("Wall cabinet" if spec.get("wall_case") else "Cabinet") + (
            f" · {doors} door{'s' if doors > 1 else ''}" if doors else " · Open")
    cols = spec["cols"]
    rows = spec["rows"]
    prop = spec.get("prop")
    fam = spec["family"].replace("-", " ").title()
    if prop and prop in PROP_PRESETS:
        size_tag = prop.removeprefix("tote-").replace("gal", "-gal")
        return f"{cols}x{rows} {size_tag} Tote {fam}"
    return f"{cols}x{rows} {fam}"


def _color_for_phrase(phrase: str) -> tuple[str, str] | None:
    hit = parse_color_phrase(phrase)
    if hit is not None:
        return hit
    low = phrase.strip().lower()
    if "unpainted" in low or "natural" in low or "birch" in low:
        return "natural-birch", FINISH_PRESETS["natural-birch"]
    return None


def _apply_color_intent(message: str, spec: dict) -> tuple[bool, list[str]]:
    """Parse whole-unit or split frame/shelf/accent finish updates from message."""
    low = color_request(message.lower())
    app = copy.deepcopy(spec["appearance"])
    notes: list[str] = []
    changed = False

    part_patterns = [
        (
            "frame_color",
            "frame",
            r"(?:frame|sides?|body|carcase|outer)\s+(?:in\s+|is\s+|to\s+|as\s+)?([a-z][a-z\s-]{1,28})",
        ),
        (
            "panel_color",
            "shelves",
            r"(?:shelves?|shelf|panels?|interior|dividers?|tabletops?|worktops?|tops?)\s+(?:in\s+|is\s+|to\s+|as\s+)?([a-z][a-z\s-]{1,28})",
        ),
        (
            "accent_color",
            "accents",
            r"(?:accent|doors?|drawers?|fronts?|trim)\s+(?:in\s+|is\s+|to\s+|as\s+)?([a-z][a-z\s-]{1,28})",
        ),
    ]
    split_hits = 0
    for key, label, pattern in part_patterns:
        for m in re.finditer(pattern, low):
            chunk = re.split(r"\b(?:and|with|,)\b", m.group(1))[0]
            hit = _color_for_phrase(chunk)
            if hit:
                preset, _hex = hit
                app[key] = preset
                notes.append(f"{label} {preset}")
                split_hits += 1
                changed = True
                break

    adj_patterns = [
        ("frame_color", "frame", r"([a-z]+(?:\s+[a-z]+)?)\s+(?:frame|body|carcase)"),
        ("panel_color", "shelves", r"([a-z]+(?:\s+[a-z]+)?)\s+(?:shelves?|panels?|dividers?|tabletops?|worktops?|tops?)"),
        ("accent_color", "accents", r"([a-z]+(?:\s+[a-z]+)?)\s+(?:accent|doors?|drawers?|trim)"),
    ]
    if not split_hits:
        for key, label, pattern in adj_patterns:
            for m in re.finditer(pattern, low):
                hit = _color_for_phrase(m.group(1))
                if hit:
                    preset, _hex = hit
                    app[key] = preset
                    notes.append(f"{label} {preset}")
                    split_hits += 1
                    changed = True
                    break

    if split_hits:
        if all(
            app.get(k) in _WOOD_TONE_PRESETS
            for k in ("frame_color", "panel_color")
        ):
            app["finish"] = "clear-coat"
        else:
            app["finish"] = "painted-matte" if "matte" in low else "painted-satin"
    else:
        if re.search(r"\b(unpainted|raw\s+wood|bare\s+wood)\b", low):
            app["frame_color"] = "natural-birch"
            app["panel_color"] = "natural-birch"
            app["accent_color"] = "natural-birch"
            app["finish"] = "natural"
            app["sheen"] = "matte"
            notes.append("unpainted natural birch")
            changed = True
        else:
            scrubbed = re.sub(
                r"(?:black|yellow)\s+(?:plastic\s+)?(?:totes?|bins?|crates?|lids?)",
                " ",
                low,
            )
            scrubbed = re.sub(r"with\s+yellow\s+lids?", " ", scrubbed)
            hit = parse_color_phrase(scrubbed)
            if hit:
                preset, _hex = hit
                app["frame_color"] = preset
                app["panel_color"] = preset
                app["accent_color"] = preset
                if preset in _WOOD_TONE_PRESETS:
                    app["finish"] = ("stained" if preset in ("warm-oak", "walnut")
                                     or re.search(r"\bstain(?:ed)?\b", low) else "clear-coat")
                else:
                    app["finish"] = "painted-matte" if "matte" in low else "painted-satin"
                notes.append(f"finish {preset}")
                changed = True

    if re.search(r"\bgloss(?:y)?\b", low):
        app["sheen"] = "gloss"
        changed = True
    elif re.search(r"\bmatte\b", low):
        app["sheen"] = "matte"
        if app.get("finish") == "painted-satin":
            app["finish"] = "painted-matte"
        changed = True
    elif re.search(r"\bsatin\b", low):
        app["sheen"] = "satin"
        if app.get("finish") == "painted-matte":
            app["finish"] = "painted-satin"
        changed = True

    if changed and any(app.get(k) != spec["appearance"].get(k) for k in ("frame_color", "panel_color", "accent_color")):
        app.pop("color_source", None)
    spec["appearance"] = normalize_appearance(app) or spec["appearance"]
    return changed, notes
