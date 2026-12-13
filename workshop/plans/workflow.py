"""Build the plan atomically and recheck its published revision without changing it."""

import csv
from .. import revisions
from pathlib import Path
from tempfile import TemporaryDirectory

from . import dxf, inspect, sheet
from .annotations import annotations
from .model import parse

FILES = (
    "design.toml",
    "plan.dxf",
    "plan.pdf",
    "review.svg",
    "rooms.csv",
    "openings.csv",
    "walls.csv",
)


def tables(folder, plan, notes):
    def table(file, header, rows):
        with (folder / file).open("w", encoding="utf8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header.split())
            for row in rows:
                writer.writerow(
                    [round(v, 6) if isinstance(v, float) else v for v in row]
                )

    table(
        "rooms.csv",
        "room net_m2 net_ft2 label_x_mm label_y_mm",
        (
            (r.name, r.polygon.area / 1e6, r.polygon.area / 304.8**2, *point)
            for r, (point, _) in zip(plan.rooms, notes.labels)
        ),
    )
    table(
        "openings.csv",
        "id kind wall offset_mm width_mm height_mm sill_mm hinge swing",
        (
            (
                o.id,
                o.kind,
                o.wall.id,
                o.offset,
                o.width,
                o.height,
                o.sill,
                o.hinge,
                o.swing,
            )
            for o in plan.openings
        ),
    )
    table(
        "walls.csv",
        "wall start_x_mm start_y_mm end_x_mm end_y_mm thickness_mm axis_length_mm",
        (
            (w.id, *w.start, *w.end, w.thickness, w.axis.length)
            for w in plan.walls.values()
        ),
    )


def inputs(folder, paper, scale):
    source, data = revisions.source(folder)
    plan = parse(data, paper=paper, scale=scale)
    notes = annotations(plan)
    sheet.frame(plan, notes)
    return source, plan, notes


def report(folder, plan, notes):
    x0, y0, x1, y1 = plan.bounds
    checks = inspect.verify(folder, plan, notes)
    return dict(
        kind="plan",
        title=plan.title,
        revision=plan.revision,
        paper=plan.paper,
        scale=plan.scale,
        size_mm=[round(x1 - x0, 6), round(y1 - y0, 6)],
        rooms=len(plan.rooms),
        footprint_m2=round(plan.envelope.area / 1e6, 6),
        net_m2=round(plan.net / 1e6, 6),
        net_ft2=round(plan.net / 304.8**2, 4),
        net_label=plan.area(plan.net),
        omitted_opening_chains=notes.omitted,
        checks=checks,
    )


def draw(stage, plan, notes):
    dxf.write(stage / "plan.dxf", plan, notes)
    sheet.sheet(plan, notes, stage)
    tables(stage, plan, notes)


def build(folder, paper=None, scale=None, *, out=None):
    return revisions.publish(
        folder, "plan", inputs, draw, report, FILES, paper, scale, out
    )


def validate(folder):
    return revisions.validate(folder, "plan", inputs, report, FILES)


def example():
    from .. import core

    with TemporaryDirectory(dir=core.ROOT / ".cad") as tmp:
        folder = core.new_project("plan", "garden-studio", base=Path(tmp))
        dest, _ = build(folder, out=core.ROOT / "out")
        return dest
