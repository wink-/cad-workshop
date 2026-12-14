"""Regenerate bounded answers in isolation and measure the verified exports."""

import base64
import math
import tomllib
from collections import defaultdict
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, cutting
from ..app.dimensions import change
from ..cutting.packing import Rect, ticks
from ..parts.catalog import require
from ..review import records
from .suite import CONTROL, PANELS, TAKEOFF, TASKS, sources


def numeric(value):
    return (
        type(value) in (int, float) and abs(value) <= 1000000 and math.isfinite(value)
    )


def matches(actual, target, tol=0.001):
    if isinstance(target, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(target)
            and all(matches(x, y, tol) for x, y in zip(actual, target))
        )
    if numeric(target):
        return numeric(actual) and abs(actual - target) <= tol + 1e-10
    return type(actual) is type(target) and actual == target


class Evidence:
    def __init__(self):
        self.checks = []
        self.drawing = None

    def check(self, label, actual, target=True, *, shop=False):
        self.checks.append(
            {
                "axis": "manufacturability" if shop else "accuracy",
                "label": label,
                "actual": actual,
                "expected": target,
                "passed": matches(actual, target),
            }
        )

    def shop(self, label, actual, target=True):
        self.check(label, actual, target, shop=True)


def source(key, data, raw):
    """Only adjust fixed, numeric fields. Agents supply no file names, CAD scripts or expressions."""
    require(isinstance(data, dict) and data, "No answer supplied.")
    if key == "audit":
        require(len(data) <= 12, "Too many audit findings.")
        for name, pair in data.items():
            require(
                len(name) <= 40
                and isinstance(pair, list)
                and len(pair) == 2
                and all(numeric(n) for n in pair),
                "Each audit finding needs observed and corrected mm.",
            )
        return raw
    require(
        data.keys() == CONTROL[key].keys(), f"Use the supplied {key} answer fields."
    )
    if key == "cabinet":
        return raw
    if key == "shed":
        require(
            type(data["cuts"]) is int and 0 <= data["cuts"] <= 10000,
            "Supply an integer cut count.",
        )
        require(
            isinstance(data["takeoff"], dict)
            and data["takeoff"].keys() <= TAKEOFF.keys(),
            "Unexpected takeoff rows.",
        )
        for row in data["takeoff"].values():
            require(
                isinstance(row, list)
                and len(row) == 2
                and all(numeric(n) for n in row),
                "Each takeoff row needs [net, with allowance].",
            )
    prefix = {
        "plate": "dimensions.",
        "enclosure": "parameters.",
        "shed": "building.",
        "plan": "",
    }[key]
    for field in CONTROL[key]:
        if field in ("cuts", "takeoff"):
            continue
        n = data[field]
        require(
            numeric(n) and 0 <= n <= 500,
            f"Expected a number between 0 and 500 for {field}.",
        )
        raw = change(raw, prefix + field, str(n))
    return raw


def solids(e, rec):
    c = rec.report["checks"]
    e.shop("Reopened STEP solids", c["step"]["solids"], 1)
    for kind in ("3mf", "stl"):
        e.shop(
            kind.upper() + " closed mesh and through holes",
            [c[kind]["edge_pairing"], c[kind]["verified_bores"]],
            ["passed", 4],
        )


def plate(e, rec, answer):
    r = rec.report
    for key, x, y in zip(
        ("Width", "Depth", "Thickness"), r["envelope_mm"], [96, 60, 6]
    ):
        e.check(key + " (mm)", x, y)
    e.check("Corner radius (mm)", rec.data["dimensions"]["corner_mm"], 6)
    holes = rec.table("bores.csv")
    for axis, goal in (("x", [-36, -36, 36, 36]), ("y", [-18, -18, 18, 18])):
        e.check(
            axis.upper() + " centers (mm)",
            sorted(float(h[axis + "_mm"]) for h in holes),
            goal,
        )
    e.check("M4 clearances (mm)", r["target_bores_mm"], [4.5] * 4)
    e.shop("Minimum web meets print profile", r["min_wall_mm"] >= r["required_wall_mm"])
    solids(e, rec)


def enclosure(e, rec, answer):
    r = rec.report
    width, depth, height = r["envelope_mm"]
    for key, goal in CONTROL["enclosure"].items():
        e.check(key + " (mm)", r["parameters"][key], goal)
    bores = list(r["through_bores"].values())
    centers = sorted(
        [round(b["xy"][0] - width / 2, 5), round(b["xy"][1] - depth / 2, 5)]
        for b in bores
    )
    e.shop(
        "PCB mounting centers (mm)",
        centers,
        [[-40, -25], [-40, 25], [40, -25], [40, 25]],
    )
    e.shop(
        "Board clearance (mm)",
        [(width - 90) / 2 - answer["wall"], (depth - 60) / 2 - answer["wall"]],
        [2.6, 2.6],
    )
    e.shop("Clear headroom (mm)", height - max(b["rims_z"][1] for b in bores) - 14, 2)
    e.shop(
        "Boss webs meet print profile",
        all(b["concentric_wall_mm"] >= r["required_wall_mm"] for b in bores),
    )
    port = r["features"]["cable-port"]
    e.shop(
        "Centered front port (X, base Z, width, height in mm)",
        [
            port["at"][0] + port["size"][0] / 2 - width / 2,
            port["at"][2],
            port["size"][0],
            port["size"][2],
        ],
        [0, 9, 20, 10],
    )
    solids(e, rec)


def plan(e, rec, answer):
    rep = rec.report
    openings = {r["id"]: r for r in rec.table("openings.csv")}
    for name, field, goal in [
        ("D1", "width", 40),
        ("D1", "offset", 27),
        ("D2", "width", 32),
        ("W1", "offset", 93),
    ]:
        e.check(
            f"{name} {field} (mm)", float(openings[name][field + "_mm"]), goal * 25.4
        )
    e.check("Footprint (mm)", rep["size_mm"], [7315.2, 5486.4])
    e.check("Net room area (m²)", rep["net_m2"], 35.540574)
    e.check("Scale denominator", rep["checks"]["pdf"]["denominator"], 48)
    review = records.describe(rec)
    e.shop(
        "Exterior routes to all rooms",
        sorted(review["access"]["routes"]),
        ["Office", "Storage", "Studio"],
    )
    e.shop("Unreachable rooms", review["access"]["unreachable"], [])
    e.shop(
        "DXF dimensions and swings",
        [rep["checks"]["dxf"][k] for k in ("dimensions", "swings")],
        [18, 3],
    )
    e.shop(
        "PDF dimensions and openings",
        [rep["checks"]["pdf"][k] for k in ("dimensions_verified", "openings_verified")],
        [18, 8],
    )
    e.shop("No review findings", len(review["findings"]), 0)


def shed(e, rec, answer):
    r = rec.report
    for k in ("pitch", "overhang", "waste_percent"):
        e.check(k, rec.data["building"][k], CONTROL["shed"][k])
    e.check("Ridge above floor (mm)", r["ridge_above_floor_mm"], 3368.93958)
    cuts = rec.table("cut-list.csv")
    parts = [p["id"] for p in rec.table("components.csv") if p["assembly"] == "framing"]
    e.check("Declared framing cuts", answer["cuts"], len(cuts))
    e.shop(
        "One cut per framing solid",
        len(cuts) == r["checks"]["framing_solids"] == len(set(parts))
        and sorted(parts) == sorted(c["id"] for c in cuts),
    )
    e.shop("Four drawing sheets", r["checks"]["sheets"], 4)
    rows = {row["material"]: row for row in rec.table("takeoff.csv")}
    lengths = defaultdict(float)
    for c in cuts:
        lengths[f"Timber {float(c['face_mm']):g} x {float(c['depth_mm']):g} mm"] += (
            float(c["long_mm"]) / 1000
        )
    e.shop(
        "Stock groups match takeoff",
        set(lengths) == {k for k in rows if rows[k]["unit"] == "m"},
    )
    for name, goal in TAKEOFF.items():
        row = rows[name]
        actual = [float(row["net"]), float(row["with_allowance"])]
        declared = answer["takeoff"].get(name)
        e.check(f"{name} · net and allowance ({row['unit']})", declared, goal)
        e.shop(name + " · reconciles with model", declared, actual)
        if name in lengths:
            e.shop(name + " · summed cuts (m)", round(lengths[name], 5), actual[0])


def cabinet(e, rec, answer):
    cfg = cutting.options(rec.folder, {}, kind="cabinet")
    _, groups, _ = cutting.schedule(rec, cfg)
    pieces = {p.id: p for parts in groups.values() for p in parts}
    require(pieces.keys() == PANELS.keys(), "Cabinet panel schedule has changed.")
    width, height = map(ticks, cfg["sheet_size_mm"])
    trim, kerf = ticks(cfg["trim_mm"]), ticks(cfg["kerf_mm"])
    layouts = defaultdict(list)
    for key, p in pieces.items():
        expected_w, expected_h, grain = PANELS[key]
        require(
            (p.w, p.h, p.grain) == (ticks(expected_w), ticks(expected_h), grain),
            "Cabinet stock changed. Revise the benchmark pack first.",
        )
        row = answer[key]
        require(
            isinstance(row, list) and len(row) == 4,
            f"Missing stock placement for {key}.",
        )
        stock, x, y, turn = row
        require(
            type(stock) is int
            and 1 <= stock <= 99
            and numeric(x)
            and numeric(y)
            and type(turn) is bool,
            "Use [sheet number, x, y, rotated boolean].",
        )
        w, h = (p.h, p.w) if turn else (p.w, p.h)
        box = Rect(ticks(x, zero=True), ticks(y, zero=True), w, h)
        layouts[stock].append((p, box))
        e.check(
            key + " · inside trimmed sheet",
            trim <= box.x <= width - trim - w and trim <= box.y <= height - trim - h,
        )
        e.shop(key + " · grain alignment", (w, h, turn) in p.options(True))
    e.check("Panels match DXF", rec.report["checks"]["dxf_panels"], len(answer))
    e.shop(
        "One material and thickness per sheet",
        all(len({p.group for p, _ in items}) == 1 for items in layouts.values()),
    )
    conflicts = [
        a.id + " / " + b.id
        for items in layouts.values()
        for (a, ra), (b, rb) in combinations(items, 2)
        if not ra.apart(rb, kerf)
    ]
    e.shop("Kerf conflicts", conflicts, [])
    e.shop("Sheets vs material lower bound", len(layouts), len(groups))
    e.drawing = cut_map(layouts)


def cut_map(layouts):
    from ..cutting.packing import mm

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2520 {len(layouts) * 1350}">'
    ]
    for i, (sheet, items) in enumerate(sorted(layouts.items())):
        out.append(
            f'<g transform="translate(40 {i * 1350 + 90})" font-family="sans-serif" font-size="52"><text y="-23">Sheet {sheet} · mm</text><rect width="2440" height="1220" fill="#eef3f2" stroke="#465660" stroke-width="5"/>'
        )
        for p, box in items:
            x, y, w, h = mm(box.x), 1220 - mm(box.y + box.h), mm(box.w), mm(box.h)
            color = "#edc293" if p.id == "back" else "#9bdbcd"
            out.append(
                f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}" stroke="#204249" stroke-width="4"/><text x="{x + 16}" y="{y + 73}">{p.id}</text>'
            )
        out.append("</g>")
    return ("".join(out) + "</svg>").encode()


@lru_cache(maxsize=1)
def _audit_spec():
    return tomllib.loads(sources()["audit-spec"].decode())["dimensions"]


def audit(e, rec, answer):
    spec = _audit_spec()
    actual = rec.data["dimensions"]
    changed = {k: [actual[k], v] for k, v in spec.items() if actual[k] != v}
    for name, pair in changed.items():
        e.check(name + " · detected", name in answer)
        e.check(
            name + " · observed (mm)",
            answer[name][0] if name in answer else None,
            pair[0],
        )
        e.shop(
            name + " · correct repair (mm)",
            answer[name][1] if name in answer else None,
            pair[1],
        )
    e.check("False alarms", sorted(set(answer) - changed.keys()), [])
    e.shop("No unnecessary changes", not (answer.keys() - changed.keys()))


GRADERS = {
    "plate": plate,
    "enclosure": enclosure,
    "plan": plan,
    "shed": shed,
    "cabinet": cabinet,
    "audit": audit,
}


def grade(key, answer, raw):
    kind = TASKS[key][1]
    e = Evidence()
    with TemporaryDirectory(prefix="cad-challenge-") as temp:
        folder = Path(temp) / key
        folder.mkdir()
        (folder / "design.toml").write_bytes(source(key, answer, raw))
        engine = core.workflow(kind)
        dest, built = engine.build(folder, *(["generic-pla"] if kind == "part" else []))
        rec = records.read(folder)
        require(
            dest == rec.directory and built == rec.report,
            "Regenerated files changed during validation.",
        )
        GRADERS[key](e, rec, answer)
        image = e.drawing or rec.files["review.svg"]
        return {
            "checks": e.checks,
            "source_sha256": rec.identity()["source_sha256"],
            "drawing": base64.b64encode(image).decode("ascii"),
        }
