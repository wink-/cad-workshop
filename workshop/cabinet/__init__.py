"""Open-front sheet-goods furniture with removable shelves."""

from .. import revisions
from ..parts.catalog import require
from .layout import parse
from .layout import starter as starter
from .sheet import sheet

FILES = (
    "design.toml",
    "model.step",
    "review.svg",
    "model.html",
    "panels.csv",
    "drilling.csv",
    "hardware.csv",
    "panels.dxf",
)


def inputs(folder, paper, scale):
    raw, data = revisions.source(folder)
    return raw, parse(data)


def draw(folder, job):
    from . import dxf, solids

    for name, blob in job.tables().items():
        (folder / name).write_bytes(blob)
    solids.write(folder, job)
    dxf.write(folder / "panels.dxf", job)
    (folder / "review.svg").write_bytes(sheet(job))


def report(folder, job):
    from . import dxf, solids

    for name, blob in job.tables().items():
        require(
            (folder / name).read_bytes() == blob, f"Incorrect cabinet schedule {name}"
        )
    require(
        (folder / "review.svg").read_bytes() == sheet(job), "Incorrect cabinet review"
    )
    checks = solids.verify(folder / "model.step", job) | dxf.verify(
        folder / "panels.dxf", job
    )
    return {
        "kind": "cabinet",
        "size_mm": job.size,
        "panels": len(job.panels),
        "shelves": job.data["shelves"],
        "clear_width_mm": job.panels[2].size[0],
        "clear_heights_mm": list(job.openings),
        "estimated_mass_kg": round(job.mass, 3),
        "checks": checks,
        "status": "Concept only. Check hardware, loading, bracing and wall restraint.",
    }


def build(folder, *, out=None):
    return revisions.publish(
        folder, "cabinet", inputs, draw, report, FILES, None, None, out
    )


def validate(folder):
    return revisions.validate(folder, "cabinet", inputs, report, FILES)
