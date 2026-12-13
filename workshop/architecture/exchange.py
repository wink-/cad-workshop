"""Import IFC into a checked editable copy or a separate, read-only reference."""

import json
import re
import shutil
import tomllib
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, revisions
from ..buildings.viewer import page
from ..parts.catalog import require


def register(sub):
    p = sub.add_parser(
        "import-ifc",
        help="read a local IFC as a reference or recover a native architecture project",
    )
    p.add_argument("name")
    p.add_argument("input", type=Path)
    p.add_argument(
        "--reference-only",
        action="store_true",
        help="inspect geometry without recovering a project",
    )
    p.add_argument("--json", action="store_true")


def reference(folder, name, report):
    from . import encode, ifc
    from .view import rgb

    meshes = ifc.read_meshes(folder / "source.ifc")
    inventory = report["elements"] + report.get("site_surfaces", [])
    by_id = {r["id"]: r for r in inventory}
    for item in meshes:
        rec = by_id.get(item["id"])
        if rec:
            item["level"] = rec["level"] or ""
            if rec["ifc_class"] == "IfcSite":
                item["role"] = "terrain"
            item["color"] = rgb(item["role"])
    require(len(meshes) == report["geometry"]["shapes"], "Incomplete IFC viewer")
    title = escape(name)
    summary = f"{report['schema']}   /   {len(report['levels'])} storeys   /   {len(meshes)} bodies   /   source units {report['units']}"
    viewer = (
        page(
            json.dumps([meshes], allow_nan=False, separators=(",", ":")), name, summary
        )
        if meshes
        else "<p>No supported body geometry in this model.</p>"
    )
    (folder / "model.html").write_text(viewer, encoding="utf8")
    (folder / "report.json").write_text(
        json.dumps(report, indent=2, allow_nan=False), encoding="utf8"
    )
    keys = [
        "id",
        "global_id",
        "ifc_class",
        "name",
        "level",
        "role",
        "material",
        "bounds_mm",
        "triangles",
        "props",
    ]
    (folder / "elements.csv").write_bytes(
        encode(
            [
                {
                    k: json.dumps(r[k], sort_keys=True)
                    if isinstance(r[k], (dict, list))
                    else r[k]
                    for k in keys
                }
                for r in inventory
            ],
            keys,
        )
    )
    rows = "".join(
        f"<tr><td>{escape(c)}</td><td>{n}</td></tr>"
        for c, n in sorted(report["classes"].items())
    )
    notices = "".join(f"<li>{escape(n)}</li>" for n in report["warnings"])
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · IFC reference</title><style>body{{font:16px/1.5 system-ui;color:#133a3d;background:#f4f7f5;max-width:790px;margin:5% auto;padding:20px}}a{{color:#07655b;font-weight:650;margin-right:14px}}table{{width:100%;border-collapse:collapse}}td,th{{text-align:left;padding:8px;border-bottom:1px solid #ceded9}}td+td,th+th{{text-align:right}}small{{color:#087369;letter-spacing:2px}}</style>
<small>CAD WORKSHOP / IFC REFERENCE</small><h1>{title}</h1><p>{escape(summary)}</p>
<nav><a href="model.html">Open 3D</a><a href="elements.csv">Element schedule</a><a href="report.json">Geometry report</a><a href="source.ifc">Original IFC</a></nav>
<p>Reference only. Local world coordinates use millimetres. Check the source units and survey datum in the authoring application.</p><ul>{notices}</ul><table><tr><th>IFC class</th><th>Elements</th></tr>{rows}</table></html>"""
    (folder / "index.html").write_text(html, encoding="utf8")
    files = ["index.html", "model.html", "elements.csv", "report.json", "source.ifc"]
    (folder / "checks.json").write_text(
        json.dumps({"sha256": revisions.hashes(folder, files)}, indent=2),
        encoding="utf8",
    )


def renamed(source, design, name):
    # Accept only a standalone assignment. Preserve all unrelated settings,
    # check the complete parsed result, and leave native source bytes untouched.
    text = source.decode("utf-8-sig")
    updated = re.sub(
        r'(?m)^([ \t]*name[ \t]*=[ \t]*)("[^"\r\n]*"|\x27[^\x27\r\n]*\x27)',
        lambda m: m[1] + json.dumps(name),
        text,
        count=1,
    )
    require(
        tomllib.loads(updated) == dict(design, name=name),
        "Cannot safely rename native source",
    )
    return updated.encode("utf8")


def ingest(name, path, reference_only=False, *, root=None):
    from . import build, ifc, parse

    core.valid_name(name)
    root = root or core.data_root()
    require(
        path.is_file() and path.suffix.lower() == ".ifc", "Choose a local IFC STEP file"
    )
    out = root / "out"
    out.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=out) as staging:
        ref = Path(staging) / "reference"
        ref.mkdir()
        saved = ref / "source.ifc"
        shutil.copyfile(path, saved)
        data, report = ifc.read(saved)
        source = ifc.source_bytes(saved) if data else None
        if source and not reference_only:
            base = root / "projects"
            base.mkdir(exist_ok=True)
            dest = base / name
            require(
                not dest.exists() and not dest.is_symlink(),
                "Choose an unused project name",
            )
            m = parse(data, source)
            ifc.verify(saved, m)
            with TemporaryDirectory(dir=base) as tmp:
                project = core.new_project("architecture", name, base=Path(tmp))
                (project / "design.toml").write_bytes(renamed(source, data, name))
                shutil.copyfile(saved, project / "references" / "source.ifc")
                folder, r = build(project)
                require(
                    not dest.exists() and not dest.is_symlink(),
                    "Project name taken during import",
                )
                project.rename(dest)
            return {
                "mode": "editable",
                "project": name,
                "directory": str(dest),
                "revision": folder.name,
                "elements": r["elements"],
                "source_sha256": report["source_sha256"],
            }
        reference(ref, name, report)
        dest = out / datetime.now(UTC).strftime("import-%Y%m%d-%H%M%S-%fZ")
        ref.rename(dest)
        return {
            "mode": "reference",
            "directory": str(dest),
            "review": str(dest / "index.html"),
            "elements": len(report["elements"]),
            "geometry": report["geometry"],
            "warnings": report["warnings"],
        }


def run(args):
    result = ingest(args.name, args.input, args.reference_only)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"IFC {result['mode']} · {result['elements']} elements")
        print(result.get("review", result["directory"]))
    return 0
