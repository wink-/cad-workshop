"""One checked revision contains the full plan, model, sections and estimates."""

from pathlib import Path
from tempfile import TemporaryDirectory
from collections import Counter
from .. import revisions
from ..plans import workflow as plans
from ..plans.annotations import annotations
from ..plans.sheet import frame
from . import schedules, sheets, solids, viewer, views
from .model import parse_building

FILES = plans.FILES + (
    "building.step",
    "framing.step",
    "components.csv",
    "cut-list.csv",
    "takeoff.csv",
    "drawings.pdf",
    "views.dxf",
    "model.html",
)


def inputs(folder, paper, scale):
    raw, data = revisions.source(folder)
    b = parse_building(data, paper, scale)
    notes = annotations(b.plan)
    frame(b.plan, notes)
    groups = list(views.groups(b))
    list(sheets.pagination(b.plan, groups))
    return raw, b, notes, groups


def draw(stage, b, notes, groups):
    plans.draw(stage, b.plan, notes)
    views.dxf(stage / "views.dxf", groups, b.plan)
    sheets.write(stage, b, groups, notes)
    solids.write(stage / "building.step", b.shell)
    solids.write(stage / "framing.step", b.frame)
    for name, data in schedules.files(b).items():
        (stage / name).write_bytes(data)
    viewer.write(stage, b)


def report(folder, b, notes, groups):
    result = plans.report(folder, b.plan, notes)
    views.dxf(folder / "views.dxf", groups, b.plan, verify=True)
    result["checks"].update(
        envelope_solids=solids.verify(folder / "building.step", b.shell),
        framing_solids=solids.verify(folder / "framing.step", b.frame),
        cuts=schedules.verify(folder, b),
        sheets=sheets.verify(folder, b, groups, notes),
        dxf_views=sum(len(items) for _, _, _, items in groups),
    )
    result.update(
        kind="building",
        pitch=b.spec.pitch,
        ridge_above_floor_mm=round(b.peak, 5),
        roof_area_m2=round(b.roof_area / 1e6, 6),
        waste_percent=b.spec.waste_percent,
        members=dict(Counter(p.role for p in b.frame)),
        status="Concept only. Stock, structure and site conditions require review.",
    )
    return result


def build(folder, paper=None, scale=None, *, out=None):
    return revisions.publish(
        folder, "building", inputs, draw, report, FILES, paper, scale, out
    )


def validate(folder):
    return revisions.validate(folder, "building", inputs, report, FILES)


def example():
    from .. import core

    with TemporaryDirectory(dir=core.ROOT / ".cad") as tmp:
        folder = core.new_project("building", "workshop-shed", base=Path(tmp))
        dest, _ = build(folder, out=core.ROOT / "out")
        return dest
