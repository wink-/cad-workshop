"""Rebuild the woodworking portfolio without reading the user's project folder."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, cutting, desk
from ..parts.catalog import require
from . import FAMILIES, build, joints, templates, validate


def showcase():
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "samples"
        for family in FAMILIES:
            folder = core.new_project("wood", family, base=root, family=family)
            build(folder)
            validate(folder)
            cutting.build(folder)
            cutting.validate(folder)
            if family == "workbench":
                templates.build(folder, piece="bay-01-left", paper="letter")
            elif family in joints.FAMILIES:
                templates.build(folder, paper="letter")
        dest, rows = desk.build(FAMILIES, portable=True, sample_root=root)
        require(
            {r["name"] for r in rows} == set(FAMILIES)
            and all(r["state"] == "Current" for r in rows),
            "Woodworking example check failed",
        )
    return dest / "index.html"
