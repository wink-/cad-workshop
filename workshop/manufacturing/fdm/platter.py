"""Deterministic multi-part FDM print-bed platter packer (strict lib3mf output)."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import fields
from datetime import UTC, datetime
from hashlib import sha256
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import lib3mf
import numpy as np

from ... import core, evidence
from ...exchange import unique_vertices
from ...parts.catalog import Profile, number, require, schema
from ...parts.inspection import triangles_3mf
from ...review import records
from . import evaluate, mesh

COLORS = ("#0F766E", "#1D4ED8", "#B45309", "#7C3AED", "#BE123C", "#0369A1")


def _load_oriented(folder: Path, cfg: dict):
    rec = records.read(folder)
    require(
        rec.kind in ("part", "profile", "custom"),
        f"FDM platter packing requires part, profile, or custom projects ({folder.name} is {rec.kind})",
    )
    record = json.loads((rec.directory / "checks.json").read_text(encoding="utf8"))
    schema(record.get("printer"), [f.name for f in fields(Profile)], "build printer")
    printer = Profile(**record["printer"])
    has_comp = (
        record.get("part") is not None
        or bool(record.get("holes_mm"))
        or bool(record.get("through_bores"))
    )
    compensated = has_comp and printer.hole_correction_mm != 0
    original = triangles_3mf(rec.directory / "print.3mf")
    flat = mesh.flat_bases(rec.directory / "model.step")
    rows = [
        evaluate(original, printer, cfg, key, compensated, key in flat)
        for key in mesh.AXES
    ]
    eligible = [r for r in rows if not r["exclusions"]]
    require(eligible, f"No stable flat orientation for {folder.name}")
    best = min(eligible, key=lambda r: r["score"])
    transformed, _, _, _ = mesh.place(original, mesh.AXES[best["orientation"]], printer)
    # Shift to local XY origin (0, 0) at Z = 0
    lo = transformed.min((0, 1))
    local = transformed - [lo[0], lo[1], lo[2]]
    span = local.max((0, 1))
    return {
        "name": folder.name,
        "kind": rec.kind,
        "revision": rec.directory.name,
        "profile": record["profile"],
        "printer": printer,
        "orientation": best["orientation"],
        "filament_g": best["filament_g"],
        "filament_m": best["filament_m"],
        "support_g": best["support_g"],
        "span_mm": [float(span[0]), float(span[1]), float(span[2])],
        "local_tris": local,
        "source_sha256": rec.identity()["source_sha256"],
    }


def _shelf_pack(items: list[dict], usable_w: float, usable_d: float, spacing: float, margin: float):
    """Simple deterministic shelf packer trying 0° and 90° Z-yaw, tallest-depth first."""
    order = sorted(
        items,
        key=lambda it: (-max(it["span_mm"][0], it["span_mm"][1]), -it["span_mm"][0] * it["span_mm"][1], it["name"]),
    )
    cur_x = margin
    cur_y = margin
    row_h = 0.0
    placed = []
    for it in order:
        w, d, h = it["span_mm"]
        candidates = [(w, d, False), (d, w, True)] if abs(w - d) > 1e-3 else [(w, d, False)]
        # Prefer orientation that fits the current row best (smallest height)
        candidates.sort(key=lambda c: (c[1], c[0]))
        chosen = None
        for cw, cd, rot90 in candidates:
            if cur_x + cw <= margin + usable_w + 1e-6 and cur_y + cd <= margin + usable_d + 1e-6:
                chosen = (cw, cd, rot90, cur_x, cur_y)
                break
        if chosen is None:
            cur_x = margin
            cur_y += row_h + spacing
            row_h = 0.0
            for cw, cd, rot90 in candidates:
                if cur_x + cw <= margin + usable_w + 1e-6 and cur_y + cd <= margin + usable_d + 1e-6:
                    chosen = (cw, cd, rot90, cur_x, cur_y)
                    break
        require(
            chosen is not None,
            f"Parts exceed usable {usable_w:g} × {usable_d:g} mm print bed at {spacing:g} mm spacing (failed on {it['name']})",
        )
        cw, cd, rot90, px, py = chosen
        tris = it["local_tris"]
        if rot90:
            rot = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
            tris = tris @ rot.T
            lo = tris.min((0, 1))
            tris = tris - [lo[0], lo[1], lo[2]]
        tris = tris + [px, py, 0.0]
        placed.append({
            **{k: v for k, v in it.items() if k != "local_tris"},
            "x_mm": round(px, 4),
            "y_mm": round(py, 4),
            "width_mm": round(cw, 4),
            "depth_mm": round(cd, 4),
            "height_mm": round(h, 4),
            "rotated_90": rot90,
            "tris": tris,
        })
        cur_x += cw + spacing
        row_h = max(row_h, cd)
    return placed


def _write_platter_3mf(path: Path, placed: list[dict]):
    resources = []
    build_items = []
    for idx, it in enumerate(placed, 1):
        points, ids = unique_vertices(it["tris"].reshape(-1, 3))
        verts = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in points.tolist())
        faces = "".join(
            f'<triangle v1="{i}" v2="{j}" v3="{k}"/>'
            for i, j, k in ids.reshape(-1, 3).tolist()
        )
        name = escape(it["name"], quote=True)
        resources.append(
            f'<object id="{idx}" name="{name}" type="model"><mesh>'
            f'<vertices>{verts}</vertices><triangles>{faces}</triangles></mesh></object>'
        )
        build_items.append(f'<item objectid="{idx}"/>')
    files = {
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'
        ),
        "_rels/.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
        ),
        "3D/3dmodel.model": (
            '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter" xml:lang="en-US">'
            f'<resources>{"".join(resources)}</resources><build>{"".join(build_items)}</build></model>'
        ),
    }
    with ZipFile(path, "w", allowZip64=False) as archive:
        for filename, body in files.items():
            archive.writestr(
                ZipInfo(filename),
                '<?xml version="1.0" encoding="utf-8"?>' + body,
                compress_type=ZIP_DEFLATED,
            )


def _verify_platter_3mf(path: Path, count: int):
    model = lib3mf.get_wrapper().CreateModel()
    reader = model.QueryReader("3mf")
    reader.SetStrictModeActive(True)
    reader.ReadFromFile(str(path))
    objects = model.GetMeshObjects()
    seen = 0
    while objects.MoveNext():
        obj = objects.GetCurrentMeshObject()
        require(obj.IsValid() and obj.IsManifoldAndOriented(), "Platter mesh is not manifold and oriented")
        seen += 1
    require(seen == count, f"Expected {count} objects in platter.3mf, found {seen}")


def _draw_preview(path: Path, placed: list[dict], printer: Profile, spacing: float):
    bx, by, _ = printer.build_mm
    m = printer.margin_mm
    scale = 2.6
    pad = 40.0
    sw = bx * scale + pad * 2
    part_lines = []
    legend = []
    for idx, it in enumerate(placed):
        col = COLORS[idx % len(COLORS)]
        rx = pad + it["x_mm"] * scale
        ry = pad + 40 + (by - it["y_mm"] - it["depth_mm"]) * scale
        rw = it["width_mm"] * scale
        rh = it["depth_mm"] * scale
        part_lines.append(
            f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" rx="3" fill="{col}" opacity="0.22" stroke="{col}" stroke-width="2"/>'
        )
        cx, cy = rx + rw / 2, ry + rh / 2
        sub = f'{it["orientation"]}{" 90°" if it["rotated_90"] else ""} · {it["filament_g"]:.1f} g'
        fits_inside = rw >= max(len(it["name"]) * 6.6 + 10, len(sub) * 5.6 + 10) and rh >= 34
        if fits_inside:
            part_lines.append(
                f'<text x="{cx:.1f}" y="{cy - 3:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a" font-family="system-ui">{escape(it["name"])}</text>'
            )
            part_lines.append(
                f'<text x="{cx:.1f}" y="{cy + 11:.1f}" text-anchor="middle" font-size="9.5" fill="#334155" font-family="system-ui">{sub}</text>'
            )
        else:
            num = idx + 1
            badge_fs = min(11.0, max(7.5, min(rw, rh) * 0.42))
            part_lines.append(
                f'<text x="{cx:.1f}" y="{cy:.1f}" text-anchor="middle" dominant-baseline="central" font-size="{badge_fs:.1f}" font-weight="700" fill="#0f172a" font-family="system-ui">#{num}</text>'
            )
            legend.append((num, col, it["name"], sub))
    extra_h = 20 + math.ceil(len(legend) / 2) * 18 if legend else 0
    sh = by * scale + pad * 2 + 64 + extra_h
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {sw:.0f} {sh:.0f}" width="100%" height="auto">',
        f'<rect width="{sw:.0f}" height="{sh:.0f}" fill="#f8fafc"/>',
        f'<text x="{pad:.0f}" y="30" font-size="20" font-weight="700" fill="#0f172a" font-family="system-ui">FDM Multi-Part Print Bed Platter ({len(placed)} parts)</text>',
        f'<text x="{pad:.0f}" y="50" font-size="12" fill="#475569" font-family="system-ui">Bed {bx:g} × {by:g} mm · Margin {m:g} mm · Spacing {spacing:g} mm · Import platter.3mf at 100%</text>',
        f'<rect x="{pad:.0f}" y="{pad+40:.0f}" width="{bx*scale:.0f}" height="{by*scale:.0f}" fill="#ffffff" stroke="#334155" stroke-width="2"/>',
        f'<rect x="{pad+m*scale:.1f}" y="{pad+40+m*scale:.1f}" width="{(bx-2*m)*scale:.1f}" height="{(by-2*m)*scale:.1f}" fill="none" stroke="#94a3b8" stroke-dasharray="6 4" stroke-width="1.2"/>',
        *part_lines,
    ]
    if legend:
        base_y = pad + 40 + by * scale + 20
        col_w = (bx * scale) / 2
        for pos, (num, col, name, sub) in enumerate(legend):
            lx = pad + (pos % 2) * col_w
            ly = base_y + (pos // 2) * 18
            lines.append(
                f'<rect x="{lx:.1f}" y="{ly - 9:.1f}" width="10" height="10" rx="2" fill="{col}" opacity="0.35" stroke="{col}" stroke-width="1.5"/>'
            )
            lines.append(
                f'<text x="{lx + 15:.1f}" y="{ly:.1f}" font-size="10.5" fill="#0f172a" font-family="system-ui">#{num} {escape(name)} ({sub})</text>'
            )
    lines.append("</svg>")
    path.write_text("\n".join(lines), encoding="utf8")


def pack(folders: list[Path], *, spacing_mm: float = 6.0, output: Path | None = None, archive: bool = False):
    require(len(folders) >= 2, "Provide at least two printable projects for an FDM platter")
    number(spacing_mm, "spacing_mm", 0.5, 50.0)
    seen = set()
    for f in folders:
        rf = Path(f).resolve()
        require(rf not in seen, f"Duplicate project in platter: {rf.name}")
        seen.add(rf)
    cfg = core.read_toml(core.ROOT / "examples/manufacturing/fdm.toml")
    items = [_load_oriented(Path(f), cfg) for f in folders]
    printer = items[0]["printer"]
    usable_w = printer.build_mm[0] - 2 * printer.margin_mm
    usable_d = printer.build_mm[1] - 2 * printer.margin_mm
    placed = _shelf_pack(items, usable_w, usable_d, spacing_mm, printer.margin_mm)

    # Confirm zero XY bounding-box overlaps
    for i in range(len(placed)):
        for j in range(i + 1, len(placed)):
            a, b = placed[i], placed[j]
            ox = not (a["x_mm"] + a["width_mm"] <= b["x_mm"] + 1e-6 or b["x_mm"] + b["width_mm"] <= a["x_mm"] + 1e-6)
            oy = not (a["y_mm"] + a["depth_mm"] <= b["y_mm"] + 1e-6 or b["y_mm"] + b["depth_mm"] <= a["y_mm"] + 1e-6)
            require(not (ox and oy), f"Platter overlap between {a['name']} and {b['name']}")

    if output is not None:
        dest = Path(output)
        parent = dest.parent
        parent.mkdir(parents=True, exist_ok=True)
    else:
        parent = Path(folders[0]) / "out"
        dest = parent / ("mfg-fdm-platter-" + evidence.stamp())

    with TemporaryDirectory(dir=parent) as tmp:
        stage = Path(tmp) / "platter"
        stage.mkdir()
        platter_path = stage / "platter.3mf"
        _write_platter_3mf(platter_path, placed)
        _verify_platter_3mf(platter_path, len(placed))
        _draw_preview(stage / "preview.svg", placed, printer, spacing_mm)

        with (stage / "platter.csv").open("w", encoding="utf8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["project", "kind", "orientation", "rotated_90", "x_mm", "y_mm", "width_mm", "depth_mm", "height_mm", "filament_g", "filament_m", "support_g", "revision"])
            for it in placed:
                w.writerow([it["name"], it["kind"], it["orientation"], it["rotated_90"], it["x_mm"], it["y_mm"], it["width_mm"], it["depth_mm"], it["height_mm"], round(it["filament_g"], 3), round(it["filament_m"], 3), round(it["support_g"], 3), it["revision"]])

        total_g = round(sum(it["filament_g"] for it in placed), 3)
        total_m = round(sum(it["filament_m"] for it in placed), 3)
        total_sup = round(sum(it["support_g"] for it in placed), 3)
        max_h = round(max(it["height_mm"] for it in placed), 3)
        summary = {
            "process": "fdm-platter",
            "parts": len(placed),
            "bed_mm": printer.build_mm,
            "margin_mm": printer.margin_mm,
            "spacing_mm": spacing_mm,
            "metrics": {
                "Parts": len(placed),
                "Total filament (g)": total_g,
                "Total filament (m)": total_m,
                "Total support (g)": total_sup,
                "Max height (mm)": max_h,
            },
            "checks": {
                "All parts manifold and oriented in lib3mf strict readback": True,
                "All parts inside usable bed bounds with zero XY overlap": True,
            },
            "items": [{k: v for k, v in it.items() if k not in ("tris", "printer")} for it in placed],
        }
        (stage / "results.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf8")
        rows_html = "".join(
            f"<tr><td>{escape(it['name'])}</td><td>{it['orientation']}{' 90°' if it['rotated_90'] else ''}</td>"
            f"<td>{it['width_mm']:g} × {it['depth_mm']:g} × {it['height_mm']:g}</td>"
            f"<td>({it['x_mm']:g}, {it['y_mm']:g})</td><td>{it['filament_g']:.2f} g</td><td>{it['support_g']:.2f} g</td></tr>"
            for it in placed
        )
        (stage / "index.html").write_text(
            f'<!doctype html><html lang="en"><meta charset="utf-8"><title>FDM Platter</title>'
            f'<body style="font:14px/1.45 system-ui;max-width:980px;margin:24px auto;padding:0 16px;color:#0f172a">'
            f'<h1>FDM Multi-Part Print Bed Platter ({len(placed)} parts)</h1>'
            f'<p>Total filament: <strong>{total_g:.2f} g</strong> ({total_m:.2f} m) · Support: <strong>{total_sup:.2f} g</strong> · Max Z: <strong>{max_h:g} mm</strong></p>'
            f'<img src="preview.svg" style="width:100%;border:1px solid #cbd5e1;border-radius:8px" alt="Platter preview"/>'
            f'<table style="width:100%;border-collapse:collapse;margin-top:16px"><thead><tr>'
            f'<th align="left">Project</th><th align="left">Orient</th><th align="left">Size (mm)</th>'
            f'<th align="left">Bed XY (mm)</th><th align="left">Filament</th><th align="left">Support</th></tr></thead>'
            f'<tbody>{rows_html}</tbody></table>'
            f'<p style="margin-top:16px"><a href="platter.3mf">platter.3mf</a> · <a href="platter.csv">platter.csv</a> · <a href="results.json">results.json</a></p>'
            f'</body></html>',
            encoding="utf8",
        )
        file_hashes = {
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in sorted(stage.iterdir())
            if p.is_file()
        }
        result = {"ok": True, **summary, "sha256": file_hashes}
        if archive:
            zpath = stage / "package.zip"
            with ZipFile(zpath, "w", allowZip64=False) as zf:
                for fname in sorted(file_hashes):
                    zf.writestr(ZipInfo(fname), (stage / fname).read_bytes(), compress_type=ZIP_DEFLATED)
            result["archive_sha256"] = sha256(zpath.read_bytes()).hexdigest()
        (stage / "checks.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
        require(not dest.exists() and not dest.is_symlink(), "Platter output exists")
        stage.rename(dest)

    return {
        **result,
        "file": str(dest / "index.html"),
        "platter_3mf": str(dest / "platter.3mf"),
        **({"archive": str(dest / "package.zip")} if archive else {}),
    }
