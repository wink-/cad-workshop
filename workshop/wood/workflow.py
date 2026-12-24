"""Project-scoped wood program previews and explicit publication, without a running server."""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, cutting, intent
from ..parts.catalog import require
from ..review import records
from . import build, connections, params, parse, program, requirements, stock_plan, validate
from .appearance import resolve_piece_finish, retain_appearance

MAX_DOCUMENT = program.MAX_PROGRAM_BYTES + 16384
_INPUTS = ("design.toml", "intent.json", "brief.md", "src/cutting.toml")
_OUTPUT = re.compile(r"(?:wood|cutting)-\d{8}-\d{6}-\d{6}Z")


def document(value, material=None):
    """One checked boundary for Python, JSON on stdin and the stdio tools."""
    require(isinstance(value, dict), "Supply a wood program or a portable wood document.")
    if "wood_program" in value:
        require(value.get("kind") == "wood" and value.keys() <= {
            "kind", "units", "title", "appearance", "material", "wood_program",
        }, "Use a portable wood document or a standalone wood program.")
        spec = dict(value)
    else:
        spec = {"kind": "wood", "wood_program": value}
    spec["material"] = material if material is not None else spec.get("material", "wood")
    require(isinstance(spec["wood_program"], dict), "Expected a wood program.")
    require(isinstance(spec["material"], str), "Supply a portable material name.")
    require("title" not in spec or (isinstance(spec["title"], str) and len(spec["title"]) <= 160),
            "Use a short wood design title.")
    spec.setdefault("units", spec["wood_program"].get("units"))
    try:
        size = len(json.dumps(spec, allow_nan=False, separators=(",", ":")).encode())
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("Use finite wood program data.") from exc
    require(size <= MAX_DOCUMENT, "Wood document exceeds 80 KiB including its header.")
    return spec


def _present(path):
    return path.exists() or core.is_linked(path)


def _snapshot(root, name):
    """Pin the workspace, named project, inputs and revision heads before staging."""
    require(core.data_root() == root, "Workspace changed. Preview again.")
    records.regular(root, True)
    projects = root / "projects"
    current = projects / name
    state = {"workspace": records.sha(os.fsencode(root.resolve())), "project": name}
    if _present(projects):
        records.regular(projects, True)
    if not _present(current):
        return state, {}
    records.regular(current, True)
    for key in ("src", "out"):
        if _present(current / key):
            records.regular(current / key, True)
    inputs = {}
    for key in _INPUTS:
        path = current / key
        if _present(path):
            records.regular(path)
            require(path.stat().st_size <= 2 * 1024 * 1024, "Project input too large for wood drafting.")
            inputs[key] = path.read_bytes()
            state[key] = records.sha(inputs[key])
    require("design.toml" in inputs and records.kind_of(current) == "wood",
            "The named project is not a wood design.")
    out = current / "out"
    if out.exists():
        heads = sorted(p.name for p in out.iterdir() if _OUTPUT.fullmatch(p.name))
        for prefix in ("wood-", "cutting-"):
            latest = next((key for key in reversed(heads) if key.startswith(prefix)), "")
            if latest:
                state[prefix] = latest
                folder = records.regular(out / latest, True)
                state[prefix + "report"] = records.file_sha(records.regular(folder / "checks.json"))
    return state, inputs


def _publish(root, state, stage, revision, plan):
    """Move a fully checked pair of outputs first. Replace the editable source last."""
    name = stage.name
    folder = root / "projects" / name

    def guard(expected=None):
        require(_snapshot(root, name)[0] == (expected or state),
                "Project or stock settings changed. Preview again.")

    guard()
    if "design.toml" not in state:
        stage.rename(folder)
        return
    dest = folder / "out"
    dest.mkdir(exist_ok=True)
    records.regular(dest, True)
    lock = dest / ".workshop-save"
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise ValueError("Another save is in progress. Preview again.") from exc
    moved = []
    try:
        guard()
        source = folder / "design.toml"
        shutil.copymode(source, stage / "design.toml")
        # Preserve even a hand-edited original that has never had a successful build.
        backup = dest / ("wood-source-" + state["design.toml"] + ".toml")
        if _present(backup):
            require(records.file_sha(records.regular(backup)) == state["design.toml"],
                    "Saved source backup differs. Check the project locally.")
        else:
            with backup.open("xb") as f:
                f.write(source.read_bytes())
            require(records.file_sha(backup) == state["design.toml"], "Source changed during backup. Preview again.")
        guard()
        staged = dict(state)
        for path, prefix in ((revision, "wood-"), (plan, "cutting-")):
            target = dest / path.name
            require(not _present(target) and path.name > state.get(prefix, ""),
                    "Revision clock conflict. Check the system clock.")
            path.rename(target)
            moved.append((target, path))
            staged[prefix] = target.name
            staged[prefix + "report"] = records.file_sha(target / "checks.json")
        guard(staged)
        os.replace(stage / "design.toml", source)
    except BaseException:
        for target, path in reversed(moved):
            target.rename(path)
        raise
    finally:
        lock.rmdir()


def _changes(job, before):
    """Name affected components, including machining and finish-only changes."""
    def inventory(source):
        if source is None:
            return {}
        parts = {p.id: [p, resolve_piece_finish(p, source.appearance)] for p in source.pieces}
        for row in (*source.edge_profiles, *source.hardware, *source.operations):
            parts[row.piece].append(row)
        return parts

    a, b = inventory(before), inventory(job)
    shared = a.keys() & b.keys()
    changed = sorted(k for k in shared if a[k] != b[k])
    return dict(added=sorted(b.keys() - a.keys()), removed=sorted(a.keys() - b.keys()),
                modified=changed, unchanged=len(shared) - len(changed))


def _purchases(plan_dir):
    # Use verified row groups. Sample price rates don't constitute a quotation.
    with (plan_dir / "shopping.csv").open(encoding="utf-8-sig", newline="") as fp:
        return [
            dict(category=row["category"], group=row["group"], quantity=int(row["quantity"]),
                 size_mm=[float(row[k]) for k in ("x_mm", "y_mm") if row[k]],
                 rate_source=row["rate_source"], unpriced=row["rate_source"] == "unpriced")
            for row in csv.DictReader(fp)
        ]


def _boards(plan_dir):
    """Link every board to its cut slots and net remainder after both end trims."""
    boards = {}
    with (plan_dir / "stock.csv").open(encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp):
            if row["unit"] != "m":
                continue  # Sheet rows are areas and cannot be added to lengths.
            raw = float(row["x_mm"])
            trim, kerf, remainder = (round(float(row[k]) * 1000, 6) for k in ("trim", "kerf", "offcuts"))
            boards[row["stock"]] = dict(
                stock=row["stock"], group=row["group"], raw_mm=raw, usable_mm=round(raw - trim, 6),
                total_trim_mm=trim, kerf_loss_mm=kerf, offcut_mm=remainder, cuts=[],
            )
    with (plan_dir / "shop.csv").open(encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp):
            if row["stock"] in boards:
                boards[row["stock"]]["cuts"].append(dict(
                    id=row["id"], start_mm=float(row["x_mm"]), span_mm=float(row["x_span_mm"]),
                    finished_mm=float(row["long_mm"])))
    return list(boards.values())


def _summary(rec, job, plan_dir, plan, cfg, assessment, before, old):
    """Compact measured evidence, with no filesystem paths or sample total prices."""

    desc = records.describe(rec)
    checks = rec.report["checks"]
    finishes = {}
    for piece in job.pieces:
        values = resolve_piece_finish(piece, job.appearance)
        key = (piece.material, json.dumps(values, sort_keys=True))
        finishes.setdefault(key, dict(material=piece.material, **values, ids=[]))["ids"].append(piece.id)
    return dict(
        ok=True, project=rec.folder.name, kind="wood",
        source_sha256=rec.identity()["source_sha256"],
        metrics=desc["metrics"], findings=desc["findings"],
        checks={k: checks[k] for k in ("step_solids", "verified_operations", "clashes",
                "verified_colors", "verified_edge_profiles", "connection_stations", "requirements") if k in checks},
        changes=_changes(job, before),
        retained={k: len(rows) for k, rows in (old or {}).get("requirements", {}).items()},
        requirements=params.normalize(rec.data).get("requirements", {}),
        dowel_pairs=connections.check_dowels(job),
        assembly=rec.report["steps"],
        intent=({"ok": assessment["ok"], "count": len(assessment["checks"])} if assessment else None),
        stock=program.stock_rows(job.pieces), finishes=list(finishes.values()),
        purchases=dict(stock_count=plan["stock_count"], hardware_count=plan["hardware_count"],
                       items=_purchases(plan_dir), board_plan=_boards(plan_dir),
                       board_trim_mm=cfg.get("board_trim_mm", cfg["trim_mm"]), kerf_mm=cfg["kerf_mm"],
                       unpriced_hardware=plan.get("unpriced_hardware", 0),
                       boards={k: v for k, v in plan["boards"].items() if k != "estimated_cost"},
                       warnings=plan.get("warnings", [])),
    )


def run(name, value, *, material=None, preview=None, write=None, inspect=None, workspace=None):
    """Preview in isolation or explicitly save only a matching, rechecked proposal."""
    from ..intelligence.designer import compile_for_wood

    core.valid_name(name)
    save = preview is not None
    require(not save or (isinstance(preview, str) and re.fullmatch("[a-f0-9]{64}", preview)),
            "Saving requires the preview_sha256 from the exact wood preview.")
    require(not save or (write is None and inspect is None), "Request the drawing during preview.")
    root = core.data_root() if workspace is None else workspace
    state, inputs = _snapshot(root, name)
    projects = root / "projects"
    if write is not None:
        path = Path(write)
        require(not path.resolve().is_relative_to(projects.resolve()),
                "Write the standalone preview outside the projects directory.")
        require(not _present(path), "Choose an unused directory for the preview.")
    spec = document(value, material)
    proposal = dict(spec)
    old = before = None
    if "design.toml" in inputs:
        old = params.normalize(tomllib.loads(inputs["design.toml"].decode("utf-8-sig")))
        require(old.get("name") == name, "Design name must match the project.")
        before = parse(old)
        requirements.check_history(root / "projects" / name, old)
        spec = retain_appearance(spec, old)
    # Raw blanks here. The actual project's trim and supply list are applied
    # below, once the new source and any saved cutting settings are in place.
    check = program.check(spec["wood_program"], spec["material"], appearance=spec.get("appearance"),
                          board_trim_mm=0)
    require(check["ok"], " ".join(check["issues"][:6]))
    source = compile_for_wood(name, spec, units=spec["units"], previous_wood=old).encode()
    job = parse(tomllib.loads(source.decode()))
    require(len(job.pieces) == check["piece_count"], "The compiled stock differs from the proposed program.")
    signature = dict(state=state, proposal=proposal, source=records.sha(source))
    digest = records.sha(json.dumps(signature, sort_keys=True, allow_nan=False).encode())
    if save:
        require(preview == digest, "Preview is stale. Review the current project and exact wood program again.")
        projects.mkdir(exist_ok=True)
        records.regular(projects, True)
    # A save stages on the destination filesystem so renames can be atomic.
    with TemporaryDirectory(prefix=".wood-", dir=projects if save else None) as tmp:
        stage = Path(tmp) / name
        core.new_project("wood", name, base=Path(tmp), units=spec["units"], family="workshop")
        (stage / "design.toml").write_bytes(source)
        for key in ("intent.json", "src/cutting.toml"):
            if key in inputs:
                (stage / key).write_bytes(inputs[key])
        cfg = cutting.options(stage, {}, kind="wood")
        if any(p.stock == "board" for p in job.pieces):
            stock_plan.check_pieces(cfg, job.pieces, board_trim_mm=cfg.get("board_trim_mm", cfg["trim_mm"]))
        revision, report = build(stage)
        require(validate(stage) == (revision, report), "Staged wood revision did not validate.")
        rec = records.read(stage, revision.name)
        contract = intent.current(stage)
        assessment = intent.evaluate(rec, contract) if contract is not None else None
        if assessment:
            require(assessment["ok"], "Correction required. " + " ".join(assessment["corrections"][:4]))
        plan_dir, plan = cutting.build(stage)
        require(cutting.validate(stage) == (plan_dir, plan), "Staged cut plan did not validate.")
        result = _summary(rec, job, plan_dir, plan, cfg, assessment, before, old)
        result.update(action="save" if save else "preview", preview_sha256=digest,
                      previous_source_sha256=state.get("design.toml"))
        if inspect is not None:
            result.update(inspect(rec))
        if write is not None:
            from ..packet import write_packet

            path = Path(write)
            packet, _ = write_packet(stage, revision.name)
            shutil.copytree(packet, path)
            result["directory"] = core.public_path(path)
        if save:
            _publish(root, state, stage, revision, plan_dir)
            result.update(rec.identity(), cutting_revision=plan_dir.name)
        else:
            require(_snapshot(root, name)[0] == state, "Project changed during preview. Preview again.")
        return result
