"""Regenerate the whole wood job from the same machined stock and hardware list."""

import csv
import io

from .. import revisions
from ..parts.catalog import require
from . import furniture, joints
from .types import Job

FAMILIES = furniture.FAMILIES + joints.FAMILIES
FILES = (
    "design.toml",
    "model.step",
    "review.svg",
    "model.html",
    "assembly.pdf",
    "machining.dxf",
    "panels.csv",
    "cut-list.csv",
    "operations.csv",
    "hardware.csv",
)


def engine(family):
    require(
        isinstance(family, str) and family in FAMILIES,
        "Select a family from " + ", ".join(FAMILIES),
    )
    return joints if family in joints.FAMILIES else furniture


def starter(name, family="workbench"):
    return engine(family).starter(name, family)


def parse(data) -> Job:
    job = engine(data.get("family")).parse(data)
    ids = {p.id for p in job.pieces}
    require(
        len(ids) == len(job.pieces) and 0 < len(ids) <= 500,
        "Expected 1 to 500 unique stock pieces",
    )
    for group in (job.hardware, job.operations):
        require(
            len({o.id for o in group}) == len(group)
            and all(o.piece in ids for o in group),
            "Duplicate feature or missing piece",
        )
    return job


def table(header, rows):
    f = io.StringIO()
    writer = csv.writer(f, lineterminator="\n")
    writer.writerow(header.split())
    for row in rows:
        writer.writerow(
            format(n, ".5f").rstrip("0").rstrip(".") if type(n) == float else n
            for n in row
        )
    return f.getvalue().encode("utf8")


def tables(job):
    sheets = []
    boards = []
    for p in job.pieces:
        x, y, z = (p.size[i] for i in p.axes)
        if p.stock == "sheet":
            sheets.append(
                (p.id, p.material, z, x, y, p.grain, *p.origin, *p.size, p.role)
            )
        else:
            boards.append(
                (p.id, p.material, y, z, x, x, 0, 0, p.role, *p.origin, *p.size)
            )
    return {
        "panels.csv": table(
            "id material thickness_mm width_mm height_mm grain x_mm y_mm z_mm span_x_mm span_y_mm span_z_mm role",
            sheets,
        ),
        "cut-list.csv": table(
            "id material face_mm depth_mm long_mm short_mm start_deg end_deg role x_mm y_mm z_mm span_x_mm span_y_mm span_z_mm",
            boards,
        ),
        "hardware.csv": table(
            "id kind piece x_mm y_mm z_mm unit_cost",
            [(h.id, h.kind, h.piece, *h.at, h.unit_cost) for h in job.hardware],
        ),
        "operations.csv": table(
            "id piece face kind u_mm v_mm diameter_mm span_u_mm span_v_mm depth_mm",
            [
                (
                    o.id,
                    o.piece,
                    o.face,
                    o.kind,
                    *o.uv,
                    *((o.size[0], "", "") if len(o.size) == 1 else ("", *o.size)),
                    o.depth,
                )
                for o in job.operations
            ],
        ),
    }


def inputs(folder, paper, scale):
    raw, d = revisions.source(folder)
    return raw, parse(d), d


def draw(folder, job, d):
    from . import solids, drawing, instructions
    from .sheet import sheet

    for name, blob in tables(job).items():
        (folder / name).write_bytes(blob)
    solids.write(folder, job, d)
    drawing.write(folder / "machining.dxf", job)
    instructions.write(folder / "assembly.pdf", job, d)
    (folder / "review.svg").write_bytes(sheet(job, d))


def report(folder, job, d):
    from . import solids, drawing, instructions
    from .sheet import sheet

    for name, blob in tables(job).items():
        require((folder / name).read_bytes() == blob, f"Incorrect schedule {name}")
    require(
        (folder / "review.svg").read_bytes() == sheet(job, d),
        "Incorrect review drawing",
    )
    checks = solids.verify(folder / "model.step", job, d)
    checks.update(drawing.verify(folder / "machining.dxf", job))
    checks.update(instructions.verify(folder / "assembly.pdf", job, d))
    return dict(
        kind="wood",
        family=d["family"],
        size_mm=[d[k + "_mm"] for k in ("width", "depth", "height")],
        pieces=len(job.pieces),
        panels=sum(p.stock == "sheet" for p in job.pieces),
        boards=sum(p.stock == "board" for p in job.pieces),
        operations=len(job.operations),
        hardware_count=len(job.hardware),
        currency=d["currency"],
        steps=job.steps,
        checks=checks,
        status="Concept. Check measured stock, hardware patterns, joints, tip restraint and load capacity.",
    )


def build(folder, *, out=None):
    return revisions.publish(
        folder, "wood", inputs, draw, report, FILES, None, None, out
    )


def validate(folder):
    return revisions.validate(folder, "wood", inputs, report, FILES)
