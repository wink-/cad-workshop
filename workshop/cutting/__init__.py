"""Reproducible stock allocation for checked building, cabinet and wood revisions."""

import csv
import io
import json
import math
import re
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core
from ..apps import ROOT
from ..parts.catalog import require
from ..review import records
from . import packing
from .packing import TICKS, Piece, mm, ticks
from .view import dim, labels, render, render_mixed
from .wood import budget

DEFAULTS = ROOT / "examples/cutting/cutting.toml"
FILES = (
    "cutting.html",
    "labels.html",
    "shop.csv",
    "stock.csv",
    "offcuts.csv",
    "settings.json",
)
WOOD_FILES = FILES + ("shopping.csv",)


def price(value):
    require(
        type(value) in (int, float) and 0 <= value <= 1e9,
        "Expected a nonnegative unit price",
    )
    return Decimal(str(value))


_CUTTING_IN_KEYS = {
    "kerf_in": "kerf_mm",
    "trim_in": "trim_mm",
    "board_trim_in": "board_trim_mm",
    "sheet_trim_in": "sheet_trim_mm",
    "sheet_size_in": "sheet_size_mm",
    "sheet_sizes_in": "sheet_sizes_mm",
    "board_lengths_in": "board_lengths_mm",
}


def _scale_cutting_in(val, *, nested=False):
    if nested:
        require(
            isinstance(val, list),
            "Expected each sheet_sizes_in entry as [grain length, cross length]",
        )
        return [_scale_cutting_in(item) for item in val]
    require(
        type(val) in (int, float) and math.isfinite(val),
        "Stock dimensions must be numbers",
    )
    return round(val * 25.4, 6)


def _convert_cutting_in(key, val):
    if key in ("kerf_in", "trim_in", "board_trim_in", "sheet_trim_in"):
        require(
            type(val) in (int, float) and math.isfinite(val),
            f"{key} must be a number",
        )
        return round(val * 25.4, 6)
    require(isinstance(val, list), f"Expected {key} list")
    return [_scale_cutting_in(item, nested=(key == "sheet_sizes_in")) for item in val]


def default_options(kind, design_units):
    """Use the same raw-stock allowances in the program check and the shop planner."""
    defaults = DEFAULTS.with_name("wood.toml") if kind == "wood" else DEFAULTS
    cfg = tomllib.loads(defaults.read_text(encoding="utf8"))
    if kind == "wood" and design_units == "in":
        cfg.update(
            kerf_mm=3.175,
            trim_mm=6.35,
            sheet_size_mm=[2438.4, 1219.2],
            board_lengths_mm=[2438.4, 3048.0, 3657.6],
        )
    return cfg


def options(folder, overrides, *, kind=None, combined=None):
    design = folder / "design.toml"
    design_data = {}
    available = None
    if design.is_file():
        design_data = tomllib.loads(
            records.regular(design).read_text(encoding="utf-8-sig")
        )
        if kind is None:
            kind = design_data.get("kind")
    cfg = default_options(kind, design_data.get("units"))
    src = folder / "src"
    if src.exists() or src.is_symlink():
        path = records.regular(src, True) / "cutting.toml"
        if path.exists() or path.is_symlink():
            user = tomllib.loads(records.regular(path).read_text(encoding="utf-8-sig"))
            allowed = (
                set(cfg.keys())
                | {"sheet_sizes_mm", "board_trim_mm", "sheet_trim_mm"}
                | ({"rough_lengths_mm"} if kind == "wood" else set())
                | set(_CUTTING_IN_KEYS)
            )
            require(not (user.keys() - allowed), "Unexpected cutting settings")
            converted = {}
            for key, val in user.items():
                if key in _CUTTING_IN_KEYS:
                    mm_key = _CUTTING_IN_KEYS[key]
                    require(
                        mm_key not in user,
                        f"Specify either {key} or {mm_key}, not both",
                    )
                    converted[mm_key] = _convert_cutting_in(key, val)
                else:
                    converted[key] = val
            # Custom base rates must not inherit sample per-group prices.
            cfg["prices"] = {}
            cfg.update(converted)
            available = converted.get("board_lengths_mm")
    cfg.update(overrides)
    if "rough_lengths_mm" in cfg:
        rough = cfg["rough_lengths_mm"]
        require(kind == "wood" and isinstance(rough, dict), "Expected a wood rough-length table.")
        for uid, length in rough.items():
            core.valid_name(uid)
            require(type(length) in (float, int) and 0 < length <= 10000,
                    f"Invalid rough length for {uid}.")
    require(type(cfg["rotate"]) is bool, "rotate must be true or false")
    require(
        isinstance(cfg["currency"], str) and re.fullmatch("[A-Z]{3}", cfg["currency"]),
        "Use a three-letter currency code",
    )
    require(isinstance(cfg["prices"], dict), "Expected a prices table")
    for rate in (cfg["board_per_m3"], cfg["sheet_each"], *cfg["prices"].values()):
        price(rate)
    for key in ("kerf_mm", "trim_mm"):
        require(type(cfg[key]) in (int, float), f"{key} must be a number")
        ticks(cfg[key], zero=True)
    for key in ("board_trim_mm", "sheet_trim_mm"):
        if key in cfg:
            require(type(cfg[key]) in (int, float), f"{key} must be a number")
            ticks(cfg[key], zero=True)
    sizes = cfg["sheet_size_mm"]
    lengths = cfg["board_lengths_mm"]
    require(
        isinstance(sizes, list) and len(sizes) == 2,
        "Expected sheet_size_mm = [grain length, cross length]",
    )
    require(
        isinstance(lengths, list) and 1 <= len(lengths) <= 32,
        "Provide 1 to 32 available board lengths",
    )
    for n in sizes + lengths:
        require(type(n) in (int, float), "Stock dimensions must be numbers")
        ticks(n)
    if kind == "wood":
        from ..wood import params, stock_plan

        def limits(data, sections=None):
            if not data.keys() & {"board_lengths_in", "board_lengths_mm", "board_rules"}:
                return {}
            plan = stock_plan.read(params.normalize(data))
            if sections is not None and "board_rules" in plan:
                plan["board_rules"] = [rule for rule in plan["board_rules"]
                                       if tuple(rule["section_mm"]) in sections]
            return stock_plan.restrict(plan, overrides.get("board_lengths_mm", available))

        if combined is None:
            cfg.update(limits(design_data))
        else:
            # The lead shop supplies prices, trim and actual availability.
            # Its design-specific restrictions belong only to its own pieces.
            sections = defaultdict(set)
            for row in combined.table("cut-list.csv"):
                name = row["id"].partition("/")[0]
                sections[name].add(tuple(sorted((float(row["face_mm"]), float(row["depth_mm"])))))
            plans = {}
            for rec in combined._recs:
                name = rec.folder.name
                if name in sections and (plan := limits(rec.data, sections[name])):
                    plans[name] = plan
            if plans:
                cfg["project_board_plans"] = plans
    if "sheet_sizes_mm" in cfg:
        extra = cfg["sheet_sizes_mm"]
        require(
            isinstance(extra, list) and 1 <= len(extra) <= 16,
            "Provide 1 to 16 sheet_sizes_mm entries",
        )
        for pair in extra:
            require(
                isinstance(pair, list) and len(pair) == 2,
                "Expected each sheet_sizes_mm entry as [grain length, cross length]",
            )
            for n in pair:
                require(type(n) in (int, float), "Stock dimensions must be numbers")
                ticks(n)
    return cfg


def _sheet_sizes(cfg):
    if "sheet_sizes_mm" in cfg:
        return [tuple(map(ticks, pair)) for pair in cfg["sheet_sizes_mm"]]
    return [tuple(map(ticks, cfg["sheet_size_mm"]))]


def schedule(rec, cfg, *, sheet=None):
    require(
        rec.kind in ("cabinet", "building", "wood"),
        "Cut planning needs a cabinet, wood or building revision",
    )
    is_sheet = rec.kind == "cabinet" if sheet is None else sheet
    items = {}
    rates = {}
    sections = {}
    groups = defaultdict(list)
    for row in rec.table("panels.csv" if is_sheet else "cut-list.csv"):
        uid = row["id"]
        require(uid and uid not in items, "Duplicate or empty piece ID")
        if rec.kind == "wood":
            require(row["material"].strip(), f"Missing material for {uid}")
            if not is_sheet:
                require(
                    ticks(row["long_mm"]) == ticks(row["short_mm"])
                    and ticks(row["start_deg"], zero=True)
                    == ticks(row["end_deg"], zero=True)
                    == 0,
                    f"Expected square-ended wood blank for {uid}",
                )
                row = dict(
                    row,
                    start_off_square_deg=row["start_deg"],
                    end_off_square_deg=row["end_deg"],
                )
        items[uid] = row
        if is_sheet:
            group = f"{row['material']} {dim(ticks(row['thickness_mm']))} mm"
            require(
                row["grain"] in ("width", "height", "none"), f"Invalid grain on {uid}"
            )
            piece = Piece(
                uid,
                group,
                ticks(row["width_mm"]),
                ticks(row["height_mm"]),
                row["grain"],
            )
            unit = price(cfg["sheet_each"])
        else:
            face, depth = ticks(row["face_mm"]), ticks(row["depth_mm"])
            group = (
                f"{row['material']} {dim(face)} x {dim(depth)} mm"
                if rec.kind == "wood"
                else f"Timber {mm(face):g} x {mm(depth):g} mm"
            )
            require(
                sections.setdefault(group, (face, depth)) == (face, depth),
                "Ambiguous section in takeoff",
            )
            # Parallel plumb cuts offset the two rafter edges by depth × pitch / 12.
            # Reserve a square-ended blank, without relying on shared angled cuts.
            extra = 0
            if rec.kind == "building" and row.get("role") == "rafter":
                extra = math.ceil(depth * Decimal(str(rec.report["pitch"])) / 12)
            finished = ticks(row["long_mm"])
            if rec.kind == "wood" and uid in cfg.get("rough_lengths_mm", {}):
                extra = ticks(cfg["rough_lengths_mm"][uid]) - finished
                require(extra >= 0, f"Rough blank shorter than the finished board {uid}.")
            piece = Piece(uid, group, finished + extra)
            unit = price(cfg["board_per_m3"]) * face * depth / (1000 * TICKS) ** 2
        groups[group].append(piece)
        rates[group] = price(cfg["prices"][group]) if group in cfg["prices"] else unit
    if rec.kind == "wood" and not is_sheet:
        require(set(cfg.get("rough_lengths_mm", {})) <= items.keys(),
                "Unknown board in rough_lengths_mm. Check the cut list IDs.")
    require(groups or rec.kind == "wood", "Empty cut schedule")
    if rec.kind == "building":
        takeoff = {
            row["material"]: Decimal(row["net"])
            for row in rec.table("takeoff.csv")
            if row["unit"] == "m"
        }
        require(takeoff.keys() == groups.keys(), "Stock sections differ from takeoff")
        for label, pieces in groups.items():
            # CSV rounds long lengths to 0.00001 mm and takeoff to 0.00001 m.
            net = Decimal(sum(ticks(items[p.id]["long_mm"]) for p in pieces)) / (
                1000 * TICKS
            )
            require(
                abs(net - takeoff[label])
                <= Decimal("0.000005") + len(pieces) * Decimal("0.000000005"),
                f"Takeoff mismatch for {label}",
            )
    return items, groups, rates


def _table(rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    for row in rows[1:]:
        writer.writerow(
            {k: _safe(v) if isinstance(v, str) else v for k, v in row.items()}
        )
    return stream.getvalue().encode("utf8")


def _safe(text):
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text


@dataclass
class _Plan:
    stock: list
    items: dict
    shop: list
    rows: list
    remnants: list

    def extend(self, other):
        require(
            self.items.keys().isdisjoint(other.items),
            "Duplicate piece ID across boards and panels",
        )
        self.stock.extend(other.stock)
        self.items.update(other.items)
        # Retain a single header for each combined schedule.
        self.rows.extend(other.rows[1:])
        self.shop.extend(other.shop[1:])
        self.remnants.extend(other.remnants[1:])


def _board_lots(parts, row, cfg, trim):
    """Share stock only across compatible purchase lists for the same material and section."""
    section = tuple(sorted((ticks(row["face_mm"]), ticks(row["depth_mm"]))))

    def choices(plan):
        allowed = plan.get("board_lengths_mm", [])
        for rule in plan.get("board_rules", []):
            if tuple(map(ticks, rule["section_mm"])) == section:
                allowed = rule["lengths_mm"]
                break
        return tuple(sorted(set(map(ticks, allowed))))

    defaults = choices(cfg)
    plans = cfg.get("project_board_plans")
    if not plans:
        yield parts, defaults
        return
    permitted = {name: choices(plan) for name, plan in plans.items()}
    lots = defaultdict(list)
    for piece in parts:
        project = piece.id.partition("/")[0]
        lots[permitted.get(project, ())].append(piece)
    # Unrestricted pieces can use another project's permitted lengths. The
    # sample lengths are a fallback, never an implicit supplier restriction.
    constrained = [set(lengths) for lengths in lots if lengths]
    common = set.intersection(*constrained) if constrained else set(defaults)
    if common and max(common) >= max(p.w for p in parts) + 2 * trim:
        yield parts, sorted(common)
    else:
        for lengths, lot in sorted(lots.items()):
            yield lot, lengths or defaults


def _plan(rec, cfg, sheet):
    """Keep the board and sheet material balances in their native units."""
    items, groups, rates = schedule(rec, cfg, sheet=sheet)
    allowance = "rough_allowance" if cfg.get("rough_lengths_mm") else "plumb_allowance"
    trim = ticks(
        cfg.get("sheet_trim_mm" if sheet else "board_trim_mm", cfg["trim_mm"]),
        zero=True,
    )
    kerf = ticks(cfg["kerf_mm"], zero=True)
    sheet_candidates = _sheet_sizes(cfg)
    ref_sheet = tuple(map(ticks, cfg["sheet_size_mm"]))
    ref_area = ref_sheet[0] * ref_sheet[1]
    stock = []
    for _, parts in sorted(groups.items()):
        if sheet:
            result = packing.sheets(
                parts,
                ref_sheet,
                trim,
                kerf,
                cfg["rotate"],
                search=rec.kind == "wood",
                sizes=sheet_candidates,
            )
        else:
            result = []
            for lot, lengths in _board_lots(parts, items[parts[0].id], cfg, trim):
                boards = packing.boards(lot, lengths, trim, kerf, search=rec.kind == "wood")
                require(all(board.w in lengths for board in boards), "Unexpected board length in cut plan.")
                result.extend(boards)
        packing.verify(result, parts, kerf, cfg["rotate"])
        stock.extend(result)
    units = "m2" if sheet else "m"
    divisor = (1000 * TICKS) ** (2 if sheet else 1)
    shop = [
        [
            "stock",
            "slot",
            "id",
            "x_mm",
            "y_mm",
            "x_span_mm",
            "y_span_mm",
            "rotated_90",
            "grain",
            "host",
            "opening",
            "role",
            "long_mm",
            "short_mm",
            "start_off_square_deg",
            "end_off_square_deg",
        ]
    ]
    rows = [
        [
            "stock",
            "group",
            "x_mm",
            "y_mm",
            "unit",
            "gross",
            "used",
            allowance,
            "trim",
            "kerf",
            "offcuts",
            "price_basis",
            "rate",
            "cost",
            "currency",
        ]
    ]
    remnants = [["stock", "group", "x_mm", "y_mm", "x_span_mm", "y_span_mm"]]
    total = Decimal(0)
    for idx, s in enumerate(stock, 1):
        label = ("S" if sheet else "B") + f"{idx:03d}"

        def dims(box):
            return {
                "x_mm": mm(box.x),
                "y_mm": mm(box.y) if sheet else "",
                "x_span_mm": mm(box.w),
                "y_span_mm": mm(box.h) if sheet else "",
            }

        for slot, (uid, box, rotated) in enumerate(s.layouts, 1):
            src = items[uid]
            shop.append(
                {
                    "stock": label,
                    "slot": slot,
                    "id": uid,
                    **dims(box),
                    "rotated_90": "yes" if rotated else "no",
                    **{
                        k: src.get(k, "")
                        for k in (
                            "grain",
                            "host",
                            "opening",
                            "role",
                            "long_mm",
                            "short_mm",
                            "start_off_square_deg",
                            "end_off_square_deg",
                        )
                    },
                }
            )
        for rem in s.offcuts:
            remnants.append({"stock": label, "group": s.group, **dims(rem)})
        rate = rates[s.group]
        if sheet:
            sheet_cost = (
                rate
                if s.w * s.h == ref_area
                else rate * Decimal(s.w * s.h) / Decimal(ref_area)
            )
            cost = sheet_cost.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        else:
            cost = (rate * s.w / (1000 * TICKS)).quantize(
                Decimal(".01"), rounding=ROUND_HALF_UP
            )
        total += cost
        scheduled = (
            s.used
            if sheet
            else sum(ticks(items[uid]["long_mm"]) for uid, _, _ in s.layouts)
        )
        rows.append(
            {
                "stock": label,
                "group": s.group,
                "x_mm": mm(s.w),
                "y_mm": mm(s.h) if sheet else "",
                "unit": units,
                "gross": s.w * s.h / divisor,
                "used": scheduled / divisor,
                allowance: (s.used - scheduled) / divisor,
                "trim": (s.w * s.h - s.inner.area) / divisor,
                "kerf": sum(r.area for r in s.cuts) / divisor,
                "offcuts": sum(r.area for r in s.offcuts) / divisor,
                "price_basis": "sheet" if sheet else "m",
                "rate": rate,
                "cost": cost,
                "currency": cfg["currency"],
            }
        )
    gross = sum(x.w * x.h for x in stock)
    reserved = sum(x.used for x in stock)
    used = reserved if sheet else sum(ticks(item["long_mm"]) for item in items.values())

    def amount(value):
        return round(value / divisor, 8)

    report = {
        **rec.identity(),
        "format": "sheet" if sheet else "board",
        "unit": units,
        "pieces": len(items),
        "stock_count": len(stock),
        "currency": cfg["currency"],
        "estimated_cost": float(total),
        "gross": amount(gross),
        "used": amount(used),
        "utilization_percent": round(100 * used / gross, 2) if gross else None,
        "unused": amount(gross - used),
        allowance: amount(reserved - used),
        "kerf_loss": amount(sum(r.area for s in stock for r in s.cuts)),
        "trim_loss": amount(sum(s.w * s.h - s.inner.area for s in stock)),
        "offcuts": amount(sum(r.area for s in stock for r in s.offcuts)),
        "stock_groups": sorted(groups),
        "kerf_mm": cfg["kerf_mm"],
        "trim_mm": cfg["trim_mm"],
        "assumptions": "Budget estimate for stock only. Defaults are example prices. Verify stock, joints, blade, tolerances and costs before purchasing or cutting.",
    }
    return _Plan(stock, items, shop, rows, remnants), report


def dfm_warnings(rows, shop_rows):
    """Advisory cut-plan manufacturability warnings (orphan low-yield SKUs and tight board margins)."""
    warnings = []
    board_rows = [row for row in rows if row.get("unit") == "m"]
    if not board_rows:
        return warnings
    pieces_by_stock = defaultdict(int)
    for row in shop_rows:
        pieces_by_stock[row["stock"]] += 1

    # 1. LOW_YIELD_ORPHAN_STOCK: single board of a unique width feeding <=2 pieces at <55% yield.
    by_group = defaultdict(list)
    for row in board_rows:
        by_group[row["group"]].append(row)
    if len(by_group) >= 2:
        for group, grp_rows in sorted(by_group.items()):
            if len(grp_rows) != 1:
                continue
            row = grp_rows[0]
            gross = float(row["gross"])
            used = float(row["used"])
            if gross <= 0:
                continue
            util = used / gross
            piece_count = pieces_by_stock.get(row["stock"], 0)
            if piece_count <= 2 and util < 0.55:
                warnings.append(
                    records.finding(
                        "LOW_YIELD_ORPHAN_STOCK",
                        group,
                        {
                            "stock": row["stock"],
                            "group": group,
                            "pieces": piece_count,
                            "utilization_percent": round(util * 100, 1),
                            "length_mm": row["x_mm"],
                        },
                        f"Unique board width {group} ({row['stock']}) feeds only {piece_count} piece(s) at {util * 100:.1f}% yield; consider consolidating with another board width in the design.",
                    )
                )

    # 2. TIGHT_BOARD_END_MARGIN: linear board with <25.4 mm (1 in) total slack (trim + offcut).
    tight = []
    for row in board_rows:
        slack_mm = (float(row["trim"]) + float(row["offcuts"])) * 1000.0
        if slack_mm < 25.4 - 1e-6:
            tight.append(
                {
                    "stock": row["stock"],
                    "group": row["group"],
                    "length_mm": row["x_mm"],
                    "total_end_slack_mm": round(slack_mm, 2),
                }
            )
    if tight:
        summary = ", ".join(
            f"{t['stock']} ({t['total_end_slack_mm']:.1f} mm / {t['total_end_slack_mm'] / 25.4:.2f} in)"
            for t in tight[:6]
        )
        if len(tight) > 6:
            summary += f" (+{len(tight) - 6} more)"
        warnings.append(
            records.finding(
                "TIGHT_BOARD_END_MARGIN",
                "boards",
                tight,
                f"Tight total end margin (<25.4 mm / 1 in) on {summary}; retail boards often run slightly short or have end-checks—allow more trim slack or step up a length.",
            )
        )
    return warnings


def layouts(rec, cfg, *, passes=None, legacy_prices=False):
    files = {}
    default_units = (
        "in"
        if (rec.data.get("units") == "in" or rec.data.get("_imperial_clearances"))
        else "mm"
    )
    if rec.kind == "wood":
        plan, boards = _plan(rec, cfg, False)
        panels, sheets = _plan(rec, cfg, True)
        plan.extend(panels)
        if passes is not None:
            # Preserve the planner's split order, including shortened edge losses.
            # Boards are linear. Their cross section comes from the checked blank.
            for row, stock in zip(plan.rows[1:], plan.stock, strict=True):
                sheet = row["unit"] == "m2"
                bounds = (mm(stock.inner.x), mm(stock.inner.y), mm(stock.inner.w),
                          mm(stock.inner.h) if sheet else None)
                for (uid, axis), box in zip(stock.cut_owners, stock.cuts, strict=True):
                    passes.append((row["stock"], uid, axis, mm(box.x), mm(box.y),
                                   mm(box.w), mm(box.h) if sheet else None, bounds))
        shopping, report = budget(rec, cfg, plan.items, plan.rows[1:], boards, sheets)
        report["warnings"] = dfm_warnings(plan.rows[1:], plan.shop[1:])
        files["shopping.csv"] = _table(shopping)
        page = render_mixed(
            rec.folder.name,
            report,
            plan.stock,
            plan.rows[1:],
            plan.items,
            shopping[1:],
            default_units=default_units,
            legacy=legacy_prices,
        )
    else:
        plan, report = _plan(rec, cfg, rec.kind == "cabinet")
        report["warnings"] = dfm_warnings(plan.rows[1:], plan.shop[1:])
        page = render(
            rec.folder.name,
            report,
            plan.stock,
            plan.rows[1:],
            plan.items,
            default_units=default_units,
        )
    files.update(
        {
            "labels.html": labels(
                rec.folder.name,
                report,
                plan.stock,
                plan.rows[1:],
                plan.items,
                default_units=default_units,
            ).encode("utf8"),
            "shop.csv": _table(plan.shop),
            "stock.csv": _table(plan.rows),
            "offcuts.csv": _table(plan.remnants),
            "settings.json": (
                json.dumps(cfg, indent=2, sort_keys=True) + "\n"
            ).encode(),
            "cutting.html": page.encode("utf8"),
        }
    )
    return files, report


def build(folder, *, kerf_mm=None, trim_mm=None):
    rec = records.read(folder)
    flags = {
        k: v
        for k, v in {"kerf_mm": kerf_mm, "trim_mm": trim_mm}.items()
        if v is not None
    }
    files, report = layouts(rec, options(folder, flags, kind=rec.kind))
    report.update(overrides=flags, sha256={k: records.sha(v) for k, v in files.items()})
    out = folder / "out"
    dest = out / datetime.now(UTC).strftime("cutting-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / "plan"
        stage.mkdir()
        for name, blob in files.items():
            (stage / name).write_bytes(blob)
        (stage / "checks.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf8"
        )
        _verify(stage, files, report)
        require(not dest.exists() and not dest.is_symlink(), "Cutting output exists")
        stage.rename(dest)
    return dest, report


class _CombinedRecord:
    """Adapter presenting multiple checked wood revisions as one combined cut schedule."""

    def __init__(self, recs, *, exclude_materials=()):
        self.kind = "wood"
        self.folder = recs[0].folder
        self.directory = recs[0].directory
        self._recs = list(recs)
        excluded = {m.strip().lower() for m in exclude_materials if m and m.strip()}
        self._excluded = excluded
        self._tables = {"panels.csv": [], "cut-list.csv": [], "hardware.csv": []}
        self.excluded_panels = 0
        self.excluded_boards = 0
        kept_pieces = set()
        pending = []
        currency = recs[0].data.get("currency")
        for rec in recs:
            require(
                rec.kind == "wood",
                f"Combined cut planning requires wood projects ({rec.folder.name} is {rec.kind})",
            )
            require(
                rec.data.get("currency") == currency,
                f"Combined projects must share the same currency ({rec.folder.name}: {rec.data.get('currency')} != {currency})",
            )
            prefix = f"{rec.folder.name}/"
            for row in rec.table("panels.csv"):
                if row.get("material", "").strip().lower() in excluded:
                    self.excluded_panels += 1
                    continue
                uid = prefix + row["id"]
                kept_pieces.add(uid)
                self._tables["panels.csv"].append(dict(row, id=uid))
            for row in rec.table("cut-list.csv"):
                if row.get("material", "").strip().lower() in excluded:
                    self.excluded_boards += 1
                    continue
                uid = prefix + row["id"]
                kept_pieces.add(uid)
                self._tables["cut-list.csv"].append(dict(row, id=uid))
            for row in rec.table("hardware.csv"):
                pref_piece = prefix + row["piece"]
                if pref_piece not in kept_pieces:
                    continue
                if row.get("mate"):
                    row = dict(row, mate=prefix + row["mate"])
                    if row["mate"] not in kept_pieces:
                        continue
                self._tables["hardware.csv"].append(
                    dict(row, id=prefix + row["id"], piece=pref_piece)
                )
            pending.extend(r for r in rec.data.get("connections", []) if r.get("count") == "unknown"
                           and prefix + r["piece"] in kept_pieces and prefix + r["mate"] in kept_pieces)
        self.data = {"currency": currency, "units": recs[0].data.get("units", "mm")}
        if pending:
            self.data["connections"] = pending
        self.report = {}
        self.sources = [
            {
                "name": r.folder.name,
                "revision": r.directory.name,
                "source_sha256": r.identity()["source_sha256"],
                "record_sha256": r.digest,
            }
            for r in recs
        ]
        self.digest = records.sha(json.dumps(self.sources, sort_keys=True).encode("utf8"))

    def table(self, name):
        return list(self._tables[name])

    def identity(self):
        return {
            "kind": "wood",
            "revision": "combined-" + self.folder.name,
            "source_sha256": self.digest,
            "record_sha256": self.digest,
        }


def combine(folders, *, output=None, kerf_mm=None, trim_mm=None, exclude_materials=()):
    """Nest multiple checked wood projects onto shared sheets and boards."""
    require(len(folders) >= 2, "Provide at least two wood projects to combine")
    seen = set()
    recs = []
    for folder in folders:
        resolved = Path(folder).resolve()
        require(resolved not in seen, f"Duplicate project in combined cut plan: {resolved.name}")
        seen.add(resolved)
        recs.append(records.read(folder))
    flags = {
        k: v
        for k, v in {"kerf_mm": kerf_mm, "trim_mm": trim_mm}.items()
        if v is not None
    }
    combined_rec = _CombinedRecord(recs, exclude_materials=exclude_materials)
    cfg = options(folders[0], flags, kind="wood", combined=combined_rec)
    rough = {}
    for rec in recs:
        entries = options(rec.folder, flags, kind="wood").get("rough_lengths_mm", {})
        if entries:
            materials = {row["id"]: row["material"] for row in rec.table("cut-list.csv")}
            require(entries.keys() <= materials.keys(), "Unknown board in rough_lengths_mm.")
            rough.update({f"{rec.folder.name}/{uid}": length for uid, length in entries.items()
                          if materials[uid].strip().lower() not in combined_rec._excluded})
    if rough or "rough_lengths_mm" in cfg:
        cfg["rough_lengths_mm"] = rough
    files, report = layouts(combined_rec, cfg)
    report.update(
        overrides=flags,
        combined_projects=combined_rec.sources,
        excluded_materials=sorted(combined_rec._excluded),
        excluded_panels=combined_rec.excluded_panels,
        excluded_boards=combined_rec.excluded_boards,
        sha256={k: records.sha(v) for k, v in files.items()},
    )
    if output is not None:
        dest = Path(output)
        parent = dest.parent
        parent.mkdir(parents=True, exist_ok=True)
    else:
        parent = folders[0] / "out"
        dest = parent / datetime.now(UTC).strftime("cutting-combined-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=parent) as tmp:
        stage = Path(tmp) / "plan"
        stage.mkdir()
        for name, blob in files.items():
            (stage / name).write_bytes(blob)
        (stage / "checks.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf8"
        )
        _verify(stage, files, report)
        require(not dest.exists() and not dest.is_symlink(), "Cutting output exists")
        stage.rename(dest)
    return dest, report


def _verify(dest, files, report):
    expected = WOOD_FILES if report["kind"] == "wood" else FILES
    require(set(files) == set(expected), "Incomplete cutting outputs")
    for name in expected:
        require(
            records.regular(dest / name).read_bytes() == files[name],
            f"Cutting output changed: {name}",
        )
    require(
        json.loads(records.regular(dest / "checks.json").read_bytes()) == report,
        "Cutting report changed",
    )


def plan_inputs(rec, dest):
    """Resolve a saved plan against the checked revision and current stock settings."""
    previous = json.loads(records.regular(dest / "checks.json").read_bytes())
    flags = previous.get("overrides") if isinstance(previous, dict) else None
    require(
        isinstance(flags, dict) and flags.keys() <= {"kerf_mm", "trim_mm"},
        "Invalid cutting overrides",
    )
    require(
        previous.get("record_sha256") == rec.digest
        and previous.get("revision") == rec.directory.name,
        "Different build. Run cad cut again.",
    )
    return previous, options(rec.folder, flags, kind=rec.kind)


def verify_plan(rec, dest, previous, cfg, *, passes=None):
    """Replay the exact inputs just read, including any one-time allowances."""
    files, report = layouts(rec, cfg, passes=passes)
    report.update(overrides=previous["overrides"], sha256={k: records.sha(v) for k, v in files.items()})
    if rec.kind == "wood" and report.get("unpriced_hardware") and (
        previous.get("sha256", {}).get("cutting.html") != report["sha256"]["cutting.html"]
    ):
        # Old checkouts displayed unpriced fasteners as zero in the header.
        # Replay that precise header for earlier byte-checked plans only.
        files, _ = layouts(rec, cfg, legacy_prices=True)
        report["sha256"]["cutting.html"] = records.sha(files["cutting.html"])
    require(previous == report, "Cutting report changed")
    _verify(dest, files, report)
    return report


def validate(folder):
    rec = records.read(folder)
    builds = sorted(
        p
        for p in (folder / "out").iterdir()
        if re.fullmatch(r"cutting-\d{8}-\d{6}-\d{6}Z", p.name)
    )
    require(builds, "Run cad cut first")
    dest = records.regular(builds[-1], True)
    report = verify_plan(rec, dest, *plan_inputs(rec, dest))
    return dest, report


def register(sub):
    p = sub.add_parser(
        "cut",
        help="plan lumber and sheet stock for a checked building, cabinet or wood project",
    )
    p.add_argument("name")
    p.add_argument("--kerf-mm", type=float, help="override blade width for this plan")
    p.add_argument("--trim-mm", type=float, help="override edge trim per end or side")
    p.add_argument(
        "--with",
        dest="extra_projects",
        nargs="+",
        metavar="PROJECT",
        help="additional checked wood projects to nest onto shared sheets and boards",
    )
    p.add_argument(
        "--exclude-material",
        action="append",
        default=[],
        metavar="MATERIAL",
        help="exclude reference-only material (e.g. osb-7-16) from a combined cut plan",
    )
    p.add_argument(
        "--output",
        type=Path,
        help="output directory for a combined multi-project cut plan",
    )
    p.add_argument(
        "--check", action="store_true", help="verify the latest plan and its source"
    )
    p.add_argument("--json", action="store_true")


def run(args):
    folder = records.project(args.name)
    extras = getattr(args, "extra_projects", None) or []
    excluded = getattr(args, "exclude_material", None) or []
    output = getattr(args, "output", None)
    if args.check:
        require(
            args.kerf_mm is None and args.trim_mm is None,
            "--check uses the recorded overrides",
        )
        require(
            not extras and not excluded and output is None,
            "--check cannot be combined with --with, --exclude-material, or --output",
        )
        dest, report = validate(folder)
    elif extras:
        folders = [folder, *(records.project(n) for n in extras)]
        dest, report = combine(
            folders,
            output=output,
            kerf_mm=args.kerf_mm,
            trim_mm=args.trim_mm,
            exclude_materials=excluded,
        )
    else:
        require(
            not excluded and output is None,
            "--exclude-material and --output require --with for a combined cut plan",
        )
        dest, report = build(folder, kerf_mm=args.kerf_mm, trim_mm=args.trim_mm)
    if args.json:
        print(json.dumps(core.public_cli({"directory": dest, **report}), indent=2))
    elif report["format"] == "mixed":
        print(
            f"{report['pieces']} pieces from {report['boards']['stock_count']} boards and {report['sheets']['stock_count']} sheets, plus {report['hardware_count']} hardware items."
        )
        print(
            f"Estimated total {report['currency']} {report['estimated_cost']:.2f}.",
            report["assumptions"],
        )
        for w in report.get("warnings") or []:
            print(f"Warning [{w['code']}] ({w['location']}): {w['action']}")
        print(core.public_path(dest / "cutting.html"))
    else:
        print(
            f"{report['pieces']} pieces from {report['stock_count']} {report['format']}s at {report['utilization_percent']:.1f}% utilization."
        )
        print(
            f"Estimated stock cost {report['currency']} {report['estimated_cost']:.2f}.",
            report["assumptions"],
        )
        for w in report.get("warnings") or []:
            print(f"Warning [{w['code']}] ({w['location']}): {w['action']}")
        print(core.public_path(dest / "cutting.html"))
    return 0
