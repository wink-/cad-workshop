"""A single measured model drives every exported architectural view and schedule."""

import csv
import io
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, revisions
from ..parts.catalog import require
from ..plans.model import PAPERS
from . import access, envelope, roofs, services, site

MODULES = (roofs, access, services, site)
HEADERS = {
    "elements.csv": "id role level material xmin_mm ymin_mm zmin_mm xmax_mm ymax_mm zmax_mm volume_m3",
    "takeoff.csv": "level role material count volume_m3",
}
for module in (envelope, *MODULES):
    HEADERS.update(module.HEADERS)

FILES = (
    "design.toml",
    "model.step",
    "model.ifc",
    "site.geojson",
    "model.html",
    "review.svg",
    "plans.dxf",
    "drawings.pdf",
    *HEADERS,
)
STATUS = "Concept only. Confirm dimensions, site, loads, structure, egress, utility routing and permits with qualified reviewers."


def starter(name):
    path = core.ROOT / "examples/architecture/garage.toml"
    return path.read_text(encoding="utf8").replace(
        'name = "garage"', f'name = "{name}"', 1
    )


def parse(data, source=b""):
    core.valid_name(data.get("name", ""))
    m = envelope.assemble(data, access.slab_holes)
    m.source = source
    for module in MODULES:
        module.populate(m)
    if not data.get("roofs"):
        m.warnings.append(
            "Roof omitted. Check the upper enclosure before construction planning."
        )
    groups = defaultdict(list)
    rows = m.tables["elements.csv"] = []
    for p in m.elements:
        rows.append(
            dict(
                zip(
                    HEADERS["elements.csv"].split(),
                    (p.id, p.role, p.level, p.material, *p.bounds, p.volume / 1e9),
                    strict=True,
                )
            )
        )
        if not p.role.startswith(("electrical-", "plumbing-")):
            groups[p.level, p.role, p.material].append(p.volume)
    m.tables["takeoff.csv"] = [
        {
            "level": lev,
            "role": role,
            "material": mat,
            "count": len(vols),
            "volume_m3": sum(vols) / 1e9,
        }
        for (lev, role, mat), vols in sorted(groups.items())
    ]
    return m


def encode(rows, keys):
    s = io.StringIO()
    writer = csv.writer(s, lineterminator="\n")
    writer.writerow(keys)

    def val(v):
        if isinstance(v, float):
            return f"{v:.8f}".rstrip("0").rstrip(".") or "0"
        if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + v
        return v

    for row in rows:
        require(set(row) == set(keys), "Inconsistent architectural schedule columns")
        writer.writerow(val(row[key]) for key in keys)
    return s.getvalue().encode("utf8")


def tables(m):
    return {
        name: encode(m.tables[name], keys.split()) for name, keys in HEADERS.items()
    }


def inputs(folder, paper, scale):
    raw, d = revisions.source(folder)
    m = parse(d, raw)
    paper = d.get("paper", "a3") if paper is None else paper
    scale = d.get("scale", 64) if scale is None else scale
    require(
        paper in PAPERS and type(scale) == int and 1 <= scale <= 500,
        "Use a supported paper and a 1 to 500 scale denominator",
    )
    # Drawing overrides belong to the issue, never the source embedded in IFC.
    return raw, m, replace(m, data={**d, "paper": paper, "scale": scale})


def draw(folder, m, issue):
    from . import ifc, plans, sheets, solids, view

    for name, blob in tables(m).items():
        (folder / name).write_bytes(blob)
    solids.write(folder / "model.step", m)
    ifc.write(folder / "model.ifc", m)
    site.write(folder / "site.geojson", m)
    plans.write(folder / "plans.dxf", m)
    (folder / "review.svg").write_bytes(plans.preview(m))
    (folder / "model.html").write_bytes(view.html(m))
    sheets.write(folder / "drawings.pdf", issue)


def report(folder, m, issue):
    from . import ifc, plans, sheets, solids, view

    for name, blob in tables(m).items():
        require((folder / name).read_bytes() == blob, f"Incorrect {name}")
    require(
        (folder / "review.svg").read_bytes() == plans.preview(m), "Changed plan preview"
    )
    require(
        (folder / "model.html").read_bytes() == view.html(m),
        "Changed interactive model",
    )
    checks = solids.verify(folder / "model.step", m)
    checks["ifc"] = ifc.verify(folder / "model.ifc", m)
    checks["site"] = site.verify(folder / "site.geojson", m)
    checks.update(plans.verify(folder / "plans.dxf", m))
    checks.update(sheets.verify(folder / "drawings.pdf", issue))
    levels = m.tables["levels.csv"]
    bounds = [min(p.bounds[k] for p in m.elements) for k in range(3)] + [
        max(p.bounds[k] for p in m.elements) for k in range(3, 6)
    ]
    return {
        "kind": "architecture",
        "paper": issue.data["paper"],
        "scale": issue.data["scale"],
        "storeys": len(levels),
        "elements": len(m.elements),
        "spaces": len(m.tables["spaces.csv"]),
        "openings": len(m.tables["openings.csv"]),
        "gross_m2": round(sum(l["gross_m2"] for l in levels), 6),
        "net_m2": round(sum(l["net_m2"] for l in levels), 6),
        "roof_m2": round(sum(r["area_m2"] for r in m.tables["roofs.csv"]), 6),
        "porch_roof_m2": round(
            sum(r["roof_area_m2"] for r in m.tables["platforms.csv"]), 6
        ),
        "roof_style": next((r["style"] for r in m.tables["roofs.csv"]), "none"),
        "size_mm": [round(bounds[i + 3] - bounds[i], 5) for i in range(3)],
        "ridge_mm": round(max(r["high_mm"] for r in m.tables["roofs.csv"]), 5)
        if m.tables["roofs.csv"]
        else None,
        "site": m.tables["site.csv"][0] if m.tables["site.csv"] else None,
        "warnings": m.warnings,
        "checks": checks,
        "status": STATUS,
    }


def build(folder, paper=None, scale=None, *, out=None):
    return revisions.publish(
        folder, "architecture", inputs, draw, report, FILES, paper, scale, out
    )


def validate(folder):
    return revisions.validate(folder, "architecture", inputs, report, FILES)


def showcase():
    from .. import desk

    with TemporaryDirectory() as td:
        root = Path(td) / "samples"
        for name in ("garage", "courtyard"):
            project = core.new_project("architecture", name, base=root)
            if name != "garage":
                (project / "design.toml").write_bytes(
                    (core.ROOT / "examples/architecture" / f"{name}.toml").read_bytes()
                )
            build(project)
            validate(project)
        dest, rows = desk.build(
            ["garage", "courtyard"], portable=True, sample_root=root
        )
        require(
            len(rows) == 2 and all(row["groups"] for row in rows),
            "Incomplete architecture portfolio",
        )
        return dest / "index.html"
