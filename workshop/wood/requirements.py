"""Independent wood-program targets retained in editable native designs.

Stock constraints refer to the original blanks. Distances and tier heights
refer to the assembled parts. Check both when parsing and again with the
labelled STEP extents, before a revision is published.
"""
from __future__ import annotations

import json
import re
import tomllib
from dataclasses import replace
from math import isfinite

from .. import core
from ..parts.catalog import require

TOL = 1e-5
TABLES = ("gaps", "cuts", "levels", "joints", "pockets", "materials")


def _name(value):
    require(isinstance(value, str), "Use a name for each wood requirement.")
    core.valid_name(value)
    return value


def _level_groups(pieces, role):
    """Group horizontal members by their supporting top plane, in mm."""
    groups = {}
    for p in pieces:
        if p.role != role:
            continue
        # A vertical back slat is not a shelf.
        if p.size[2] > min(p.size[:2]) + TOL:
            continue
        top = round(p.origin[2] + p.size[2], 6)
        z = next((k for k in groups if abs(k - top) <= TOL), top)
        groups.setdefault(z, []).append(p)
    return sorted(groups.items())


def level_targets(rows, pieces, scale):
    """Record explicit tier requirements, or retain unambiguous repeated decks."""
    if rows is None:
        rows = []
        for role in ("slat", "shelf", "shelf-slat"):
            groups = _level_groups(pieces, role)
            if len(groups) < 2 or not all(len(g) == len(groups[0][1]) for _, g in groups):
                continue
            # Edge-on screens and unrelated rails must not become shoe shelves.
            if role != "shelf" and len(groups[0][1]) < 2:
                continue
            if any(min(p.origin[2] for p in upper) <= z + TOL
                   for (z, _), (_, upper) in zip(groups, groups[1:])):
                continue
            rows.append(dict(role=role, count=len(groups), per_level=len(groups[0][1])))
    require(isinstance(rows, list) and len(rows) <= 32, "Use at most 32 level checks.")
    targets = []
    for row in rows:
        require(isinstance(row, dict) and {"role", "count"} <= row.keys() <=
                {"id", "role", "count", "per_level", "min_clearance"},
                "A level check needs a role, count and optional per_level or min_clearance.")
        role = _name(row["role"])
        target = dict(id=_name(row.get("id", role)), role=role)
        for key in ("count", "per_level"):
            if key in row:
                n = row[key]
                require(type(n) is int and 1 <= n <= 100, f"Use an integer from 1 to 100 for {key}.")
                target[key] = n
        if "min_clearance" in row:
            n = row["min_clearance"]
            require(type(n) in (float, int) and isfinite(n) and 0 <= n * scale <= 10000
                    and row["count"] > 1, "Give a nonnegative clearance between two or more levels.")
            target["min_clearance_mm"] = round(n * scale, 6)
        targets.append(target)
    require(len({r["id"] for r in targets}) == len(targets), "Use unique level check IDs.")
    return targets


def measure_levels(targets, pieces, issues):
    results = []
    for t in targets:
        groups = _level_groups(pieces, t["role"])
        counts = [len(g) for z, g in groups]
        clearances = [round(min(p.origin[2] for p in upper) - z, 6)
                      for (z, _), (_, upper) in zip(groups, groups[1:])]
        name = t["id"]
        if len(groups) != t["count"]:
            issues.append(f"{name} needs {t['count']} levels. Found {len(groups)}.")
        if "per_level" in t and any(n != t["per_level"] for n in counts):
            issues.append(f"{name} needs {t['per_level']} members per level. Found {counts}.")
        for i, gap in enumerate(clearances, 1):
            if gap < t.get("min_clearance_mm", 0) - TOL:
                issues.append(f"{name} levels {i} and {i+1} have {gap:g} mm clear. "
                              f"Need at least {t.get('min_clearance_mm', 0):g} mm.")
        results.append(dict(id=name, role=t["role"], count=len(groups), members=counts,
                            tops_mm=[z for z, g in groups], clearances_mm=clearances))
    return results


def _joint_target(row):
    # Basis is review status, not geometry. Changing an estimate to a confirmed
    # joint must not silently change the mate, pin pattern or engagement.
    return {k: v for k, v in row.items() if k not in ("basis", "unit_cost")}


def from_program(program, scale, gaps, levels, joints, pockets, pieces):
    from .program import _count, _vector

    tables = {}
    if gaps:
        tables["gaps"] = [
            {"id": r["id"], "between": r["between"],
             **(dict(relative_to=r["reference"], fraction=r["target_fraction"])
                if r["estimated"] else dict(size_mm=r["target_mm"]))}
            for r in gaps
        ]
    if "cuts" in program:
        tables["cuts"] = [
            dict(qty=_count(row["qty"], {}, "Cut quantity"),
                 size_mm=list(_vector(row["size"], {}, scale, "cut size")),
                 **({"material": row["material"]} if "material" in row else {}))
            for row in program["cuts"]
        ]
    if levels:
        tables["levels"] = levels
    # A complete cut list can still pass if two same-size parts swap species.
    # Unknown lumber is deliberately left unspecified.
    named = [dict(id=p.id, material=p.material) for p in pieces if p.material != "wood"]
    if named:
        tables["materials"] = named
    if joints:
        tables["joints"] = [_joint_target(row) for row in joints]
    if pockets:
        tables["pockets"] = [_joint_target(row) for row in pockets]
    return tables


def _rename(rows, before, after):
    require(isinstance(rows, list) and rows, "Use a non-empty list of wood requirements.")
    for row in rows:
        require(isinstance(row, dict) and after not in row, f"Use {before} for a native wood requirement.")
        yield {after if k == before else k: v for k, v in row.items()}


def _same(a, b):
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(_same(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if type(a) in (int, float):
        return type(b) in (int, float) and abs(a - b) <= TOL
    return a == b


def retain(layout, previous):
    """Bring forward the independent targets when a project draft omits them.

    Do not let a regenerated candidate revise the existing brief to fit itself.
    A deliberate change to a plan is made in the editable master first.
    """
    from . import stock_plan

    result = layout["requirements"]
    for key, old in previous.get("requirements", {}).items():
        if key == "cuts":
            if key in result:
                # The incoming program has already passed its own complete cuts.
                # Keep the previous schedule authoritative even if reordered.
                require(sum(r["qty"] for r in old) == sum(r["qty"] for r in result[key]),
                        "The number of blanks differs from the saved cut schedule.")
            result[key] = old
            continue
        group = result.setdefault(key, [])
        current = {row["id"]: row for row in group}
        for row in old:
            new = current.get(row["id"])
            if new is None:
                group.append(row)
            else:
                if key == "materials":
                    require(new["material"] == row["material"],
                            f"{row['id']} requires {row['material']}. Found {new['material']}.")
                if key == "levels":
                    require(new["count"] == row["count"],
                            f"{row['id']} needs {row['count']} levels. Found {new['count']}.")
                # A new minimum clearance can supplement an automatic tier count.
                require(all(k not in new or _same(new[k], v) for k, v in row.items()),
                        f"Changed saved {key} requirement {row['id']}. Check the original brief.")
                new.update(row)
    for key, old in stock_plan.read(previous).items():
        if key == "board_rules":
            # Independent section limits may be listed in any order.
            incoming = layout["purchase"].get(key, [])
            by_section = {tuple(row["section_mm"]): row for row in incoming}
            for row in old:
                new = by_section.get(tuple(row["section_mm"]))
                require(not new or _same(row, new),
                        "Purchase lengths differ from the saved plan. Check the original stock rules.")
                if new is None:
                    incoming.append(row)
            layout["purchase"][key] = incoming
            continue
        require(key not in layout["purchase"] or _same(old, layout["purchase"][key]),
                "Purchase lengths differ from the saved plan. Check the original stock rules.")
        layout["purchase"][key] = old


def check_history(folder, data):
    """Refuse accidental deletion of native targets before publishing another build.

    Deliberate corrections to the values in the editable master stay possible.
    Automated replacements additionally keep the exact earlier values via retain().
    """
    from ..review import records

    out = folder / "out"
    if not out.exists():
        return
    records.regular(out, True)
    latest = max((p for p in out.iterdir()
                  if re.fullmatch(r"wood-\d{8}-\d{6}-\d{6}Z", p.name)), default=None)
    if latest is None:
        return
    source = records.regular(records.regular(latest, True) / "design.toml")
    summary = json.loads(records.regular(latest / "checks.json").read_bytes())
    require(records.file_sha(source) == summary.get("sha256", {}).get("design.toml"),
            "The previous wood master differs from its recorded revision.")
    old = tomllib.loads(source.read_text(encoding="utf-8-sig"))
    if not old.get("requirements"):
        return
    saved = old["requirements"]
    current = data.get("requirements", {})
    for key, rows in saved.items():
        if key == "cuts":
            require(current.get(key), "Saved cut requirements are missing. Restore the original cut schedule.")
            continue
        ids = {r["id"] for r in current.get(key, [])}
        lost = [r["id"] for r in rows if r["id"] not in ids]
        require(not lost, f"Missing saved {key} requirements: {', '.join(lost[:5])}. "
                          "Restore the targets or use a new project for a different brief.")
    if "board_lengths_in" in old or "board_lengths_mm" in old:
        require(data.get("board_lengths_mm"),
                "Saved purchase lengths are missing. Restore the stock limits before rebuilding.")
    if old.get("board_rules"):
        from . import params, stock_plan

        prior = stock_plan.read(params.normalize(old))
        current = stock_plan.read(data)
        sections = {tuple(row["section_mm"]) for row in current.get("board_rules", [])}
        for row in prior["board_rules"]:
            a, b = row["section_mm"]
            require((a, b) in sections,
                    f"Missing saved purchase lengths for {a:g} × {b:g} mm stock. Restore its board rule.")


def _check_pairs(rows, present, label, issues):
    require(isinstance(rows, list) and 1 <= len(rows) <= 200, "Use 1 to 200 joint checks.")
    by_id = {r["id"]: r for r in present}
    seen = set()
    for row in rows:
        require(isinstance(row, dict) and {"id", "piece", "mate"} <= row.keys(),
                "Specify the joint ID, piece and receiving mate.")
        name = _name(row["id"])
        require(name not in seen, f"Duplicate {label} requirement {name}.")
        seen.add(name)
        actual = by_id.get(name)
        pair = f"{_name(row['piece'])} to {_name(row['mate'])}"
        if actual is None:
            issues.append(f"Missing {label} {name} from {pair}.")
            continue
        expected, measured = _joint_target(row), _joint_target(actual)
        changed = [k for k, v in expected.items() if not _same(v, measured.get(k))]
        changed.extend(sorted(measured.keys() - expected.keys()))
        if changed:
            issues.append(f"Check {label} {name} from {pair}. Changed {', '.join(changed)}.")


def verify(job, data, *, boxes=None):
    """Verify the original measurements, never recomputing targets from the edited candidate."""
    from .program import _cuts, _gaps

    tables = data.get("requirements", {})
    require(isinstance(tables, dict) and tables.keys() <= set(TABLES), "Unknown wood requirement table.")
    if not tables:
        return {}
    require(data.get("frame") == "explicit", "Wood requirements need an explicit frame.")
    pieces = job.pieces
    if boxes is not None:
        pieces = [replace(p, origin=tuple(boxes[p.id].min), size=tuple(boxes[p.id].size)) for p in pieces]
    issues, result = [], {}
    if "gaps" in tables:
        rows = list(_rename(tables["gaps"], "size_mm", "size"))
        result["gaps"] = _gaps(rows, pieces, 1, issues)
    if "cuts" in tables:
        rows = list(_rename(tables["cuts"], "size_mm", "size"))
        _cuts(job.pieces, rows, 1, issues)
        result["cut_rows"] = len(rows)
    if "materials" in tables:
        rows = tables["materials"]
        require(isinstance(rows, list) and 1 <= len(rows) <= 100, "Give 1 to 100 part material requirements.")
        actual, seen = {p.id: p.material for p in pieces}, set()
        for row in rows:
            require(isinstance(row, dict) and row.keys() == {"id", "material"},
                    "Specify the required part ID and material.")
            pid, material = _name(row["id"]), _name(row["material"])
            require(pid not in seen, f"Duplicate material requirement for {pid}.")
            seen.add(pid)
            if actual.get(pid) != material:
                issues.append(f"{pid} requires {material}. Found {actual.get(pid, 'no matching piece')}.")
        result["materials"] = len(rows)
    if "levels" in tables:
        levels = level_targets(list(_rename(tables["levels"], "min_clearance_mm", "min_clearance")), pieces, 1)
        result["levels"] = measure_levels(levels, pieces, issues)
    for name, key, label in (("joints", "connections", "joint"), ("pockets", "pocket_holes", "pocket group")):
        if name in tables:
            _check_pairs(tables[name], data.get(key, []), label, issues)
            result[name] = len(tables[name])
    if "joints" in tables:
        from .connections import check_dowels

        pairs = check_dowels(job)
        if pairs:
            result["dowel_pairs"] = len(pairs)
    require(not issues, "Wood requirements failed. " + " ".join(issues[:5]))
    return result
