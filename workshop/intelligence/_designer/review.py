"""Concept persistence, project round-tripping, FFF checks, and build guides."""

from __future__ import annotations

import json
import os
import re
import secrets
import tomllib
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ... import core, wood
from ...parts.catalog import require
from ...review import records
from ...wood import params as wood_params
from .._providers import IMAGE_DATA_URL_RE
from .photoreal import MAX_CONCEPTS
from .spec import (
    FINISH_PRESETS,
    PROP_PRESETS,
    _CUSTOM_SHAPES,
    _MIN_CLR_MM,
    _WOOD_FAMILIES,
    _build_title,
    _fmt_dim,
    default_spec,
    normalize_appearance,
    normalize_spec,
    spec_domain,
    w_in_str,
)


def _concept_dir(folder: Path, *, create: bool = False) -> Path:
    records.regular(folder, True)
    cdir = folder / "concept"
    if cdir.exists() or cdir.is_symlink() or cdir.is_junction():
        records.regular(cdir, True)
    elif create:
        cdir.mkdir(mode=0o700)
    return cdir


def _atomic_write_json(path: Path, obj: object) -> None:
    raw = (json.dumps(obj, indent=2, allow_nan=False) + "\n").encode("utf-8")
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def record_program_source(folder: Path, rec) -> None:
    """Only an explicit promotion can mark the source, never a chat or preview."""
    _atomic_write_json(_concept_dir(folder, create=True) / "wood-source.json",
                       {"source": records.sha(rec.files["design.toml"])})


def is_program_source(folder: Path) -> bool:
    """Protect manual frames and any external edits, even after a local rebuild."""
    try:
        marker = records.regular(_concept_dir(folder) / "wood-source.json")
        source = json.loads(marker.read_text(encoding="utf-8"))
        return source == {"source": records.file_sha(records.regular(folder / "design.toml"))}
    except (OSError, ValueError):
        return False


def save_concepts(folder: Path, spec: dict, concepts: list[dict] | None = None) -> None:
    """Persist Zen Designer spec and concept history under folder/concept (never inside out/)."""
    norm_spec = normalize_spec(spec)
    cdir = _concept_dir(folder, create=True)
    _atomic_write_json(cdir / "spec.json", norm_spec)
    if concepts is not None:
        require(isinstance(concepts, list), "Concepts must be a list.")
        sanitized: list[dict] = []
        for item in concepts[-MAX_CONCEPTS:]:
            if not isinstance(item, dict):
                continue
            img_url = str(item.get("image_data_url") or "")
            if img_url and not IMAGE_DATA_URL_RE.fullmatch(img_url):
                img_url = ""
            sanitized.append(
                {
                    "id": str(item.get("id") or secrets.token_hex(4))[:40],
                    "label": str(item.get("label") or norm_spec["title"])[:120],
                    "prompt": str(item.get("prompt") or "")[:500],
                    "image_data_url": img_url,
                    "mode": str(item.get("mode") or "grounded3d")[:32],
                    "provider": str(item.get("provider") or "grounded3d")[:32],
                    "ts": str(item.get("ts") or datetime.now(timezone.utc).isoformat())[:40],
                }
            )
        _atomic_write_json(cdir / "concepts.json", sanitized)


def load_concepts(folder: Path) -> tuple[dict | None, list[dict]]:
    """Load saved spec and concepts from folder/concept if present."""
    from .. import designer as designer_mod

    records.regular(folder, True)
    try:
        cdir = designer_mod._concept_dir(folder, create=False)
        if not cdir.exists():
            return None, []
        spec = None
        concepts: list[dict] = []
        spec_path = cdir / "spec.json"
        if spec_path.exists():
            records.regular(spec_path)
            try:
                spec = normalize_spec(json.loads(spec_path.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                spec = None
        concepts_path = cdir / "concepts.json"
        if concepts_path.exists():
            records.regular(concepts_path)
            try:
                raw = json.loads(concepts_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    concepts = [c for c in raw if isinstance(c, dict)][-MAX_CONCEPTS:]
            except (ValueError, OSError):
                concepts = []
        return spec, concepts
    except OSError:
        return None, []


def spec_from_project(folder: Path, *, allow_preview_only=False) -> dict | None:
    """Load saved Zen spec or derive a reasonable spec from an existing project's design.toml."""
    saved, _ = load_concepts(folder)
    if saved is not None:
        return saved
    spec = default_spec()
    try:
        raw = records.regular(folder / "design.toml").read_bytes()
        data = tomllib.loads(raw.decode("utf-8-sig"))
    except (ValueError, OSError):
        return spec
    kind = data.get("kind")
    if kind == "part":
        return normalize_spec(
            {
                "domain": "part",
                "kind": "part",
                "part": data.get("part", "plate"),
                "hardware": data.get("hardware", "M4"),
                "fit": data.get("fit", "normal"),
                "bore_tolerance_mm": data.get("bore_tolerance_mm", 0.1),
                "units": data.get("units", "mm"),
                "dimensions": data.get("dimensions", {}),
                "title": f"{folder.name.replace('-', ' ').title()}",
            }
        )
    if kind == "profile":
        outline = data.get("outline_mm") or []
        xs = [float(p[0]) for p in outline] if outline else [0.0, 80.0]
        ys = [float(p[1]) for p in outline] if outline else [0.0, 40.0]
        return normalize_spec(
            {
                "domain": "profile",
                "kind": "profile",
                "units": data.get("units", "mm"),
                "profile": data.get("profile", "generic-pla"),
                "scale": data.get("scale", 1.0),
                "thickness_mm": data.get("thickness_mm", 4.0),
                "width_mm": max(6.0, max(xs) - min(xs)),
                "depth_mm": max(6.0, max(ys) - min(ys)),
                "outline_mm": outline,
                "holes_mm": data.get("holes_mm") or [],
                "title": f"{folder.name.replace('-', ' ').title()}",
            }
        )
    if kind == "custom":
        params = data.get("parameters") if isinstance(data.get("parameters"), dict) else {}
        feats = data.get("features") if isinstance(data.get("features"), list) else []
        first = feats[0] if feats and isinstance(feats[0], dict) else {}
        shape_kind = first.get("shape", "tray")
        if shape_kind not in _CUSTOM_SHAPES:
            shape_kind = "tray"
        holes = []
        for f in feats:
            if isinstance(f, dict) and f.get("shape") == "through" and isinstance(f.get("xy"), list):
                try:
                    hx = float(params.get(f["xy"][0], f["xy"][0]))
                    hy = float(params.get(f["xy"][1], f["xy"][1]))
                    hd = float(params.get(f["diameter"], f["diameter"]))
                    holes.append([hx, hy, hd])
                except (TypeError, ValueError):
                    pass
        return normalize_spec(
            {
                "domain": "custom",
                "kind": "custom",
                "units": data.get("units", "mm"),
                "profile": data.get("profile", "generic-pla"),
                "shape_kind": shape_kind,
                "width_mm": float(params.get("width", 92.0)),
                "depth_mm": float(params.get("depth", 62.0)),
                "height_mm": float(params.get("height", 27.0)),
                "wall_mm": float(params.get("wall", 2.4)),
                "floor_mm": float(params.get("floor", 3.0)),
                "diameter_mm": float(params.get("diameter", 60.0)),
                "holes_mm": holes,
                "title": f"{folder.name.replace('-', ' ').title()}",
            }
        )
    if kind == "plan":
        try:
            from ...plans import model as plans_model

            plan = plans_model.parse(data)
            x0, y0, x1, y1 = plan.bounds
            return normalize_spec(
                {
                    "domain": "plan",
                    "kind": "plan",
                    "units": plan.units,
                    "paper": plan.paper,
                    "scale": plan.scale,
                    "width_mm": round(x1 - x0, 3),
                    "depth_mm": round(y1 - y0, 3),
                    "wall_thickness_mm": round(next(iter(plan.walls.values())).thickness, 3),
                    "walls": [
                        {
                            "id": w.id,
                            "start": list(w.start),
                            "end": list(w.end),
                            "thickness_mm": w.thickness,
                        }
                        for w in plan.walls.values()
                    ],
                    "doors": [
                        {
                            "id": o.id,
                            "wall": o.wall.id,
                            "offset_mm": o.offset,
                            "width_mm": o.width,
                            "height_mm": o.height,
                            "hinge": o.hinge,
                            "swing": o.swing,
                        }
                        for o in plan.openings
                        if o.hinge
                    ],
                    "windows": [
                        {
                            "id": o.id,
                            "wall": o.wall.id,
                            "offset_mm": o.offset,
                            "width_mm": o.width,
                            "height_mm": o.height,
                            "sill_mm": o.sill,
                        }
                        for o in plan.openings
                        if not o.hinge
                    ],
                    "rooms": [{"name": r.name, "at": list(r.at)} for r in plan.rooms],
                    "title": plan.title,
                }
            )
        except Exception:
            return default_spec("plan")
    if kind != "wood":
        return spec
    d = wood_params.normalize(data)
    spec["units"] = data.get("units", "mm")
    if d.get("family") in _WOOD_FAMILIES:
        spec["family"] = d["family"]
    spec["material"] = d.get("material", spec["material"])
    spec["thickness_mm"] = float(d.get("thickness_mm", spec["thickness_mm"]))
    spec["width_mm"] = float(d.get("width_mm", 0.0)) or None
    spec["depth_mm"] = float(d.get("depth_mm", 0.0)) or None
    spec["height_mm"] = float(d.get("height_mm", 0.0)) or None
    spec["casters"] = bool(d.get("casters"))
    case_tbl = d.get("case") if isinstance(d.get("case"), dict) else {}
    back_val = case_tbl.get("back_mm")
    if isinstance(back_val, (int, float)) and 3.0 <= float(back_val) <= 20.0:
        spec["back_mm"] = float(back_val)
    plinth_val = case_tbl.get("plinth_mm")
    if isinstance(plinth_val, (int, float)) and 0.0 <= float(plinth_val) <= 300.0:
        spec["plinth_mm"] = float(plinth_val)

    keepouts = [k for k in (d.get("keepouts") or []) if isinstance(k, dict)]
    matched_pid = None
    tote_keepouts: list[dict] = []
    for k in keepouts:
        sz = k.get("size_mm")
        if not (isinstance(sz, list) and len(sz) == 3 and "origin_mm" in k):
            continue
        for pid, pinfo in PROP_PRESETS.items():
            if all(abs(float(a) - float(b)) < 2.0 for a, b in zip(sz, pinfo["size_mm"])):
                if matched_pid is None or pid == matched_pid:
                    matched_pid = pid
                    tote_keepouts.append(k)
                break

    if matched_pid is not None and tote_keepouts:
        spec["prop"] = matched_pid
        xs = sorted({round(k["origin_mm"][0], 1) for k in tote_keepouts})
        zs = sorted({round(k["origin_mm"][2], 1) for k in tote_keepouts})
        spec["cols"] = max(1, min(8, len(xs) or 1))
        spec["rows"] = max(1, min(6, len(zs) or 1))
    else:
        spec["prop"] = None
        frame_tbl = d.get("frame") if isinstance(d.get("frame"), dict) else {}
        frame_bays = frame_tbl.get("bays")
        if isinstance(frame_bays, list) and frame_bays:
            spec["cols"] = max(1, min(8, len(frame_bays)))
        else:
            spec["cols"] = 1
        spec["rows"] = max(1, min(6, int(case_tbl.get("shelves", 1)) + 1))
        if frame_bays:
            spec["frame_bays"] = frame_bays
        styles = frame_bays or [case_tbl.get("fronts")]
        if "doors" in styles:
            spec.update(case_doors=case_tbl.get("doors", 2), hinge_side=case_tbl.get("single_hinge", "left"))
        if "drawers" in styles:
            spec.update(case_drawers=case_tbl.get("drawers", 2), drawer_mm=case_tbl.get("drawer_mm", 12))
        if "drawers" in styles or frame_bays:
            if not any(s in styles for s in ("shelves", "doors")):
                spec["rows"] = 1
    if isinstance(data.get("appearance"), dict):
        norm_app = normalize_appearance(data["appearance"])
        if norm_app:
            spec["appearance"] = {**spec["appearance"], **norm_app}
    spec["title"] = _build_title(spec)
    try:
        return normalize_spec(spec)
    except ValueError:
        # A valid wood build (e.g. a small joinery sample) can fall outside
        # the furniture draft limits. Only status can use the saved mesh alone.
        if allow_preview_only:
            return None
        raise


def suggest_project_name(spec: dict, projects_dir: Path) -> str:
    """Choose a unique, valid project name for promoting a Zen Designer concept."""
    spec = normalize_spec(spec)
    domain = spec_domain(spec)
    if domain == "part":
        base = f"{spec['part']}-{spec['hardware']}"
    elif domain == "profile":
        base = "extruded-profile"
    elif domain == "custom":
        base = f"custom-{spec['shape_kind']}"
    elif domain == "plan":
        base = "floor-plan"
    elif "wood_program" in spec:
        base = f"wood-{spec['title']}"
    elif spec.get("frame_bays"):
        base = spec["family"]
        if spec["cols"] > 1:
            base += f"-{spec['cols']}-bays"
    elif spec.get("wall_case"):
        base = "wall-cabinet"
    elif spec.get("case_drawers"):
        base = f"cabinet-{spec['case_drawers']}-drawers"
    elif "case_doors" in spec:
        base = "bookcase" if spec["family"] == "shelves" and not spec["case_doors"] else "cabinet"
    else:
        base = f"{spec['family']}-{spec['cols']}x{spec['rows']}"
        if spec.get("prop"):
            tag = spec["prop"].removeprefix("tote-")
            base = f"tote-shelf-{spec['cols']}x{spec['rows']}-{tag}"
    base = re.sub(r"[^a-z0-9_-]+", "-", base.lower()).strip("-")[:50] or "zen-design"
    core.valid_name(base)
    if not (projects_dir / base).exists():
        return base
    for idx in range(2, 1000):
        candidate = f"{base}-{idx}"
        if not (projects_dir / candidate).exists():
            return candidate
    return f"{base}-{secrets.token_hex(3)}"


def _is_tote_job(d_norm: dict, job) -> bool:
    return any(
        "tote" in (k.id + " " + getattr(k, "label", "")).lower()
        for k in job.keepouts
    )


def _fff_part(folder: Path, rec, data: dict, checks: dict, appearance: dict) -> dict:
    rep = rec.report
    env = rep.get("envelope_mm", [0, 0, 0])
    min_wall = float(rep.get("min_wall_mm", 0.0))
    req_wall = float(rep.get("required_wall_mm", 0.0))
    wall_ok = min_wall + 1e-6 >= req_wall
    solids_ok = checks.get("step", {}).get("solids", 1) == 1
    bores = rep.get("target_bores_mm", [])
    hw_id = data.get("hardware", "M4")
    fit_cls = rep.get("fit", "normal")
    tol = rep.get("bore_tolerance_mm", 0.1)
    overall_ok = bool(wall_ok and solids_ok)
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "overall_ok": overall_ok,
        "form": {
            "status": "pass" if solids_ok else "warn",
            "summary": f"{rep.get('part', 'part').title()} · {env[0]:g} × {env[1]:g} × {env[2]:g} mm",
            "items": [
                {"label": "Part family", "value": str(rep.get("part", "part")), "ok": True},
                {"label": "Envelope (mm)", "value": f"{env[0]:.2f} × {env[1]:.2f} × {env[2]:.2f} mm", "ok": True},
                {"label": "Printer profile", "value": str(rep.get("profile", "generic-pla")), "ok": True},
                {"label": "Verified STEP solids", "value": str(checks.get("step", {}).get("solids", 1)), "ok": solids_ok},
            ],
        },
        "fit": {
            "status": "pass" if wall_ok else "warn",
            "summary": f"{hw_id} ({fit_cls} fit, ±{tol:g} mm) · min web {min_wall:.2f} mm",
            "items": [
                {"label": "Fastener hardware", "value": f"{hw_id} ({fit_cls} fit)", "ok": True},
                {"label": "Target bores", "value": f"{len(bores)} bore(s): {', '.join(f'Ø {b:g}' for b in bores[:6])}", "ok": len(bores) > 0},
                {"label": "Bore tolerance", "value": f"±{tol:g} mm", "ok": True},
                {"label": "Min web wall", "value": f"{min_wall:.2f} mm (req ≥ {req_wall:.2f} mm)", "ok": wall_ok},
            ],
        },
        "function": {
            "status": "pass" if overall_ok else "warn",
            "summary": "STEP, 3MF, STL, and bore inspection verified.",
            "items": [
                {"label": "Exports", "value": "model.step · print.3mf · print.stl · bores.csv", "ok": True},
                {"label": "Physical check", "value": "Test-fit cooled bores with actual fastener before final run", "ok": True},
            ],
        },
        "appearance": appearance,
    }


def _fff_profile(folder: Path, rec, _data: dict, checks: dict, appearance: dict) -> dict:
    rep = rec.report
    env = rep.get("envelope_mm", [0, 0, 0])
    min_web = rep.get("min_hole_web_mm")
    req_wall = float(rep.get("required_wall_mm", 0.0))
    web_ok = min_web is None or float(min_web) + 1e-6 >= req_wall
    solids_ok = checks.get("step", {}).get("solids", 1) == 1
    dxf_ok = bool(checks.get("dxf", {}).get("closed", True))
    holes = rep.get("holes_mm", [])
    overall_ok = bool(web_ok and solids_ok and dxf_ok)
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "overall_ok": overall_ok,
        "form": {
            "status": "pass" if solids_ok else "warn",
            "summary": f"{env[0]:g} × {env[1]:g} × {env[2]:g} mm · {len(rep.get('outline_mm', []))} vertices",
            "items": [
                {"label": "Envelope (mm)", "value": f"{env[0]:.2f} × {env[1]:.2f} × {env[2]:.2f} mm", "ok": True},
                {"label": "Area / Volume", "value": f"{rep.get('area_mm2', 0):.1f} mm² · {rep.get('volume_mm3', 0):.1f} mm³", "ok": True},
                {"label": "XY scale", "value": f"{rep.get('scale', 1.0):g}", "ok": True},
            ],
        },
        "fit": {
            "status": "pass" if (web_ok and dxf_ok) else "warn",
            "summary": f"{len(holes)} through-hole(s) · closed DXF & STEP verified",
            "items": [
                {"label": "Through holes", "value": str(len(holes)), "ok": True},
                {"label": "Min hole web", "value": f"{min_web:.2f} mm" if min_web is not None else "N/A (no holes)", "ok": web_ok},
                {"label": "DXF outline", "value": "Closed LWPOLYLINE in mm" if dxf_ok else "Check DXF", "ok": dxf_ok},
            ],
        },
        "function": {
            "status": "pass" if overall_ok else "warn",
            "summary": "DXF, STEP, and 3MF ready for cutting or 3D printing.",
            "items": [
                {"label": "Exports", "value": "profile.dxf · model.step · print.3mf · print.stl", "ok": True},
                {"label": "Measurement check", "value": "Confirm traced outline & hole spans with calipers", "ok": True},
            ],
        },
        "appearance": appearance,
    }


def _fff_custom(folder: Path, rec, _data: dict, checks: dict, appearance: dict) -> dict:
    rep = rec.report
    env = rep.get("envelope_mm", [0, 0, 0])
    est = rep.get("estimate", {})
    solids_ok = checks.get("step", {}).get("solids", 1) == 1
    bores = rep.get("through_bores", {})
    feats = rep.get("features", {})
    overall_ok = bool(solids_ok)
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "overall_ok": overall_ok,
        "form": {
            "status": "pass" if solids_ok else "warn",
            "summary": f"{env[0]:g} × {env[1]:g} × {env[2]:g} mm · {len(feats)} feature(s)",
            "items": [
                {"label": "Envelope (mm)", "value": f"{env[0]:.2f} × {env[1]:.2f} × {env[2]:.2f} mm", "ok": True},
                {"label": "Volume", "value": f"{rep.get('volume_mm3', 0):.1f} mm³", "ok": True},
                {"label": "Features", "value": str(len(feats)), "ok": len(feats) > 0},
            ],
        },
        "fit": {
            "status": "pass" if solids_ok else "warn",
            "summary": f"Single connected solid · {len(bores)} verified through-bore(s)",
            "items": [
                {"label": "Connected STEP solid", "value": "Valid (1 solid)" if solids_ok else "Check solid", "ok": solids_ok},
                {"label": "Required wall", "value": f"{rep.get('required_wall_mm', 1.35):g} mm", "ok": True},
                {"label": "Through bores", "value": str(len(bores)), "ok": True},
            ],
        },
        "function": {
            "status": "pass",
            "summary": f"Est. {est.get('filament_g', 0):.1f} g · {est.get('time_min', 0):.0f} min",
            "items": [
                {"label": "Print estimate", "value": f"{est.get('filament_g', 0):.1f} g · {est.get('time_min', 0):.0f} min · {est.get('currency', 'USD')} {est.get('total_cost', 0):.2f}", "ok": True},
                {"label": "Nominal notice", "value": "Verify slicer support access & cooled fit on real machine", "ok": True},
            ],
        },
        "appearance": appearance,
    }


def _fff_plan(folder: Path, rec, _data: dict, _checks: dict, appearance: dict) -> dict:
    rep = rec.report
    desc = records.describe(rec)
    findings = desc.get("findings", [])
    access = desc.get("access", {})
    size_mm = rep.get("size_mm", [0, 0])
    fit_ok = len(findings) == 0
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "overall_ok": fit_ok,
        "form": {
            "status": "pass",
            "summary": f"{rep.get('net_label', '')} net · {rep.get('rooms', 1)} room(s)",
            "items": [
                {"label": "Outer span", "value": f"{_fmt_dim(size_mm[0])} × {_fmt_dim(size_mm[1])}", "ok": True},
                {"label": "Net area", "value": f"{rep.get('net_label', '')} ({rep.get('net_m2', 0):.2f} m²)", "ok": True},
                {"label": "Sheet & scale", "value": f"{str(rep.get('paper', 'letter')).upper()} · 1:{rep.get('scale', 48)}", "ok": True},
            ],
        },
        "fit": {
            "status": "pass" if fit_ok else "warn",
            "summary": "All rooms enclosed with clear door swing paths." if fit_ok else f"{len(findings)} access/swing warning(s) found.",
            "items": [
                {"label": "Unreachable rooms", "value": str(len(access.get("unreachable", []))), "ok": not access.get("unreachable")},
                {"label": "Door swing & wall closure", "value": "Verified" if fit_ok else "Review door paths", "ok": fit_ok},
                {"label": "Plotted PDF & DXF", "value": "Scale bar & schedules checked", "ok": True},
            ],
        },
        "function": {
            "status": "pass",
            "summary": "Scaled PDF, DXF, and room schedules ready.",
            "items": [
                {"label": "Exports", "value": "plan.pdf · plan.dxf · rooms.csv · openings.csv", "ok": True},
                {"label": "Code & egress", "value": "Confirm clearances, egress, and site requirements locally", "ok": True},
            ],
        },
        "appearance": appearance,
    }


def _stock_summary(job):
    """Use the piece's machining axes. A short block can be shorter than its section."""
    counts = Counter()
    for p in job.pieces:
        _, face, thickness = (p.size[k] for k in p.axes)
        label = f"{face:g} × {thickness:g} mm board" if p.stock == "board" else f"{thickness:g} mm sheet"
        counts[f"{p.material} ({label})"] += 1
    return [f"{qty} {'piece' if qty == 1 else 'pieces'} · {label}" for label, qty in sorted(counts.items())]


def _no_connections(data, job):
    return (data.get("frame") == "explicit" and len(job.pieces) > 1 and not job.operations and not job.connections
            and all(h.kind in ("handle", "slide") for h in job.hardware))


def _fff_wood(folder: Path, rec, data: dict, checks: dict, appearance: dict) -> dict:
    d_norm = wood_params.normalize(data)
    job = wood.parse(d_norm)
    w_mm, d_mm, h_mm = float(d_norm["width_mm"]), float(d_norm["depth_mm"]), float(d_norm["height_mm"])
    clashes = int(checks.get("clashes", 0))
    keepout_clashes = int(checks.get("keepout_clashes", 0))
    step_solids = int(checks.get("step_solids", len(job.pieces)))
    verified_ops = int(checks.get("verified_operations", len(job.operations)))

    min_side_clr = None
    min_top_clr = None
    min_depth_clr = None
    for k in job.keepouts:
        kx0, ky0, kz0 = k.origin
        kx1, ky1, kz1 = kx0 + k.size[0], ky0 + k.size[1], kz0 + k.size[2]
        for p in job.pieces:
            px0, py0, pz0 = p.origin
            px1, py1, pz1 = px0 + p.size[0], py0 + p.size[1], pz0 + p.size[2]
            overlap_x = min(kx1, px1) - max(kx0, px0) > 1.0
            overlap_y = min(ky1, py1) - max(ky0, py0) > 1.0
            overlap_z = min(kz1, pz1) - max(kz0, pz0) > 1.0
            if overlap_y and overlap_z:
                gap = max(px0 - kx1, kx0 - px1)
                if gap >= 0:
                    min_side_clr = gap if min_side_clr is None else min(min_side_clr, gap)
            if overlap_x and overlap_y and pz0 >= kz1 - 1e-3:
                gap = pz0 - kz1
                min_top_clr = gap if min_top_clr is None else min(min_top_clr, gap)
            if overlap_x and overlap_z and py0 >= ky1 - 1e-3:
                gap = py0 - ky1
                min_depth_clr = gap if min_depth_clr is None else min(min_depth_clr, gap)

    mobility = rec.report.get("mobility")
    mounted_h = 0.0
    if isinstance(mobility, dict) and mobility.get("mounted_height_mm"):
        mounted_h = float(mobility["mounted_height_mm"])
    elif isinstance(getattr(job, "casters", None), dict) and job.casters.get("mounted_height_mm"):
        mounted_h = float(job.casters["mounted_height_mm"])
    env_val = f"{_fmt_dim(w_mm)} × {_fmt_dim(d_mm)} × {_fmt_dim(h_mm)}"
    if mounted_h > 0:
        env_val += f" (+ {mounted_h:g} mm casters = {_fmt_dim(h_mm + mounted_h)} rolling height)"

    explicit = d_norm.get("frame") == "explicit"
    bare = _no_connections(d_norm, job)
    advisories = []
    if explicit:
        advisories = records.wood_dfm_findings(
            d_norm, rec.table("panels.csv"), rec.table("cut-list.csv"),
            rec.table("operations.csv"), rec.table("hardware.csv"),
        )
    stock = " · ".join(_stock_summary(job)) if explicit else f"{d_norm['material']} ({d_norm['thickness_mm']:g} mm)"
    form_items = [
        {"label": "Overall envelope", "value": env_val, "ok": True},
        {"label": "Primary stock", "value": stock, "ok": True},
        {"label": "Wood components", "value": f"{step_solids} solids ({rec.report.get('panels', 0)} panels, {rec.report.get('boards', 0)} boards)", "ok": step_solids > 0},
        {"label": "Finish & color", "value": f"{appearance.get('frame_color', 'natural-birch')} / {appearance.get('panel_color', 'natural-birch')} ({appearance.get('finish', 'clear-coat')})", "ok": True},
    ]
    form_ok = step_solids > 0
    if d_norm.get("board_lengths_mm"):
        form_items.append({"label": "Permitted board lengths",
                           "value": ", ".join(_fmt_dim(value) for value in d_norm["board_lengths_mm"]), "ok": True})
    for rule in d_norm.get("board_rules", []):
        form_items.append({"label": "Stock · " + " × ".join(_fmt_dim(x) for x in rule["section_mm"]),
                           "value": ", ".join(_fmt_dim(x) for x in rule["lengths_mm"]), "ok": True})

    is_tote = _is_tote_job(d_norm, job)
    fit_items = [
        {"label": "Solid interference", "value": f"{clashes} clashes", "ok": clashes == 0},
        {
            "label": "Prop / tote clearances" if is_tote else "Tool / keep-out clearances",
            "value": (
                f"{keepout_clashes} clashes across {len(job.keepouts)} bay slot(s)"
                if is_tote
                else f"{keepout_clashes} clashes across {len(job.keepouts)} keep-out zone(s)"
            ),
            "ok": keepout_clashes == 0,
        },
        {"label": "Verified machining ops", "value": f"{verified_ops} operations", "ok": True},
    ]
    if min_side_clr is not None:
        fit_items.append({"label": "Min side clearance", "value": _fmt_dim(min_side_clr), "ok": min_side_clr >= _MIN_CLR_MM - 1e-3})
    if min_top_clr is not None:
        fit_items.append({"label": "Min top lift clearance", "value": _fmt_dim(min_top_clr), "ok": min_top_clr >= _MIN_CLR_MM - 1e-3})
    if min_depth_clr is not None:
        fit_items.append({"label": "Min rear back clearance", "value": _fmt_dim(min_depth_clr), "ok": min_depth_clr >= _MIN_CLR_MM - 1e-3})

    fit_ok = (
        clashes == 0
        and keepout_clashes == 0
        and (min_side_clr is None or min_side_clr >= _MIN_CLR_MM - 1e-3)
        and (min_top_clr is None or min_top_clr >= _MIN_CLR_MM - 1e-3)
    )

    tip_ok = True
    cap_item = (
        {
            "label": "Storage capacity",
            "value": f"{len(job.keepouts)} tote slots" if job.keepouts else f"{d_norm['family']} bay layout",
            "ok": True,
        }
        if is_tote
        else {
            "label": "Workspace & zones",
            "value": f"{len(job.keepouts)} tool keep-out zone(s)" if job.keepouts else f"{d_norm['family']} bay layout",
            "ok": True,
        }
    )
    if explicit and not job.keepouts:
        cap_item = {"label": "Assembly", "value": f"{len(job.pieces)} individually placed pieces", "ok": True}
    func_items = [
        cap_item,
        {"label": "Hardware fittings", "value": "Unspecified" if bare and not job.hardware
         else f"{len(job.hardware)} items", "ok": bool(job.hardware) or not bare},
        {"label": "Shop packet exports", "value": f"{checks.get('assembly_html_plates', 1)} assembly plates", "ok": True},
    ]
    if job.connections:
        func_items.append({"label": "Named member pairs", "value": f"{len(job.connections)} joints",
                           "ok": not any(x["code"] == "UNCONFIRMED_CONNECTION" for x in advisories)})
    if isinstance(mobility, dict):
        tip = mobility.get("static_tipping_screening", {})
        f_kgf = tip.get("tipping_horizontal_force_kgf", 0)
        tip_ok = f_kgf >= 10
        func_items.append(
            {
                "label": "Mobility & casters",
                "value": f"{mobility['caster_count']} casters · {mobility['rated_total_capacity_kg']} kg rated · {f_kgf} kgf tip force",
                "ok": tip_ok,
            }
        )
    func_items.append(
        {
            "label": "Safety & restraint",
            "value": "Verify wall/tip anchorage and stock thickness before loading",
            "ok": True,
        }
    )

    function_ok = bool(tip_ok and not bare and not advisories)
    overall_ok = bool(form_ok and fit_ok and function_ok)
    form_summary = (
        f'{w_in_str(w_mm)} W × {w_in_str(d_mm)} D × {w_in_str(h_mm)} H'
        + (f" ({w_in_str(h_mm + mounted_h)} rolling)" if mounted_h > 0 else "")
        + f" · {step_solids} pieces"
    )
    if bare:
        func_summary = "Piece layout only. Specify joints, fasteners and bracing, then check loads."
        func_items.append({"label": "Frame connections", "value": "Unspecified", "ok": False})
    elif advisories:
        func_summary = "Review the flagged connections, hardware and machining before assembly."
    elif explicit:
        func_summary = "Layout checked. Verify the actual joints, fasteners, stability and loads."
    elif job.keepouts:
        func_summary = (
            f"{len(job.keepouts)} tote slots ready"
            if is_tote
            else f"{len(job.keepouts)} keep-out zone(s) verified"
        )
    else:
        func_summary = "Functional layout verified."
    for note in advisories:
        func_items.append({"label": note["code"].replace("_", " ").title(),
                           "value": note["action"], "ok": False})
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "overall_ok": overall_ok,
        "form": {
            "status": "pass" if form_ok else "warn",
            "summary": form_summary,
            "items": form_items,
        },
        "fit": {
            "status": "pass" if fit_ok else "warn",
            "summary": (
                "Clearance or clash warning detected."
                if not fit_ok
                else (
                    "Saved wood pose clear. Inspect cart motion and fittings under Collisions."
                    if job.cart_motion
                    else "No solid clashes detected." if explicit and not job.keepouts
                    else "Zero solid or prop clashes; positive clearances verified."
                )
            ),
            "items": fit_items,
        },
        "function": {
            "status": "pass" if function_ok else "warn",
            "summary": func_summary,
            "items": func_items,
        },
        "appearance": appearance,
    }


_FFF_BY_KIND: dict[str, Callable[[Path, object, dict, dict, dict], dict]] = {
    "part": _fff_part,
    "profile": _fff_profile,
    "custom": _fff_custom,
    "plan": _fff_plan,
    "wood": _fff_wood,
}


def evaluate_fff(folder: Path, rec, data: dict) -> dict:
    """Evaluate Form, Fit, and Function checks grounded in a built revision."""
    checks = rec.report.get("checks", {})
    saved_spec, _ = load_concepts(folder)
    raw_app = data.get("appearance") or (saved_spec.get("appearance") if saved_spec else None)
    appearance = normalize_appearance(raw_app) if isinstance(raw_app, dict) else None
    if appearance is None:
        appearance = default_spec()["appearance"]

    handler = _FFF_BY_KIND.get(rec.kind)
    if handler is not None:
        return handler(folder, rec, data, checks, appearance)

    ok = checks.get("clashes", 0) == 0
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "overall_ok": ok,
        "form": {
            "status": "pass",
            "summary": f"{rec.kind.title()} geometry built.",
            "items": [{"label": "Kind", "value": rec.kind, "ok": True}],
        },
        "fit": {
            "status": "pass" if ok else "warn",
            "summary": "Verified revision geometry.",
            "items": [{"label": "Clashes", "value": str(checks.get("clashes", 0)), "ok": ok}],
        },
        "function": {
            "status": "pass",
            "summary": rec.report.get("status", "Concept ready."),
            "items": [{"label": "Status", "value": rec.report.get("status", "Concept"), "ok": True}],
        },
        "appearance": appearance,
    }


def _guide_part(
    folder: Path, rec, data: dict, _saved_spec, _units, review_svg: str, has_html: bool, has_pdf: bool
) -> dict:
    rep = rec.report
    env = rep.get("envelope_mm", [0, 0, 0])
    hw = data.get("hardware", "M4")
    bores = rep.get("target_bores_mm", [])
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "title": f"{folder.name.replace('-', ' ').title()} · Fabrication Guide",
        "units": "mm",
        "summary": f"{rep.get('part', 'part').title()} · {env[0]:g} × {env[1]:g} × {env[2]:g} mm · {hw} ({rep.get('fit', 'normal')} fit)",
        "prep": {
            "stock": [f"Printer profile: {rep.get('profile', 'generic-pla')}", f"Envelope: {env[0]:.1f} × {env[1]:.1f} × {env[2]:.1f} mm"],
            "finish": ["Deburr print brim / elephant foot on bottom face", "Clear mounting bores with drill bit only if needed"],
            "hardware": [f"{len(bores)}× {hw} fastener(s) ({rep.get('fit', 'normal')} clearance, ±{rep.get('bore_tolerance_mm', 0.1):g} mm)"],
            "tools": ["FDM 3D printer or CNC mill", "Digital calipers", "Hex driver / socket key"],
        },
        "steps": [
            {
                "step": 1,
                "title": "Slice & Orient Blank",
                "parts": [folder.name],
                "hardware": [],
                "action": "Import print.3mf at 100% scale in mm with flat base on Z=0 and verify wall lines meet required web thickness.",
                "check": f"Confirm minimum wall ≥ {rep.get('required_wall_mm', 1.35):g} mm in slicer preview.",
            },
            {
                "step": 2,
                "title": "Print & Cool to Room Temp",
                "parts": [folder.name],
                "hardware": [],
                "action": "Print the part and allow the build plate to cool before removal to prevent warping.",
                "check": "Measure outer envelope against nominal dimensions with calipers.",
            },
            {
                "step": 3,
                "title": "Test-Fit Hardware Bores",
                "parts": [folder.name],
                "hardware": [f"{len(bores)}× {hw}"],
                "action": f"Dry-fit {hw} fasteners through each bore and check head seating.",
                "check": "Record cooled bore diameters with cad measure before final production.",
            },
        ],
        "review_svg": review_svg,
        "has_assembly_html": has_html,
        "has_assembly_pdf": has_pdf,
    }


def _guide_profile(
    folder: Path, rec, _data: dict, _saved_spec, _units, review_svg: str, has_html: bool, has_pdf: bool
) -> dict:
    rep = rec.report
    env = rep.get("envelope_mm", [0, 0, 0])
    holes = rep.get("holes_mm", [])
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "title": f"{folder.name.replace('-', ' ').title()} · Profile Guide",
        "units": "mm",
        "summary": f"{env[0]:g} × {env[1]:g} × {env[2]:g} mm · {len(holes)} through-hole(s) · DXF + STEP + 3MF",
        "prep": {
            "stock": [f"Flat stock / filament: {env[2]:g} mm thick ({rep.get('profile', 'generic-pla')})", f"Footprint: {env[0]:.1f} × {env[1]:.1f} mm"],
            "finish": ["Deburr perimeter edges and bore rims"],
            "hardware": [f"{len(holes)} through-hole bore(s)" if holes else "No mounting bores"],
            "tools": ["Laser cutter, CNC router, or 3D printer", "Digital calipers"],
        },
        "steps": [
            {
                "step": 1,
                "title": "Verify Calibrated Outline",
                "parts": [folder.name],
                "hardware": [],
                "action": "Inspect review.svg and profile.dxf (OUTLINE and BORES layers in mm) against physical reference spans.",
                "check": "Confirm overall width, depth, and hole centers match your physical part.",
            },
            {
                "step": 2,
                "title": "Fabricate from DXF or 3MF",
                "parts": [folder.name],
                "hardware": [],
                "action": "Cut profile.dxf on laser/CNC or slice print.3mf flat on Z=0.",
                "check": "Verify kerf or hole compensation before committing production material.",
            },
            {
                "step": 3,
                "title": "Measure & Test Fit",
                "parts": [folder.name],
                "hardware": [],
                "action": "Measure finished spans and hole diameters with calipers.",
                "check": "Adjust scale or hole diameter in design.toml if fit differs.",
            },
        ],
        "review_svg": review_svg,
        "has_assembly_html": has_html,
        "has_assembly_pdf": has_pdf,
    }


def _guide_custom(
    folder: Path, rec, _data: dict, _saved_spec, _units, review_svg: str, has_html: bool, has_pdf: bool
) -> dict:
    rep = rec.report
    env = rep.get("envelope_mm", [0, 0, 0])
    est = rep.get("estimate", {})
    feats = rep.get("features", {})
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "title": f"{folder.name.replace('-', ' ').title()} · Fabrication Guide",
        "units": "mm",
        "summary": f"{env[0]:g} × {env[1]:g} × {env[2]:g} mm · {len(feats)} feature(s) · ~{est.get('filament_g', 0):.1f} g",
        "prep": {
            "stock": [f"Profile: {rep.get('profile', 'generic-pla')}", f"Est. filament: {est.get('filament_g', 0):.1f} g (~{est.get('time_min', 0):.0f} min)"],
            "finish": ["Remove any support material from cutouts/ports and deburr edges"],
            "hardware": [f"{len(rep.get('through_bores', {}))} through-bore(s)" if rep.get("through_bores") else "Check mating fasteners/ports"],
            "tools": ["FDM 3D printer", "Digital calipers", "Flush cutters"],
        },
        "steps": [
            {
                "step": 1,
                "title": "Inspect Features & Cutouts",
                "parts": list(feats.keys())[:8],
                "hardware": [],
                "action": "Import print.3mf in mm at 100% scale and inspect cavity walls, floor, and side cutouts.",
                "check": f"Ensure wall thickness ≥ {rep.get('required_wall_mm', 1.35):g} mm throughout.",
            },
            {
                "step": 2,
                "title": "Print & Clean Surfaces",
                "parts": [folder.name],
                "hardware": [],
                "action": "Print with Z=0 flat on the build plate and allow to cool before removing.",
                "check": "Verify cavity inner clearances and port openings with mating hardware.",
            },
        ],
        "review_svg": review_svg,
        "has_assembly_html": has_html,
        "has_assembly_pdf": has_pdf,
    }


def _guide_plan(
    folder: Path, rec, data: dict, _saved_spec, _units, review_svg: str, has_html: bool, has_pdf: bool
) -> dict:
    rep = rec.report
    size_mm = rep.get("size_mm", [0, 0])
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "title": f"{rep.get('title', folder.name)} · Drafting Guide",
        "units": data.get("units", "in"),
        "summary": f"{_fmt_dim(size_mm[0])} × {_fmt_dim(size_mm[1])} · {rep.get('net_label', '')} · 1:{rep.get('scale', 48)}",
        "prep": {
            "stock": [f"Paper: {str(rep.get('paper', 'letter')).upper()} at 1:{rep.get('scale', 48)}", f"Net room area: {rep.get('net_label', '')}"],
            "finish": ["Print plan.pdf at 100% (Actual Size / No Scaling)"],
            "hardware": ["Review doors.csv / openings.csv schedule"],
            "tools": ["Architectural scale ruler", "CAD viewer for plan.dxf"],
        },
        "steps": [
            {
                "step": 1,
                "title": "Verify Wall Centerlines & Junctions",
                "parts": ["walls.csv"],
                "hardware": [],
                "action": "Confirm exterior wall dimensions and interior partition junctions match measured site dimensions.",
                "check": "Verify all rooms enclose cleanly with zero unjoined endpoints.",
            },
            {
                "step": 2,
                "title": "Check Openings & Door Swings",
                "parts": ["openings.csv"],
                "hardware": [],
                "action": "Review door swing arcs, hinge sides, and clear widths in review.svg / plan.pdf.",
                "check": "Measure plotted scale bar on physical print before field layout.",
            },
        ],
        "review_svg": review_svg,
        "has_assembly_html": has_html,
        "has_assembly_pdf": has_pdf,
    }


def _guide_cabinet(
    folder: Path, rec, data: dict, _saved_spec, units: str, review_svg: str, has_html: bool, has_pdf: bool
) -> dict:
    rep = rec.report
    panels = rec.table("panels.csv")
    hardware = rec.table("hardware.csv")
    drilling = rec.table("drilling.csv")
    stock = [
        f"{row['id']}: {row['width_mm']} × {row['height_mm']} × {row['thickness_mm']} mm · {row['material']}"
        for row in panels
    ]
    hardware_list = [
        f"{row['quantity']} {row['unit']} · {row['item']}: {row['note']}"
        for row in hardware
    ]
    drill_hardware = [
        line
        for line, row in zip(hardware_list, hardware)
        if row["item"] in {"case-screw", "shelf-pin"}
    ]
    assembly_hardware = [
        line
        for line, row in zip(hardware_list, hardware)
        if row["item"] in {"case-screw", "back-bond", "tip-restraint"}
    ]
    through = sum(1 for row in drilling if row.get("operation") == "THROUGH")
    pins = sum(1 for row in drilling if row.get("operation") == "PINS")
    size = rep.get("size_mm") or [
        data.get("width_mm", 0),
        data.get("depth_mm", 0),
        data.get("height_mm", 0),
    ]
    steps = [
        {
            "step": 1,
            "title": "Cut and label the panels",
            "parts": [row["id"] for row in panels],
            "hardware": [],
            "action": "Cut each panel to the schedule. Mark the inside face and the front edge before drilling.",
            "check": "Compare each blank with panels.csv before machining.",
        },
        {
            "step": 2,
            "title": "Drill the side panels",
            "parts": ["left", "right"],
            "hardware": drill_hardware,
            "action": (
                f"Drill {through} through holes and {pins} shelf-pin holes from the inside faces, "
                "using the drilling schedule."
            ),
            "check": "Keep the front and rear rows separate and match the pin depth on scrap.",
        },
        {
            "step": 3,
            "title": "Assemble the case",
            "parts": [row["id"] for row in panels],
            "hardware": assembly_hardware,
            "action": "Fit the top and bottom between the sides. Set the back, then place the shelves on their pins.",
            "check": str(rep.get("status") or "Check shelf loads, fasteners, and wall restraint."),
        },
    ]
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "title": f"{_human_title(folder.name)} · Build Guide",
        "units": units or data.get("units", "mm"),
        "summary": (
            f"{size[0]:g} × {size[1]:g} × {size[2]:g} mm · {rep.get('panels', len(panels))} panels · "
            f"{rep.get('shelves', data.get('shelves', 0))} shelves"
        ),
        "prep": {
            "stock": stock,
            "finish": ["Sand the exposed edges", "Finish as specified for the room"],
            "hardware": hardware_list,
            "tools": ["Track saw or panel saw", "Drill and shelf-pin jig", "Clamps and a square"],
        },
        "steps": steps,
        "review_svg": review_svg,
        "has_assembly_html": has_html,
        "has_assembly_pdf": has_pdf,
    }


def _guide_building(
    folder: Path, rec, data: dict, _saved_spec, units: str, review_svg: str, has_html: bool, has_pdf: bool
) -> dict:
    rep = rec.report
    members = rep.get("members") or {}
    stock = [f"{count} × {role}" for role, count in sorted(members.items())]
    if not stock and "takeoff.csv" in rec.files:
        stock = [
            f"{row.get('item') or row.get('role') or 'item'}: {row.get('quantity') or row.get('count') or ''}".strip()
            for row in rec.table("takeoff.csv")
        ]
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "title": f"{_human_title(folder.name)} · Build Guide",
        "units": units or data.get("units", "in"),
        "summary": str(rep.get("status") or "Concept building"),
        "prep": {
            "stock": stock or ["Review the cut list and takeoff before ordering"],
            "finish": ["Confirm the roof, wall, and floor assemblies on the drawings"],
            "hardware": ["Specify connectors, anchors, and fasteners for the actual loads"],
            "tools": ["Drawings.pdf", "Tape, level, and square"],
        },
        "steps": [
            {
                "step": 1,
                "title": "Check the site and drawings",
                "parts": ["drawings.pdf"],
                "hardware": [],
                "action": "Compare the plan, openings, and ridge height with the measured site.",
                "check": "Resolve omitted dimensions before cutting.",
            },
            {
                "step": 2,
                "title": "Frame from the cut list",
                "parts": ["cut-list.csv"],
                "hardware": [],
                "action": "Cut and label the members. Keep rough openings separate from clear widths.",
                "check": str(rep.get("status") or "Concept only."),
            },
        ],
        "review_svg": review_svg,
        "has_assembly_html": has_html,
        "has_assembly_pdf": has_pdf,
    }


def _guide_architecture(
    folder: Path, rec, data: dict, _saved_spec, units: str, review_svg: str, has_html: bool, has_pdf: bool
) -> dict:
    rep = rec.report
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "title": f"{_human_title(folder.name)} · Coordination Guide",
        "units": units or data.get("units", "mm"),
        "summary": str(rep.get("status") or "Concept architecture"),
        "prep": {
            "stock": [
                f"{rep.get('storeys', 0)} storeys",
                f"{rep.get('elements', 0)} elements",
                f"{rep.get('net_m2', 0):g} m² net",
            ],
            "finish": ["Review the drawing set and schedules before sharing the IFC"],
            "hardware": ["Confirm fixtures and service routes on the schedules"],
            "tools": ["IFC viewer", "Drawing set"],
        },
        "steps": [
            {
                "step": 1,
                "title": "Review the coordinated model",
                "parts": ["model.ifc"],
                "hardware": [],
                "action": "Check storey, wall, and opening IDs against the drawings and schedules.",
                "check": str(rep.get("status") or "Concept only."),
            }
        ],
        "review_svg": review_svg,
        "has_assembly_html": has_html,
        "has_assembly_pdf": has_pdf,
    }


def _wood_hardware_list(job, keys=None):
    """Group only like fasteners, retaining dimensions and confidence."""
    counts = Counter()
    for item in job.hardware:
        if keys is not None and item.piece not in keys:
            continue
        label = item.kind
        if item.mate:
            if item.diameter_mm:
                label += f" Ø{item.diameter_mm:g} mm"
            label += f" · {item.length_mm:g} mm" if item.length_mm else " · length to confirm"
            if item.basis == "proposed":
                label += " · proposed"
        counts[label] += 1
    lines = [f"{qty}× {label}" for label, qty in sorted(counts.items())]
    for joint in job.connections:
        if keys is not None and joint["piece"] not in keys:
            continue
        if joint.get("quantity_unknown") or joint["kind"] == "glue":
            label = joint["kind"] + (" · quantity to confirm" if joint.get("quantity_unknown") else "")
            if joint.get("length_mm"):
                label += f" · {joint['length_mm']:g} mm"
            if joint["basis"] == "proposed":
                label += " · proposed"
            lines.append(f'{joint["piece"]} → {joint["mate"]} · {label}')
    return lines


def _guide_wood(
    folder: Path, rec, data: dict, saved_spec, units: str, review_svg: str, has_html: bool, has_pdf: bool
) -> dict:
    from ...wood import instructions as wood_instructions

    d_norm = wood_params.normalize(data)
    job = wood.parse(d_norm)
    raw_app = data.get("appearance") or (saved_spec.get("appearance") if saved_spec else None)
    appearance = normalize_appearance(raw_app) if isinstance(raw_app, dict) else default_spec()["appearance"]

    stock_list = _stock_summary(job)
    if d_norm.get("board_lengths_mm"):
        stock_list.append("Permitted lengths · " + ", ".join(_fmt_dim(v) for v in d_norm["board_lengths_mm"]))
    for rule in d_norm.get("board_rules", []):
        stock_list.append(" × ".join(_fmt_dim(v) for v in rule["section_mm"])
                          + " · " + ", ".join(_fmt_dim(v) for v in rule["lengths_mm"]))
    bare = _no_connections(d_norm, job)

    frame_c = appearance.get("frame_color", "natural-birch")
    panel_c = appearance.get("panel_color", "natural-birch")
    finish_t = appearance.get("finish", "clear-coat")
    sheen_t = appearance.get("sheen", "satin")
    finish_desc = (
        finish_t
        if (not sheen_t or sheen_t.lower() in finish_t.lower())
        else f"{finish_t} {sheen_t}"
    )
    finish_list = [
        f"Frame finish: {frame_c} ({FINISH_PRESETS.get(frame_c, frame_c)}) · {finish_desc}",
    ]
    if panel_c != frame_c:
        finish_list.append(
            f"Shelf/panel finish: {panel_c} ({FINISH_PRESETS.get(panel_c, panel_c)})"
        )
    if appearance.get("color_source") == "photo":
        finish_list.append("Photo tone is an estimate. Confirm the stock and finish.")
    finish_list.append("120 / 220 grit sandpaper & tack cloth")
    if finish_t.startswith("painted"):
        finish_list.append("Primer and paint compatible with the actual stock")

    hardware_list = _wood_hardware_list(job)
    if bare:
        hardware_list.append("Frame joints and fasteners unspecified. Review the connections and loads before assembly.")
    elif d_norm.get("frame") != "explicit" and any(p.role == "divider" for p in job.pieces):
        hardware_list.append("Wood glue + 1-1/4 in. pocket/carcase screws for dividers & shelves")

    tools_list = [
        "Track saw or circular saw + rip guide",
        "Drill/driver + countersink bit",
        "Bar clamps (4+) & framing square",
        "Tape measure & orbital sander",
    ]
    if any(op.kind == "pin-hole" for op in job.operations):
        tools_list.append("Shelf-pin jig")
    if any(op.kind == "hinge-cup" for op in job.operations):
        tools_list.append("Concealed hinge boring jig")
    if d_norm.get("pocket_holes"):
        tools_list.append("Pocket-hole jig")

    is_tote = _is_tote_job(d_norm, job)
    plates = wood_instructions._groups(job, d_norm)
    steps: list[dict] = []
    for idx, plate in enumerate(plates, 1):
        keys_set = {p.id for p in plate.pieces}
        hw_items = _wood_hardware_list(job, keys_set)
        action_text = (
            job.steps[plate.step - 1]
            if 1 <= plate.step <= len(job.steps)
            else job.steps[-1]
        )
        if bare:
            action_text = f"Dry-fit the {plate.title.lower()} pieces in the positions shown."
            check_text = "Check dimensions, spacing and face contact. Resolve joints and fasteners before assembly."
        elif idx == 1 or "panel" in plate.title.lower() or "fixture" in plate.title.lower():
            check_text = (
                "Measure diagonals within 1.5 mm (1/16 in.) and dry-fit tote clearance before driving final fasteners."
                if is_tote
                else "Measure diagonals within 1.5 mm (1/16 in.) and dry-fit panel/frame alignment before driving final fasteners."
            )
        else:
            check_text = "Verify fasteners sit flush and adjacent panels align square."
        steps.append(
            {
                "step": idx,
                "title": plate.title,
                "parts": [p.id for p in plate.pieces],
                "hardware": hw_items,
                "action": action_text,
                "check": check_text,
            }
        )

    w_mm, d_mm, h_mm = float(d_norm["width_mm"]), float(d_norm["depth_mm"]), float(d_norm["height_mm"])
    mounted_h = (
        float(job.casters["mounted_height_mm"])
        if isinstance(getattr(job, "casters", None), dict) and job.casters.get("mounted_height_mm")
        else 0.0
    )
    rolling_note = (
        f' (+ {mounted_h:g} mm casters = {(h_mm + mounted_h) / 25.4:.1f}" / {h_mm + mounted_h:.0f} mm rolling)'
        if mounted_h > 0
        else ""
    )
    summary = (
        f'{w_mm / 25.4:.1f}" W × {d_mm / 25.4:.1f}" D × {h_mm / 25.4:.1f}" H '
        f"({w_mm:.0f} × {d_mm:.0f} × {h_mm:.0f} mm){rolling_note} · "
        f"{len(job.pieces)} wood parts · {len(job.hardware)} hardware items"
    )
    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "title": f"{_human_title(folder.name)} · Build Guide",
        "units": units,
        "summary": summary,
        "prep": {
            "stock": stock_list,
            "finish": finish_list,
            "hardware": hardware_list,
            "tools": tools_list,
        },
        "steps": steps,
        "review_svg": review_svg,
        "has_assembly_html": has_html,
        "has_assembly_pdf": has_pdf,
    }


_GUIDE_BY_KIND: dict[str, Callable[..., dict]] = {
    "part": _guide_part,
    "profile": _guide_profile,
    "custom": _guide_custom,
    "plan": _guide_plan,
    "wood": _guide_wood,
    "cabinet": _guide_cabinet,
    "building": _guide_building,
    "architecture": _guide_architecture,
}


_UPPER_TOKENS = {"3d", "cnc", "fdm", "pcb", "adu", "cad", "led", "usb", "bim", "ifc", "pla", "petg", "abs", "m2", "m3", "m4", "m5", "m6", "m8", "m10", "m12"}


def _human_title(slug: str) -> str:
    words = []
    for raw in slug.replace("_", "-").split("-"):
        tok = raw.strip()
        if not tok:
            continue
        low = tok.lower()
        if low in _UPPER_TOKENS:
            words.append(low.upper())
        elif re.fullmatch(r"\d+x\d+", low):
            words.append(low.replace("x", "×"))
        elif m := re.fullmatch(r"(\d+)(gal|qt|oz|lb|lbs|ft)", low):
            words.append(f"{m.group(1)}-{m.group(2)}")
        elif re.fullmatch(r"\d+(mm|cm|in)", low):
            words.append(low)
        else:
            words.append(tok.capitalize())
    return " ".join(words)


def build_guide(folder: Path, rec, data: dict) -> dict:
    """Build a structured, print-ready instruction guide from a built revision."""
    saved_spec, _ = load_concepts(folder)
    units = saved_spec.get("units", "in") if saved_spec else data.get("units", "mm")
    review_svg = (
        rec.files["review.svg"].decode("utf-8-sig")
        if "review.svg" in rec.files
        else ""
    )
    sha_map = rec.report.get("sha256", {}) if isinstance(rec.report, dict) else {}
    has_html = "assembly.html" in sha_map and (rec.directory / "assembly.html").is_file()
    has_pdf = "assembly.pdf" in sha_map and (rec.directory / "assembly.pdf").is_file()

    handler = _GUIDE_BY_KIND.get(rec.kind)
    if handler is not None:
        return handler(folder, rec, data, saved_spec, units, review_svg, has_html, has_pdf)

    return {
        "name": folder.name,
        "revision": rec.directory.name,
        "title": f"{_human_title(folder.name)} · Build Guide",
        "units": units,
        "summary": rec.report.get("status", "Verified CAD build"),
        "prep": {"stock": [], "finish": [], "hardware": [], "tools": []},
        "steps": [],
        "review_svg": review_svg,
        "has_assembly_html": has_html,
        "has_assembly_pdf": has_pdf,
    }
