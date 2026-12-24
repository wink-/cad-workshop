"""Offline drawing/photo classification, callout extraction, and domain spec builders."""

from __future__ import annotations

import re
from pathlib import Path

from ..capture import dimensions as cap_dims
from ..parts import catalog as parts_catalog
from . import designer
from ._providers import FASTENER_RE, parse_wxdxh


def _extract_callouts(lines: list[str], prompt: str | None) -> list[dict]:
    """Extract normalized dimensional callouts using workshop.capture.dimensions.labels()."""
    hits: list[dict] = []
    combined = list(lines)
    if prompt:
        combined.append(prompt.strip())
    joined = " ".join(lines).lower()
    default_unit = (
        "mm"
        if "mm" in joined or "millimeter" in joined
        else ("in" if "inch" in joined or '"' in joined else None)
    )

    for line in combined:
        for row in cap_dims.labels(line, units=default_unit):
            mm_val = row.get("mm")
            if mm_val is None and row.get("unit") == "unknown" and default_unit:
                mm_val = round(float(row["value"]) * cap_dims.UNITS[default_unit], 6)
            hits.append({**row, "mm": mm_val, "line": line[:160]})
    return hits


def _classify_domain(
    *,
    domain_override: str,
    filename: str,
    mime: str,
    prompt: str | None,
    lines: list[str],
    callouts: list[dict],
    traced: dict | None,
    calibration: dict | None,
) -> tuple[str, float, str]:
    blob = " ".join([filename, prompt or "", *lines]).lower()
    if mime == "application/pdf":
        source_kind = "drawing_pdf"
    elif mime == "image/svg+xml":
        source_kind = "svg_drawing"
    elif traced is not None:
        source_kind = "calibrated_silhouette"
    elif any(k in blob for k in ("mcmaster", "drawing", "blueprint", "pitch", "Ø", "dia")):
        source_kind = "drawing_image"
    else:
        source_kind = "object_photo"

    if domain_override != "auto":
        return domain_override, 1.0, source_kind

    scores = {"part": 0.0, "profile": 0.0, "custom": 0.0, "wood": 0.0, "plan": 0.0}

    keyword_weights = (
        ("plan", 2.0, ("floor plan", "floorplan", "bedroom", "bathroom", "living room", "door", "window", "wall", "sqft", "sq ft", "room", "garage plan", "studio plan")),
        ("part", 2.0, ("mcmaster", "mounting plate", "plate", "flange", "spacer", "standoff", "coupon", "bracket", "bolt circle", "bcd", "pcd", "pitch", "clearance", "hole", "bore", "countersink", "thru")),
        ("wood", 2.2, ("shelf", "shelves", "shelving", "tote", "27-gal", "17-gal", "12-gal", "workbench", "desk", "table", "bench", "cabinet", "plywood", "birch", "walnut", "oak", "pine", "casters", "youtube", "bookcase", "garage storage", "wood")),
        ("custom", 2.0, ("enclosure", "housing", "case", "box", "tray", "pcb", "electronics", "3d print", "stl", "3mf", "lid", "boss")),
        ("profile", 2.0, ("profile", "silhouette", "gasket", "template", "extrude", "outline", "dxf", "laser")),
    )
    for dom, weight, keywords in keyword_weights:
        for kw in keywords:
            if kw in blob:
                scores[dom] += weight

    if FASTENER_RE.search(blob):
        scores["part"] += 3.0
    if callouts:
        scores["part"] += min(3.0, 0.8 * len(callouts))
        if any(c.get("kind") in ("diameter", "metric thread") for c in callouts):
            scores["part"] += 1.5
    if mime == "application/pdf" and callouts:
        scores["part"] += 1.5
    if traced is not None:
        scores["profile"] += 3.0
        if len(traced.get("holes_mm") or []) >= 1 and scores["part"] < 3.0:
            scores["profile"] += 1.0
    if calibration is not None and scores["wood"] == 0 and scores["plan"] == 0 and scores["part"] == 0:
        scores["profile"] += 1.5

    best = max(scores, key=lambda k: scores[k])
    top_score = scores[best]
    if top_score <= 0.0:
        best = "custom" if mime != "application/pdf" else "part"
        conf = 0.55
    else:
        total = sum(scores.values())
        conf = round(min(0.98, max(0.55, top_score / max(total, 1.0) + 0.25)), 2)

    if best == "plan":
        source_kind = "floor_plan_sketch"
    elif best == "wood":
        source_kind = "woodworking_reference"
    return best, conf, source_kind


def _infer_hardware_from_text_and_callouts(blob: str, callouts: list[dict]) -> str:
    m = FASTENER_RE.search(blob)
    if m:
        tok = m.group(1)
        tok = tok.upper() if tok.lower().startswith("m") else tok
        try:
            parts_catalog.lookup(tok)
            return tok
        except ValueError:
            pass
    hw_table = parts_catalog.hardware()
    for c in callouts:
        if c.get("kind") == "diameter" and c.get("mm") is not None:
            dia = float(c["mm"])
            best_id = None
            best_diff = 0.6
            for hid, hw in hw_table.items():
                if not hid.startswith("M"):
                    continue
                for target in (hw.close_mm, hw.normal_mm, hw.loose_mm):
                    diff = abs(dia - target)
                    if diff < best_diff:
                        best_diff = diff
                        best_id = hid
            if best_id:
                return best_id
    return "M4"


def _offline_build_part(
    blob: str,
    lines: list[str],
    callouts: list[dict],
    calibration: dict | None,
    img_w: int,
    img_h: int,
) -> tuple[dict, dict[str, dict], str]:
    part = "plate"
    if any(k in blob for k in ("flange", "bolt circle", "pcd", "bcd", "center bore")):
        part = "flange"
    elif "standoff" in blob or "across flats" in blob or "hex" in blob:
        part = "standoff"
    elif "spacer" in blob or "sleeve" in blob or "bushing" in blob:
        part = "spacer"
    elif "coupon" in blob or "gauge" in blob:
        part = "coupon"

    hw_id = _infer_hardware_from_text_and_callouts(blob, callouts)
    units = "in" if re.search(r"\b(?:inch|inches|in)\b|\"", blob) and "mm" not in blob else "mm"
    dims: dict[str, float | int] = {}
    prov: dict[str, dict] = {}

    def _set(key: str, val_mm: float, evidence: str) -> None:
        dims[key] = round(float(val_mm), 3)
        prov[key] = {"provenance": "measured", "evidence": evidence[:180]}

    parsed = parse_wxdxh([*lines, blob], default_units=units)
    if parsed is not None and part == "plate":
        v1, v2, v3, matched = parsed
        _set("width_mm", max(v1, v2), f"Drawing callout: {matched}")
        _set("depth_mm", min(v1, v2), f"Drawing callout: {matched}")
        if v3 is not None:
            _set("height_mm", v3, f"Drawing callout: {matched}")

    for c in callouts:
        if c.get("mm") is None:
            continue
        mm_val = float(c["mm"])
        ln = c.get("line", "").lower()
        ev = f"Drawing callout: {c['callout']}"
        if c["kind"] == "radius" and part == "plate" and "corner_mm" not in dims:
            _set("corner_mm", mm_val, ev)
        elif any(tok in ln for tok in ("width", "length", "overall w")) and "width_mm" not in dims:
            if part == "plate":
                _set("width_mm", mm_val, ev)
        elif any(tok in ln for tok in ("depth", "height", "overall d")) and "depth_mm" not in dims and "thk" not in ln and "thick" not in ln:
            if part == "plate":
                _set("depth_mm", mm_val, ev)
        elif any(tok in ln for tok in ("thick", "thk", "thickness")) and "height_mm" not in dims:
            _set("height_mm", mm_val, ev)
        elif any(tok in ln for tok in ("pitch x", "x pitch", "hole x", "center-to-center x")) and part == "plate":
            _set("pitch_x_mm", mm_val, ev)
        elif any(tok in ln for tok in ("pitch y", "y pitch", "hole y", "center-to-center y")) and part == "plate":
            _set("pitch_y_mm", mm_val, ev)
        elif "pitch" in ln and part == "plate":
            if "pitch_x_mm" not in dims:
                _set("pitch_x_mm", mm_val, ev)
            elif "pitch_y_mm" not in dims:
                _set("pitch_y_mm", mm_val, ev)
        elif any(tok in ln for tok in ("outside", "outer dia", "od")) and part in ("flange", "spacer"):
            _set("outside_mm", mm_val, ev)
        elif any(tok in ln for tok in ("center bore", "bore", "id")) and part == "flange" and "center_bore_mm" not in dims:
            _set("center_bore_mm", mm_val, ev)
        elif any(tok in ln for tok in ("bolt circle", "bcd", "pcd")) and part == "flange":
            _set("bolt_circle_mm", mm_val, ev)
        elif any(tok in ln for tok in ("across flats", "hex")) and part == "standoff":
            _set("across_flats_mm", mm_val, ev)

    if calibration and part == "plate":
        if "width_mm" not in dims:
            _set(
                "width_mm",
                calibration["mm_per_px"] * img_w * 0.7,
                f"Calibrated from {calibration['span_mm']:g} mm span",
            )
        if "depth_mm" not in dims:
            _set(
                "depth_mm",
                calibration["mm_per_px"] * img_h * 0.7,
                f"Calibrated from {calibration['span_mm']:g} mm span",
            )

    spec = designer.normalize_spec(
        {
            "domain": "part",
            "kind": "part",
            "part": part,
            "hardware": hw_id,
            "fit": "normal",
            "units": units,
            "dimensions": dims,
            "dimension_provenance": prov,
            "title": f"{part.title()} ({hw_id})",
        }
    )
    summary = (
        f"Extracted {part} ({hw_id}) from drawing/reference with "
        f"{sum(1 for v in prov.values() if v['provenance'] == 'measured')} measured callout(s)."
    )
    return spec, prov, summary


def _offline_build_profile_or_custom(
    domain: str,
    blob: str,
    lines: list[str],
    callouts: list[dict],
    calibration: dict | None,
    traced: dict | None,
    img_w: int,
    img_h: int,
) -> tuple[dict, dict[str, dict], str]:
    prov: dict[str, dict] = {}
    units = "in" if re.search(r"\b(?:inch|inches|in)\b|\"", blob) and "mm" not in blob else "mm"

    thickness_mm = None
    for c in callouts:
        if c.get("mm") is not None and any(tok in c.get("line", "").lower() for tok in ("thick", "thk", "height")):
            thickness_mm = float(c["mm"])
            prov["thickness_mm" if domain == "profile" else "height_mm"] = {
                "provenance": "measured",
                "evidence": f"Drawing callout: {c['callout']}",
            }
            break

    if traced is not None:
        w_mm = float(traced["width_mm"])
        d_mm = float(traced["depth_mm"])
        ev = f"Calibrated silhouette trace ({calibration['span_mm']:g} mm span)"
        prov["width_mm"] = {"provenance": "measured", "evidence": ev}
        prov["depth_mm"] = {"provenance": "measured", "evidence": ev}
        if domain == "profile":
            spec = designer.normalize_spec(
                {
                    "domain": "profile",
                    "kind": "profile",
                    "units": units,
                    "thickness_mm": thickness_mm or 4.0,
                    "width_mm": w_mm,
                    "depth_mm": d_mm,
                    "outline_mm": traced["outline_mm"],
                    "holes_mm": traced["holes_mm"],
                    "dimension_provenance": prov,
                    "title": "Calibrated Profile",
                }
            )
            return spec, prov, f"Traced calibrated 2D profile ({w_mm:.1f} × {d_mm:.1f} mm, {len(traced['holes_mm'])} hole(s))."
        shape_kind = "tray" if any(k in blob for k in ("tray", "enclosure", "case", "housing")) else "box"
        spec = designer.normalize_spec(
            {
                "domain": "custom",
                "kind": "custom",
                "units": units,
                "shape_kind": shape_kind,
                "width_mm": w_mm,
                "depth_mm": d_mm,
                "height_mm": thickness_mm or 20.0,
                "holes_mm": traced["holes_mm"],
                "dimension_provenance": prov,
                "title": f"Calibrated {shape_kind.title()}",
            }
        )
        return spec, prov, f"Built calibrated {shape_kind} ({w_mm:.1f} × {d_mm:.1f} mm)."

    w_mm = None
    d_mm = None
    h_mm = thickness_mm
    parsed = parse_wxdxh([*lines, blob], default_units=units)
    if parsed is not None:
        w_mm, d_mm, v3, matched = parsed
        prov["width_mm"] = {"provenance": "measured", "evidence": f"Prompt/text callout: {matched}"}
        prov["depth_mm"] = {"provenance": "measured", "evidence": f"Prompt/text callout: {matched}"}
        if v3 is not None:
            h_mm = v3
            prov["thickness_mm" if domain == "profile" else "height_mm"] = {
                "provenance": "measured",
                "evidence": f"Prompt/text callout: {matched}",
            }

    if w_mm is None and calibration is not None:
        w_mm = round(calibration["mm_per_px"] * img_w * 0.7, 2)
        d_mm = round(calibration["mm_per_px"] * img_h * 0.7, 2)
        ev = f"Calibrated from {calibration['span_mm']:g} mm span"
        prov["width_mm"] = {"provenance": "measured", "evidence": ev}
        prov["depth_mm"] = {"provenance": "measured", "evidence": ev}

    if domain == "profile":
        spec = designer.normalize_spec(
            {
                "domain": "profile",
                "kind": "profile",
                "units": units,
                "thickness_mm": h_mm or 4.0,
                "width_mm": w_mm or 80.0,
                "depth_mm": d_mm or 40.0,
                "dimension_provenance": prov,
                "title": "Extruded Profile",
            }
        )
        return spec, prov, f"Prepared extruded profile ({spec['width_mm']:.1f} × {spec['depth_mm']:.1f} mm)."

    shape_kind = (
        "cylinder"
        if any(k in blob for k in ("cylinder", "round", "disc", "puck"))
        else ("box" if "solid" in blob or "block" in blob else "tray")
    )
    spec = designer.normalize_spec(
        {
            "domain": "custom",
            "kind": "custom",
            "units": units,
            "shape_kind": shape_kind,
            "width_mm": w_mm or 92.0,
            "depth_mm": d_mm or 62.0,
            "height_mm": h_mm or 27.0,
            "dimension_provenance": prov,
            "title": f"Custom {shape_kind.title()}",
        }
    )
    return spec, prov, f"Prepared custom {shape_kind} ({spec['width_mm']:.1f} × {spec['depth_mm']:.1f} × {spec['height_mm']:.1f} mm)."


def _offline_build_plan(
    blob: str,
    lines: list[str],
    calibration: dict | None,
    img_w: int,
    img_h: int,
) -> tuple[dict, dict[str, dict], str]:
    prov: dict[str, dict] = {}
    units = "mm" if "mm" in blob or "meter" in blob else "in"
    w_mm, d_mm = 7315.2, 5486.4
    parsed = parse_wxdxh([*lines, blob], default_units="ft", allow_by=True)
    if parsed is not None:
        w_mm, d_mm, _v3, matched = parsed
        prov["width_mm"] = {"provenance": "measured", "evidence": f"Plan callout: {matched}"}
        prov["depth_mm"] = {"provenance": "measured", "evidence": f"Plan callout: {matched}"}
    if not prov and calibration:
        w_mm = max(2000.0, calibration["mm_per_px"] * img_w * 0.8)
        d_mm = max(2000.0, calibration["mm_per_px"] * img_h * 0.8)
        ev = f"Calibrated from {calibration['span_mm']:g} mm span"
        prov["width_mm"] = {"provenance": "measured", "evidence": ev}
        prov["depth_mm"] = {"provenance": "measured", "evidence": ev}

    spec = designer.normalize_spec(
        {
            "domain": "plan",
            "kind": "plan",
            "units": units,
            "width_mm": w_mm,
            "depth_mm": d_mm,
            "dimension_provenance": prov,
            "title": "Floor Plan",
            "_rebuild_rect_walls": True,
        }
    )
    return spec, prov, f"Generated orthogonal floor plan ({w_mm / 304.8:.1f}' × {d_mm / 304.8:.1f}')."


def _offline_build_wood(
    prompt: str | None,
    filename: str,
    calibration: dict | None,
    img_w: int,
    img_h: int,
) -> tuple[dict, dict[str, dict], str]:
    hint = (prompt or "").strip() or f"Design {Path(filename).stem.replace('-', ' ').replace('_', ' ')}"
    # The reference can supply the object even when the text only names a dimension.
    # Don't give a filename or a furniture starter the status of a measured brief.
    res = designer.interpret_prompt(hint, designer.default_spec("wood"), allow_domain_switch=False, fresh=False)
    spec = res["spec"]
    prov = spec.pop("dimension_provenance", {})
    if not (prompt or "").strip():
        prov = {}
    if calibration and "width_mm" not in prov:
        # Two points set the scale of the reference, not the object's endpoints.
        prov["width_mm"] = {"provenance": "estimated", "evidence": "Assumed 80% of the calibrated image width"}
        spec["width_mm"] = max(300.0, round(calibration["mm_per_px"] * img_w * 0.8, 1))
    if prov:
        spec["dimension_provenance"] = prov
        spec = designer.normalize_spec(spec)
    return spec, prov, res["summary"]
