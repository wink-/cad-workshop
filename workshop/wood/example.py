"""Rebuild the woodworking portfolio without reading the user's project folder."""

from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from .. import core, cutting, desk
from ..parts.catalog import require
from . import FAMILIES, build, joints, templates, validate


def _build_family(root_str, family):
    root = Path(root_str)
    folder = core.new_project("wood", family, base=root, family=family)
    build(folder)
    validate(folder)
    cutting.build(folder)
    cutting.validate(folder)
    if family == "workbench":
        templates.build(folder, piece="bay-01-left", paper="letter")
    elif family in joints.FAMILIES:
        templates.build(folder, paper="letter")


def showcase():
    repo = str(Path(__file__).resolve().parents[2])
    if repo not in sys.path:
        sys.path.insert(0, repo)
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "samples"
        root.mkdir(parents=True, exist_ok=True)
        max_workers = min(os.cpu_count() or 1, 4)
        if max_workers > 1 and not multiprocessing.current_process().daemon:
            with ProcessPoolExecutor(max_workers=max_workers) as pool:
                for future in [
                    pool.submit(_build_family, str(root), family)
                    for family in FAMILIES
                ]:
                    future.result()
        else:
            for family in FAMILIES:
                _build_family(str(root), family)
        dest, rows = desk.build(FAMILIES, portable=True, sample_root=root)
        require(
            {r["name"] for r in rows} == set(FAMILIES)
            and all(r["state"] == "Current" for r in rows),
            "Woodworking example check failed",
        )
    return dest / "index.html"
