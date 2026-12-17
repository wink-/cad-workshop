"""Configurable furniture with sheet casework, lumber frames and hardware stations."""

import inspect
from pathlib import Path

from ... import core
from ...parts.catalog import number, require, schema
from .. import params, solids
from ..appearance import normalize_appearance
from ..types import Hardware, Job, Keepout, Op, Piece, Wing
from .cases import cabinet, feet
from .frame import caster_blocks, frame
from .stock import PRICES, Builder

FRAMED = ("workbench", "bench", "desk", "table")
FAMILIES = FRAMED + ("shelves", "kitchen", "garage", "workshop")
STYLES = ("drawers", "doors", "shelves")
CASES = {
    "back_material": "hardboard",
    "back_mm": 6,
    "drawer_material": "maple-ply",
    "drawer_mm": 12,
    "shelves": 1,
    "doors": 2,
    "drawers": 2,
    "drawer_ratios": [],
    "shelf_bottoms_mm": [],
    "single_hinge": "left",
}
FITTINGS = {
    "reveal_mm": 2,
    "pull_centers_mm": 96,
    "hinge_inset_mm": 90,
    "slide_length_mm": 450,
    "slide_clearance_mm": 12.7,
    "pin_pitch_mm": 32,
}


def starter(name: str, family: str = "workbench") -> str:
    core.valid_name(name)
    require(family in FAMILIES, "Choose a supported furniture family")
    path = Path(__file__).parents[3] / "examples" / "wood" / f"{family}.toml"
    return path.read_text(encoding="utf8").replace(
        f'name = "{family}"', f'name = "{name}"'
    )


def table(data, key, defaults):
    user = data.get(key, {})
    require(isinstance(user, dict), f"Expected a {key} table")
    merged = defaults | user
    schema(merged, defaults, key)
    return merged


def count(n, key, maximum, minimum=1):
    require(
        type(n) is int and minimum <= n <= maximum,
        f"{key} must be an integer from {minimum} to {maximum}",
    )


def material(value):
    require(isinstance(value, str), "Use a portable material name")
    core.valid_name(value)


def _vec(value, label, length, low=-10000, high=10000):
    require(
        isinstance(value, list) and len(value) == length,
        f"{label} must be a list of {length} numbers",
    )
    return tuple(float(number(v, label, low, high)) for v in value)


def _parse_pieces(raw, stock, default_role, label):
    require(
        isinstance(raw, list) and len(raw) <= 100,
        f"Expected at most 100 {label} entries",
    )
    allowed = {"id", "material", "origin_mm", "size_mm", "grain", "role", "axes"}
    required = {"id", "material", "origin_mm", "size_mm"}
    items = []
    for entry in raw:
        require(isinstance(entry, dict), f"Each {label} entry must be a table")
        require(
            required <= entry.keys() <= allowed,
            f"Missing or unknown {label} fields",
        )
        material(entry["id"])
        material(entry["material"])
        origin = _vec(entry["origin_mm"], f"{label} origin_mm", 3, -10000, 10000)
        size = _vec(entry["size_mm"], f"{label} size_mm", 3, 0.001, 10000)
        grain = entry.get("grain", "width")
        require(
            grain in ("width", "height", "none"),
            f"Invalid grain on {entry['id']}",
        )
        role = entry.get("role", default_role)
        require(
            isinstance(role, str)
            and 1 <= len(role.strip()) <= 40
            and role.isprintable(),
            f"Invalid role on {entry['id']}",
        )
        if "axes" in entry:
            axes = entry["axes"]
            require(
                isinstance(axes, list)
                and len(axes) == 3
                and all(type(a) is int for a in axes)
                and sorted(axes) == [0, 1, 2],
                f"Invalid axes on {entry['id']}",
            )
            axes = tuple(axes)
        elif stock == "board":
            order = sorted(range(3), key=lambda i: (size[i], i))
            axes = (order[2], order[0], order[1])
        else:
            normal = min(range(3), key=lambda i: (size[i], i != 2, i))
            axes = ((1, 2, 0), (0, 2, 1), (0, 1, 2))[normal]
        items.append(
            Piece(
                entry["id"],
                origin,
                size,
                entry["material"],
                stock,
                axes,
                grain,
                role.strip(),
            )
        )
    return items


def _parse_extra_hardware(raw, prices):
    require(
        isinstance(raw, list) and len(raw) <= 200,
        "Expected at most 200 extra_hardware entries",
    )
    allowed = {"id", "kind", "piece", "at_mm", "origin_mm", "unit_cost"}
    required = {"id", "kind", "piece"}
    items = []
    for entry in raw:
        require(isinstance(entry, dict), "Each extra_hardware entry must be a table")
        require(
            required <= entry.keys() <= allowed,
            "Missing or unknown extra_hardware fields",
        )
        require(
            ("at_mm" in entry) ^ ("origin_mm" in entry),
            "Specify at_mm for each extra_hardware item",
        )
        material(entry["id"])
        material(entry["kind"])
        material(entry["piece"])
        pos = _vec(
            entry.get("at_mm", entry.get("origin_mm")),
            "extra_hardware at_mm",
            3,
            -10000,
            10000,
        )
        cost = (
            float(number(entry["unit_cost"], "extra_hardware unit_cost", 0, 100000))
            if "unit_cost" in entry
            else float(prices.get(entry["kind"], 0.0))
        )
        items.append(
            {
                "id": entry["id"],
                "kind": entry["kind"],
                "piece": entry["piece"],
                "at": pos,
                "unit_cost": cost,
            }
        )
    return items


def _parse_casters(raw, data, prices):
    if raw is None:
        return None
    require(isinstance(raw, dict), "Expected a casters table")
    allowed = {
        "count",
        "mounted_height_mm",
        "plate_mm",
        "load_rating_kg",
        "block_material",
        "block_thickness_mm",
        "unit_cost",
        "payload_kg",
        "payload_cg_z_mm",
    }
    required = {"mounted_height_mm", "plate_mm", "load_rating_kg"}
    require(
        required <= raw.keys() <= allowed,
        "Missing or unknown casters fields",
    )
    qty = raw.get("count", 4)
    require(type(qty) is int and qty in (4, 6, 8), "Caster count must be 4, 6 or 8")
    mounted = float(number(raw["mounted_height_mm"], "caster mounted_height_mm", 25, 250))
    plate = _vec(raw["plate_mm"], "caster plate_mm", 2, 30, 200)
    rating = float(number(raw["load_rating_kg"], "caster load_rating_kg", 10, 2000))
    block_mat = raw.get("block_material", data["material"])
    material(block_mat)
    block_t = float(
        number(
            raw.get("block_thickness_mm", data["thickness_mm"]),
            "caster block_thickness_mm",
            15,
            50,
        )
    )
    cost = float(
        number(
            raw.get("unit_cost", prices.get("caster", 15.0)),
            "caster unit_cost",
            0,
            100000,
        )
    )
    payload_kg = float(number(raw.get("payload_kg", 0.0), "caster payload_kg", 0, 5000))
    payload_cg_z = float(
        number(
            raw.get("payload_cg_z_mm", data["height_mm"] + 150),
            "caster payload_cg_z_mm",
            0.001,
            10000,
        )
    )
    return {
        "count": qty,
        "mounted_height_mm": mounted,
        "plate_mm": list(plate),
        "load_rating_kg": rating,
        "block_material": block_mat,
        "block_thickness_mm": block_t,
        "unit_cost": cost,
        "payload_kg": payload_kg,
        "payload_cg_z_mm": payload_cg_z,
    }


def _parse_wings(raw, prices):
    require(
        isinstance(raw, list) and len(raw) <= 8,
        "Expected at most 8 wings entries",
    )
    allowed = {
        "id",
        "material",
        "size_mm",
        "hinge_edge",
        "hinge_origin_mm",
        "fold_deg",
        "bracket_clearance_mm",
        "grain",
        "cleat_material",
        "cleat_size_mm",
        "bracket_kind",
        "bracket_count",
        "bracket_unit_cost",
        "bracket_positions_mm",
        "bracket_arm_height_mm",
    }
    required = {"id", "material", "size_mm", "hinge_edge", "hinge_origin_mm"}
    items = []
    for entry in raw:
        require(isinstance(entry, dict), "Each wings entry must be a table")
        require(required <= entry.keys() <= allowed, "Missing or unknown wings fields")
        material(entry["id"])
        material(entry["material"])
        size = _vec(entry["size_mm"], "wings size_mm", 3, 0.001, 10000)
        edge = entry["hinge_edge"]
        require(
            edge in ("x-", "x+", "y-", "y+"),
            "hinge_edge must be one of x-, x+, y-, y+",
        )
        hinge = _vec(entry["hinge_origin_mm"], "wings hinge_origin_mm", 3, -10000, 10000)
        fold_deg = float(number(entry.get("fold_deg", -90.0), "fold_deg", -179, 179))
        require(fold_deg != 0, "fold_deg must be non-zero")
        clearance = float(
            number(
                entry.get("bracket_clearance_mm", 0.0),
                "bracket_clearance_mm",
                0,
                200,
            )
        )
        grain = entry.get("grain", "width")
        require(
            grain in ("width", "height", "none"),
            f"Invalid grain on {entry['id']}",
        )
        cleat_size = None
        cleat_mat = entry.get("cleat_material", entry["material"])
        if "cleat_size_mm" in entry:
            material(cleat_mat)
            cleat_size = _vec(entry["cleat_size_mm"], "cleat_size_mm", 3, 0.001, 10000)
        bracket_kind = entry.get("bracket_kind", "folding-bracket")
        material(bracket_kind)
        span = size[1] if edge in ("x-", "x+") else size[0]
        bracket_positions = ()
        if "bracket_positions_mm" in entry:
            raw_positions = entry["bracket_positions_mm"]
            require(
                isinstance(raw_positions, list) and 1 <= len(raw_positions) <= 6,
                f"bracket_positions_mm on {entry['id']} must be a list of 1 to 6 numbers",
            )
            positions = sorted(
                float(number(v, "bracket_positions_mm", 0, span)) for v in raw_positions
            )
            require(
                all(0 < pos < span for pos in positions),
                f"bracket_positions_mm on {entry['id']} must be strictly inside (0, {span:g})",
            )
            require(
                all(b - a > 1e-3 for a, b in zip(positions, positions[1:])),
                f"bracket_positions_mm on {entry['id']} must be separated by more than 1e-3 mm",
            )
            bracket_positions = tuple(positions)
            if "bracket_count" in entry:
                bracket_count = entry["bracket_count"]
                count(bracket_count, "bracket_count", 6, 0)
                require(
                    len(bracket_positions) == bracket_count,
                    f"bracket_count on {entry['id']} must match bracket_positions_mm length",
                )
            else:
                bracket_count = len(bracket_positions)
        else:
            bracket_count = entry.get("bracket_count", 2)
            count(bracket_count, "bracket_count", 6, 0)
        arm_height = (
            float(
                number(
                    entry["bracket_arm_height_mm"],
                    "bracket_arm_height_mm",
                    0.001,
                    1000,
                )
            )
            if "bracket_arm_height_mm" in entry
            else None
        )
        bracket_cost = float(
            number(
                entry.get("bracket_unit_cost", prices.get(bracket_kind, 0.0)),
                "bracket_unit_cost",
                0,
                100000,
            )
        )
        items.append(
            {
                "id": entry["id"],
                "material": entry["material"],
                "size": size,
                "hinge_edge": edge,
                "hinge_origin": hinge,
                "fold_deg": fold_deg,
                "bracket_clearance_mm": clearance,
                "grain": grain,
                "cleat_material": cleat_mat,
                "cleat_size": cleat_size,
                "bracket_kind": bracket_kind,
                "bracket_count": bracket_count,
                "bracket_positions": bracket_positions,
                "bracket_arm_height_mm": arm_height,
                "bracket_unit_cost": bracket_cost,
            }
        )
    return items


def _parse_keepouts(raw):
    require(
        isinstance(raw, list) and len(raw) <= 32,
        "Expected at most 32 keepouts entries",
    )
    allowed = {"id", "label", "origin_mm", "size_mm", "arsenal_ref", "mode"}
    required = {"id", "origin_mm"}
    items = []
    seen = set()
    for entry in raw:
        require(isinstance(entry, dict), "Each keepouts entry must be a table")
        require(
            required <= entry.keys() <= allowed,
            "Missing or unknown keepouts fields",
        )
        material(entry["id"])
        require(entry["id"] not in seen, f"Duplicate keepout id {entry['id']}")
        seen.add(entry["id"])
        require(
            "size_mm" in entry or "arsenal_ref" in entry,
            f"Keepout {entry['id']} must specify size_mm or arsenal_ref",
        )
        label = entry.get("label", "")
        require(
            isinstance(label, str) and len(label) <= 120,
            f"Invalid keepouts label on {entry['id']}",
        )
        mode = entry.get("mode", "both")
        require(
            mode in ("both", "deployed", "folded"),
            f"Invalid keepouts mode on {entry['id']}",
        )
        origin = _vec(entry["origin_mm"], "keepouts origin_mm", 3, -10000, 10000)
        arsenal_ref = entry.get("arsenal_ref")
        if "arsenal_ref" in entry:
            material(arsenal_ref)
        if "size_mm" in entry:
            size = _vec(entry["size_mm"], "keepouts size_mm", 3, 0.001, 10000)
        else:
            from ...arsenal import index as arsenal_index

            root = (
                core.workspace_root()
                if hasattr(core, "workspace_root")
                else core.data_root()
            )
            item = arsenal_index.get_item(root, arsenal_ref)
            dims = item.get("dimensions")
            if not isinstance(dims, dict):
                dims = (item.get("record") or {}).get("dimensions") or {}
            w = dims.get("overall_width_mm", dims.get("width_mm"))
            d = dims.get("overall_depth_mm", dims.get("depth_mm"))
            h = dims.get("overall_height_mm", dims.get("height_mm"))
            require(
                w is not None and d is not None and h is not None,
                f"Arsenal item {arsenal_ref!r} is missing width/depth/height dimensions for keepout {entry['id']}",
            )
            size = (
                float(number(w, "keepouts arsenal width_mm", 0.001, 10000)),
                float(number(d, "keepouts arsenal depth_mm", 0.001, 10000)),
                float(number(h, "keepouts arsenal height_mm", 0.001, 10000)),
            )
        items.append(
            Keepout(
                id=entry["id"],
                origin=origin,
                size=size,
                label=label,
                arsenal_ref=arsenal_ref,
                mode=mode,
            )
        )
    return items


def _parse_cuts(raw, *, is_groove, label):
    require(
        isinstance(raw, list) and len(raw) <= 100,
        f"Expected at most 100 {label} entries",
    )
    allowed = {"id", "piece", "uv_mm", "size_mm", "depth_mm", "face"}
    required = {"id", "piece", "uv_mm", "size_mm"}
    if is_groove:
        allowed |= {"kind"}
        required |= {"depth_mm"}
    items = []
    for entry in raw:
        require(isinstance(entry, dict), f"Each {label} entry must be a table")
        require(
            required <= entry.keys() <= allowed,
            f"Missing or unknown {label} fields",
        )
        material(entry["id"])
        material(entry["piece"])
        uv = _vec(entry["uv_mm"], f"{label} uv_mm", 2, 0, 10000)
        size = _vec(entry["size_mm"], f"{label} size_mm", 2, 0.001, 10000)
        depth = (
            float(number(entry["depth_mm"], f"{label} depth_mm", 0.001, 10000))
            if "depth_mm" in entry
            else None
        )
        face = entry.get("face")
        if face is not None:
            require(
                face in ("x-", "x+", "y-", "y+", "z-", "z+"),
                f"Invalid face on {entry['id']}",
            )
        kind = entry.get("kind", "groove" if is_groove else "notch")
        if is_groove:
            require(
                kind in ("groove", "dado", "rabbet"),
                f"Invalid groove kind on {entry['id']}",
            )
        items.append(
            {
                "id": entry["id"],
                "piece": entry["piece"],
                "uv": uv,
                "size": size,
                "depth": depth,
                "face": face,
                "kind": kind,
            }
        )
    return items


def settings(data):
    data = params.normalize(data)
    require(
        isinstance(data, dict) and data.get("family") in FAMILIES, "Unknown wood family"
    )
    imperial = bool(data.get("_imperial_clearances", False))
    clean = {k: v for k, v in data.items() if k != "_imperial_clearances"}
    framed = clean["family"] in FRAMED
    defaults = {
        "case": {},
        "hardware": {},
        "prices": {},
        "extra_boards": [],
        "extra_panels": [],
        "extra_hardware": [],
        "notches": [],
        "grooves": [],
        "wings": [],
        "keepouts": [],
        "casters": None,
        "appearance": None,
    }
    data = defaults | clean
    keys = [
        "name",
        "kind",
        "units",
        "currency",
        "family",
        "material",
        "width_mm",
        "depth_mm",
        "height_mm",
        "thickness_mm",
        *defaults,
    ]
    schema(data, keys + ["frame"] if framed else keys, "furniture")
    require(
        data["kind"] == "wood" and data["units"] == "mm",
        "Expected a wood project in millimeters",
    )
    currency = data["currency"]
    require(
        isinstance(currency, str)
        and len(currency) == 3
        and currency.isascii()
        and currency.isalpha()
        and currency.isupper(),
        "Use a three-letter currency code",
    )
    material(data["name"])
    material(data["material"])
    for k in ("width_mm", "depth_mm", "height_mm"):
        number(data[k], k, 200)
    number(data["thickness_mm"], "thickness_mm", 15, 30)
    if framed:
        frame = data["frame"]
        schema(
            frame,
            [
                "material",
                "thickness_mm",
                "width_mm",
                "inset_mm",
                "bays",
                "top_sections",
                "lower_rail_z_mm",
            ],
            "frame",
        )
        material(frame["material"])
        number(frame["thickness_mm"], "frame thickness", 25, 90)
        number(frame["width_mm"], "frame width", 38, 180)
        number(frame["inset_mm"], "frame inset", 0, 100)
        number(frame["lower_rail_z_mm"], "support elevation", 0)
        bays = frame["bays"]
        require(
            isinstance(bays, list)
            and 1 <= len(bays) <= 8
            and all(style in (*STYLES, "open") for style in bays),
            "Choose 1 to 8 frame bays from drawers, doors, shelves and open",
        )
        count(frame["top_sections"], "top sections", len(bays))
        case = table(data, "case", CASES)
    else:
        case = table(
            data, "case", CASES | {"fronts": "shelves", "plinth_mm": 0, "toe_mm": 60}
        )
        require(case["fronts"] in STYLES, "Choose shelves, drawers or doors")
        number(case["plinth_mm"], "plinth height", 0, 300)
        number(case["toe_mm"], "toe recess", 0, 180)
    material(case["back_material"])
    material(case["drawer_material"])
    number(case["drawer_mm"], "drawer stock", 11, 20)
    number(case["back_mm"], "back stock", 3, 20)
    count(case["shelves"], "shelves", 10, 0)
    count(case["doors"], "door count", 2)
    count(case["drawers"], "drawer count", 8)
    require(
        case["single_hinge"] in ("left", "right"),
        "Choose left or right for single_hinge",
    )
    for key, total in (("drawer_ratios", "drawers"), ("shelf_bottoms_mm", "shelves")):
        values = case[key]
        require(
            isinstance(values, list) and len(values) in (0, case[total]),
            f"Use one value for each entry in {total} or leave {key} empty",
        )
        for n in values:
            number(n, key)
    fittings = table(data, "hardware", FITTINGS)
    for key, lo, hi in [
        ("pin_pitch_mm", 14, 64),
        ("pull_centers_mm", 32, 320),
        ("hinge_inset_mm", 60, 160),
        ("reveal_mm", 1, 5),
        ("slide_length_mm", 150, 1000),
        ("slide_clearance_mm", 5, 30),
    ]:
        number(fittings[key], key, lo, hi)
    user_prices = data.get("prices", {})
    require(isinstance(user_prices, dict), "Expected a prices table")
    extra_boards = _parse_pieces(
        data["extra_boards"], "board", "custom-board", "extra_boards"
    )
    extra_panels = _parse_pieces(
        data["extra_panels"], "sheet", "custom-panel", "extra_panels"
    )
    extra_hardware_raw = data["extra_hardware"]
    wings_raw = data["wings"]
    extra_price_keys = set()
    if data["casters"] is not None:
        extra_price_keys.add("caster")
    for entry in extra_hardware_raw if isinstance(extra_hardware_raw, list) else ():
        if isinstance(entry, dict) and isinstance(entry.get("kind"), str):
            extra_price_keys.add(entry["kind"])
    for entry in wings_raw if isinstance(wings_raw, list) else ():
        if isinstance(entry, dict):
            extra_price_keys.add(entry.get("bracket_kind", "folding-bracket"))
    price_defaults = PRICES | {k: user_prices.get(k, 0.0) for k in extra_price_keys}
    prices = table(data, "prices", price_defaults)
    for key, v in prices.items():
        number(v, key, 0, 100000)
    extra_hardware = _parse_extra_hardware(extra_hardware_raw, prices)
    casters = _parse_casters(data["casters"], data, prices)
    wings = _parse_wings(wings_raw, prices)
    keepouts = _parse_keepouts(data["keepouts"])
    notches = _parse_cuts(data["notches"], is_groove=False, label="notches")
    grooves = _parse_cuts(data["grooves"], is_groove=True, label="grooves")
    appearance = normalize_appearance(data["appearance"])
    return data | {
        "case": case,
        "hardware": fittings,
        "prices": prices,
        "extra_boards": extra_boards,
        "extra_panels": extra_panels,
        "extra_hardware": extra_hardware,
        "casters": casters,
        "wings": wings,
        "keepouts": keepouts,
        "notches": notches,
        "grooves": grooves,
        "appearance": appearance,
        "_imperial_clearances": imperial,
    }


def _apply_extras(b, data):
    for piece in (*data["extra_boards"], *data["extra_panels"]):
        b.add(piece)
    for k in data["keepouts"]:
        b.keepout(k)
    for w in data["wings"]:
        dx, dy, dz = w["size"]
        hx, hy, hz = w["hinge_origin"]
        edge = w["hinge_edge"]
        if edge == "x-":
            origin = (hx, hy, hz)
        elif edge == "x+":
            origin = (hx - dx, hy, hz)
        elif edge == "y-":
            origin = (hx, hy, hz)
        else:
            origin = (hx, hy - dy, hz)
        panel = b.sheet(
            w["id"],
            "wing",
            origin,
            (dx, dy, dz),
            normal=2,
            material=w["material"],
            grain=w["grain"],
        )
        cleat_id = None
        if w["cleat_size"] is not None:
            cdx, cdy, cdz = w["cleat_size"]
            clr = w["bracket_clearance_mm"]
            if edge == "x-":
                co = (hx + clr, hy + (dy - cdy) / 2, hz - cdz)
            elif edge == "x+":
                co = (hx - clr - cdx, hy + (dy - cdy) / 2, hz - cdz)
            elif edge == "y-":
                co = (hx + (dx - cdx) / 2, hy + clr, hz - cdz)
            else:
                co = (hx + (dx - cdx) / 2, hy - clr - cdy, hz - cdz)
            require(
                origin[0] - 1e-6 <= co[0]
                and co[0] + cdx <= origin[0] + dx + 1e-6
                and origin[1] - 1e-6 <= co[1]
                and co[1] + cdy <= origin[1] + dy + 1e-6,
                f"Wing cleat for {w['id']} extends outside wing footprint",
            )
            cleat_id = f"{w['id']}-cleat"
            b.add(
                Piece(
                    cleat_id,
                    co,
                    (cdx, cdy, cdz),
                    w["cleat_material"],
                    "sheet",
                    (0, 1, 2),
                    w["grain"],
                    "wing-cleat",
                )
            )
        b.wing(
            Wing(
                w["id"],
                panel.id,
                cleat_id,
                edge,
                w["hinge_origin"],
                w["fold_deg"],
                w["bracket_clearance_mm"],
                tuple(w["bracket_positions"]),
                w["bracket_arm_height_mm"],
            )
        )
        positions = w["bracket_positions"] or [
            (dy if edge in ("x-", "x+") else dx) * ((i + 1) / (w["bracket_count"] + 1))
            for i in range(w["bracket_count"])
        ]
        for i, pos in enumerate(positions):
            at = (hx, hy + pos, hz) if edge in ("x-", "x+") else (hx + pos, hy, hz)
            b.job.hardware.append(
                Hardware(
                    f"{w['id']}-bracket-{i + 1:02}",
                    w["bracket_kind"],
                    panel.id,
                    at,
                    w["bracket_unit_cost"],
                )
            )
    by_id = {p.id: p for p in b.job.pieces}
    for hw in data["extra_hardware"]:
        require(hw["piece"] in by_id, f"Unknown piece {hw['piece']} for {hw['id']}")
        b.job.hardware.append(
            Hardware(hw["id"], hw["kind"], hw["piece"], hw["at"], hw["unit_cost"])
        )
    for cut in (*data["notches"], *data["grooves"]):
        piece = by_id.get(cut["piece"])
        require(piece is not None, f"Unknown piece {cut['piece']} for {cut['id']}")
        face = cut["face"] or ("xyz"[piece.axes[2]] + "+")
        axis = "xyz".index(face[0])
        depth = piece.size[axis] if cut["depth"] is None else cut["depth"]
        if cut["kind"] != "notch":
            require(
                depth < piece.size[axis] - 1e-6,
                f"Groove {cut['id']} depth must be less than {piece.id} thickness",
            )
        op = Op(cut["id"], piece.id, face, cut["uv"], cut["size"], depth, cut["kind"])
        solids.local(piece, op)
        b.job.operations.append(op)


def parse(data: dict) -> Job:
    data = settings(data)
    b = Builder(data)
    b.job.appearance = data.get("appearance")
    b.job.steps.append(
        "Verify actual stock, hardware templates and clearances on scrap. Label each piece from its cut list."
    )
    if data["family"] in FRAMED:
        frame(b, data)
        b.job.steps.append(
            "Square the frame. Support front and rear rails on the posts and fit the transverse rails. Specify frame joints and bracing for the intended load."
        )
        styles = data["frame"]["bays"]
    else:
        w, d, h = (data[k + "_mm"] for k in ("width", "depth", "height"))
        casters = data.get("casters")
        z0 = 0
        if casters:
            bt = casters["block_thickness_mm"]
            px, py = casters["plate_mm"]
            margin = 19.05 if data.get("_imperial_clearances") else 20
            bx = px + margin
            by = py + margin
            require(
                2 * by < d and (casters["count"] // 2) * bx < w,
                "Caster backing blocks do not fit within the footprint",
            )
            cb_kwargs = (
                {"imperial": bool(data.get("_imperial_clearances"))}
                if "imperial" in inspect.signature(caster_blocks).parameters
                else {}
            )
            z0 = caster_blocks(b, w, d, 0, px, py, casters, **cb_kwargs)
        z = data["case"]["plinth_mm"]
        require(h - z0 - z >= 150, "Case height is too short above base blocks/plinth")
        feet(b, w, d, z0)
        if z or z0:
            b.job.steps.append(
                "Square and secure the caster backing blocks and recessed base before adding the case."
                if (z and z0)
                else "Square and secure the flat face-grain caster backing blocks before adding the case."
                if z0
                else "Square and secure the recessed plinth before adding the case."
            )
        styles = [data["case"]["fronts"]]
        cabinet(b, "case", styles[0], (0, 0, z0 + z), (w, d, h - z0 - z))
    _apply_extras(b, data)
    steps = b.job.steps
    if any(s in STYLES for s in styles):
        steps.append(
            "Fit caps and bases between side panels. Check diagonals before securing the applied backs and fixing the cases to their supports."
        )
    if "drawers" in styles:
        steps.append(
            "Assemble the drawer boxes on their floors. Align each slide pair and trial-fit the boxes. Attach overlay fronts through the matching pull holes."
        )
    if "doors" in styles:
        steps.append(
            "Fit hinge cups, mount plates and hang the doors. Set the reveals and check the full swing before installing pulls."
        )
    if data["case"]["shelves"] and ("doors" in styles or "shelves" in styles):
        steps.append(
            "Install four pins per shelf in the middle holes. Keep all four pins at the same level when adjusting."
        )
    if "frame" in data:
        steps.append(
            "Check the rail pilots before fastening the replaceable top from above. Set heads flush to suit the chosen fastener."
        )
    if data["extra_boards"] or data["extra_panels"]:
        steps.append(
            "Fit and secure custom fixture boards and panels. Check alignment and clearances before tightening fasteners."
        )
    if data["wings"]:
        steps.append(
            "Install folding brackets and hinged wings. Verify level alignment when deployed and full clearance when folded."
        )
    steps.append(
        "Review load capacity, joints, stability and restraints before use. Fit anchorage appropriate to the site."
    )
    return b.job
