"""Configurable furniture with sheet casework, lumber frames and hardware stations."""

import inspect
from pathlib import Path

from ... import core
from ...parts.catalog import number, require, schema
from .. import connections, params, solids, stock_plan
from ..appearance import normalize_appearance
from ..hardware_meshes import caster_collar_width
from ..types import EdgeProfile, FlipTop, Hardware, Job, Keepout, Op, Piece, Wing
from . import joints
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


_IMPERIAL_STARTERS = {
    "workbench": """# Front left floor corner at XYZ zero. Overall envelope in inches.
name = "workbench"
kind = "wood"
family = "workbench"
units = "in"
currency = "USD"
width_in = 144
depth_in = 30
height_in = 36
material = "birch-ply"
stock_preset = "baltic-birch-18"  # 18/12/6 mm ply + 2x4; switch to "us-ply-23-32" for 23/32" retail ply

[frame]
# Bay contents run left to right. Split tops meet on cross rails.
bays = ["drawers", "open", "shelves", "doors"]
top_sections = 2
material = "spf"
thickness_in = 1.5  # measured narrow dimension (2x4)
width_in = 3.5
inset_in = 1
lower_rail_z_in = 2.75

[case]
back_material = "hardboard"
shelves = 1  # per open-front or hinged case
shelf_bottoms_in = []  # optional heights relative to the case bottom
doors = 2    # leaves per hinged case
single_hinge = "left"  # for a single leaf
drawers = 2  # per drawer stack
drawer_ratios = []  # bottom to top, e.g. [2, 1] for two unequal fronts
drawer_material = "maple-ply"

[hardware]
# Generic example geometry. Verify against the actual fittings.
reveal_in = 0.0625
hinge_inset_in = 3.5
pull_centers_mm = 96   # Euro standard; or use pull_centers_in
slide_length_mm = 500  # Euro standard; or use slide_length_in
""",
    "bench": """# Front left floor corner at XYZ zero. Overall envelope in inches.
name = "bench"
kind = "wood"
family = "bench"
units = "in"
currency = "USD"
width_in = 54
depth_in = 16
height_in = 18
material = "birch-ply"
stock_preset = "baltic-birch-18"  # 18/12/6 mm ply + 2x4; switch to "us-ply-23-32" for 23/32" retail ply

[frame]
# Bay contents run left to right. Split tops meet on cross rails.
bays = ["open"]
top_sections = 1
material = "spf"
thickness_in = 1.5  # measured narrow dimension (2x4)
width_in = 3.5
inset_in = 1
lower_rail_z_in = 2.75
""",
    "table": """# Front left floor corner at XYZ zero. Overall envelope in inches.
name = "table"
kind = "wood"
family = "table"
units = "in"
currency = "USD"
width_in = 60
depth_in = 30
height_in = 30
material = "birch-ply"
stock_preset = "baltic-birch-18"  # 18/12/6 mm ply + 2x4; switch to "us-ply-23-32" for 23/32" retail ply

[frame]
# Bay contents run left to right. Split tops meet on cross rails.
bays = ["open"]
top_sections = 1
material = "spf"
thickness_in = 1.5  # measured narrow dimension (2x4)
width_in = 3.5
inset_in = 1
lower_rail_z_in = 2.75
""",
    "desk": """# Front left floor corner at XYZ zero. Overall envelope in inches.
name = "desk"
kind = "wood"
family = "desk"
units = "in"
currency = "USD"
width_in = 66
depth_in = 28
height_in = 30
material = "birch-ply"
stock_preset = "baltic-birch-18"  # 18/12/6 mm ply + 2x4; switch to "us-ply-23-32" for 23/32" retail ply

[frame]
# Bay contents run left to right. Split tops meet on cross rails.
bays = ["drawers", "open"]
top_sections = 1
material = "spf"
thickness_in = 1.5  # measured narrow dimension (2x4)
width_in = 3.5
inset_in = 1
lower_rail_z_in = 2.75

[case]
back_material = "hardboard"
shelves = 1  # per open-front or hinged case
shelf_bottoms_in = []  # optional heights relative to the case bottom
doors = 2    # leaves per hinged case
single_hinge = "left"  # for a single leaf
drawers = 2  # per drawer stack
drawer_ratios = []  # bottom to top, e.g. [2, 1] for two unequal fronts
drawer_material = "maple-ply"

[hardware]
# Generic example geometry. Verify against the actual fittings.
reveal_in = 0.0625
hinge_inset_in = 3.5
pull_centers_mm = 96   # Euro standard; or use pull_centers_in
slide_length_mm = 500  # Euro standard; or use slide_length_in
""",
    "kitchen": """# Front left floor corner at XYZ zero. Overall envelope in inches.
name = "kitchen"
kind = "wood"
family = "kitchen"
units = "in"
currency = "USD"
width_in = 36
depth_in = 24
height_in = 36
material = "birch-ply"
stock_preset = "baltic-birch-18"  # 18/12/6 mm ply + 2x4; switch to "us-ply-23-32" for 23/32" retail ply

[case]
fronts = "doors"
plinth_in = 4
toe_in = 2.5
back_material = "hardboard"
shelves = 2  # per open-front or hinged case
shelf_bottoms_in = []  # optional heights relative to the case bottom
doors = 2    # leaves per hinged case
single_hinge = "left"  # for a single leaf
drawers = 2  # per drawer stack
drawer_ratios = []  # bottom to top, e.g. [2, 1] for two unequal fronts
drawer_material = "maple-ply"

[hardware]
# Generic example geometry. Verify against the actual fittings.
reveal_in = 0.0625
hinge_inset_in = 3.5
slide_clearance_in = 0.5
pull_centers_mm = 96
slide_length_mm = 500
pin_pitch_mm = 32
""",
    "garage": """# Front left floor corner at XYZ zero. Overall envelope in inches.
name = "garage"
kind = "wood"
family = "garage"
units = "in"
currency = "USD"
width_in = 44
depth_in = 24
height_in = 84
material = "birch-ply"
stock_preset = "baltic-birch-18"  # 18/12/6 mm ply + 2x4; switch to "us-ply-23-32" for 23/32" retail ply

[case]
fronts = "doors"
plinth_in = 0
toe_in = 2.5
back_material = "hardboard"
shelves = 4  # per open-front or hinged case
shelf_bottoms_in = []  # optional heights relative to the case bottom
doors = 2    # leaves per hinged case
single_hinge = "left"  # for a single leaf
drawers = 2  # per drawer stack
drawer_ratios = []  # bottom to top, e.g. [2, 1] for two unequal fronts
drawer_material = "maple-ply"

[hardware]
# Generic example geometry. Verify against the actual fittings.
reveal_in = 0.0625
hinge_inset_in = 3.5
slide_clearance_in = 0.5
pull_centers_mm = 96
slide_length_mm = 500
pin_pitch_mm = 32
""",
    "workshop": """# Front left floor corner at XYZ zero. Overall envelope in inches.
name = "workshop"
kind = "wood"
family = "workshop"
units = "in"
currency = "USD"
width_in = 32
depth_in = 24
height_in = 34
material = "birch-ply"
stock_preset = "baltic-birch-18"  # 18/12/6 mm ply + 2x4; switch to "us-ply-23-32" for 23/32" retail ply

[case]
fronts = "drawers"
plinth_in = 0
toe_in = 2.5
back_material = "hardboard"
shelves = 1  # per open-front or hinged case
shelf_bottoms_in = []  # optional heights relative to the case bottom
doors = 2    # leaves per hinged case
single_hinge = "left"  # for a single leaf
drawers = 4  # per drawer stack
drawer_ratios = []  # bottom to top, e.g. [2, 1] for two unequal fronts
drawer_material = "maple-ply"

[hardware]
# Generic example geometry. Verify against the actual fittings.
reveal_in = 0.0625
hinge_inset_in = 3.5
slide_clearance_in = 0.5
pull_centers_mm = 96
slide_length_mm = 500
pin_pitch_mm = 32
""",
    "shelves": """# Front left floor corner at XYZ zero. Overall envelope in inches.
name = "shelves"
kind = "wood"
family = "shelves"
units = "in"
currency = "USD"
width_in = 32
depth_in = 12.5
height_in = 72
material = "birch-ply"
stock_preset = "baltic-birch-18"  # 18/12/6 mm ply + 2x4; switch to "us-ply-23-32" for 23/32" retail ply

[case]
fronts = "shelves"
plinth_in = 0
toe_in = 2.5
back_material = "hardboard"
shelves = 4  # per open-front or hinged case
shelf_bottoms_in = []  # optional heights relative to the case bottom
doors = 2    # leaves per hinged case
single_hinge = "left"  # for a single leaf
drawers = 2  # per drawer stack
drawer_ratios = []  # bottom to top, e.g. [2, 1] for two unequal fronts
drawer_material = "maple-ply"

[hardware]
# Generic example geometry. Verify against the actual fittings.
reveal_in = 0.0625
hinge_inset_in = 3.5
slide_clearance_in = 0.5
pull_centers_mm = 96
slide_length_mm = 250
pin_pitch_mm = 32
""",
}


def starter(name: str, family: str = "workbench", units: str = "mm") -> str:
    core.valid_name(name)
    require(family in FAMILIES, "Choose a supported furniture family")
    require(units in ("in", "mm"), "Choose units 'in' or 'mm'")
    if units == "in":
        return _IMPERIAL_STARTERS[family].replace(
            f'name = "{family}"', f'name = "{name}"', 1
        )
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


def _parse_drawer_stacks(raw, data, prices):
    require(
        isinstance(raw, list) and len(raw) <= 16,
        "Expected at most 16 drawer_stacks entries",
    )
    allowed = {
        "id",
        "origin_mm",
        "size_mm",
        "face",
        "count",
        "front_heights_mm",
        "drawer_ratios",
        "front_material",
        "front_thickness_mm",
        "box_material",
        "box_thickness_mm",
        "slide_length_mm",
        "slide_clearance_mm",
        "side_inset_mm",
        "reveal_mm",
        "box_clearance_top_mm",
        "box_clearance_bottom_mm",
        "front_gap_mm",
        "slide_piece_left",
        "slide_piece_right",
        "slide_kind",
        "handle_kind",
        "include_handles",
        "include_slides",
        "grain",
    }
    required = {"id", "origin_mm", "size_mm"}
    imperial = bool(data.get("_imperial_clearances", False))
    items = []
    for entry in raw:
        require(isinstance(entry, dict), "Each drawer_stacks entry must be a table")
        require(
            required <= entry.keys() <= allowed,
            "Missing or unknown drawer_stacks fields",
        )
        sid = entry["id"]
        material(sid)
        origin = _vec(entry["origin_mm"], "drawer_stacks origin_mm", 3, -10000, 10000)
        size = _vec(entry["size_mm"], "drawer_stacks size_mm", 3, 50, 10000)
        face = entry.get("face", "y-")
        require(face in ("y-", "y+"), f"drawer_stacks face must be 'y-' or 'y+' on {sid}")

        front_heights = entry.get("front_heights_mm")
        ratios = entry.get("drawer_ratios")
        require(
            not (front_heights is not None and ratios is not None),
            f"Specify either front_heights_mm or drawer_ratios on {sid}, not both",
        )
        if front_heights is not None:
            require(
                isinstance(front_heights, list) and 1 <= len(front_heights) <= 12,
                f"front_heights_mm must contain 1 to 12 heights on {sid}",
            )
            heights = [
                float(number(h, f"drawer_stacks front_heights_mm ({sid})", 30, 1000))
                for h in front_heights
            ]
            qty = entry.get("count", len(heights))
            count(qty, f"drawer_stacks count ({sid})", 12)
            require(
                qty == len(heights),
                f"drawer_stacks count ({qty}) must match len(front_heights_mm) ({len(heights)}) on {sid}",
            )
        else:
            require(
                "count" in entry,
                f"Specify count or front_heights_mm on drawer_stacks {sid}",
            )
            qty = entry["count"]
            count(qty, f"drawer_stacks count ({sid})", 12)
            if ratios is not None:
                require(
                    isinstance(ratios, list) and len(ratios) == qty,
                    f"drawer_ratios must have {qty} entries on {sid}",
                )
                weights = [
                    float(number(r, f"drawer_stacks drawer_ratios ({sid})", 0.01, 100))
                    for r in ratios
                ]
            else:
                weights = [1.0] * qty
            heights = None

        front_mat = entry.get("front_material", data["material"])
        material(front_mat)
        front_t = float(
            number(
                entry.get("front_thickness_mm", data["thickness_mm"]),
                f"drawer_stacks front_thickness_mm ({sid})",
                10,
                40,
            )
        )
        box_mat = entry.get("box_material", data["case"]["drawer_material"])
        material(box_mat)
        box_t = float(
            number(
                entry.get("box_thickness_mm", data["case"]["drawer_mm"]),
                f"drawer_stacks box_thickness_mm ({sid})",
                6,
                25,
            )
        )
        reveal = float(
            number(
                entry.get("reveal_mm", 3.175 if imperial else 2.0),
                f"drawer_stacks reveal_mm ({sid})",
                0,
                12,
            )
        )
        side_inset = float(
            number(
                entry.get("side_inset_mm", 0.0),
                f"drawer_stacks side_inset_mm ({sid})",
                0,
                50,
            )
        )
        slide_clr = float(
            number(
                entry.get("slide_clearance_mm", 12.7),
                f"drawer_stacks slide_clearance_mm ({sid})",
                0,
                30,
            )
        )
        clr_top = float(
            number(
                entry.get("box_clearance_top_mm", 12.7),
                f"drawer_stacks box_clearance_top_mm ({sid})",
                0,
                80,
            )
        )
        clr_bot = float(
            number(
                entry.get("box_clearance_bottom_mm", 6.35),
                f"drawer_stacks box_clearance_bottom_mm ({sid})",
                0,
                50,
            )
        )
        front_gap = float(
            number(
                entry.get("front_gap_mm", 0.79375 if imperial else 1.0),
                f"drawer_stacks front_gap_mm ({sid})",
                0,
                10,
            )
        )
        if heights is None:
            avail_h = size[2] - (qty + 1) * reveal
            require(avail_h >= qty * 30, f"Insufficient height for {qty} drawers in {sid}")
            total_w = sum(weights)
            heights = [avail_h * (w / total_w) for w in weights]
        else:
            req_h = sum(heights) + (qty + 1) * reveal
            require(
                req_h <= size[2] + 1e-3,
                f"Drawer fronts plus reveals ({req_h:.2f} mm) exceed opening height ({size[2]:.2f} mm) on {sid}",
            )
        front_w = size[0] - 2 * reveal
        box_w = size[0] - 2 * side_inset - 2 * slide_clr
        require(
            front_w > 40 and box_w > 2 * box_t + 20,
            f"Drawer stack {sid} is too narrow for box stock and slide clearances",
        )
        default_slide = min(450.0, size[1] - front_t - front_gap - 5.0)
        raw_slides = entry.get("slide_length_mm", default_slide)
        if isinstance(raw_slides, list):
            require(
                len(raw_slides) == qty,
                f"slide_length_mm list must have {qty} entries on {sid}",
            )
            slide_lens = [
                float(number(v, f"drawer_stacks slide_length_mm ({sid})", 100, 1200))
                for v in raw_slides
            ]
        else:
            sl = float(number(raw_slides, f"drawer_stacks slide_length_mm ({sid})", 100, 1200))
            slide_lens = [sl] * qty
        for idx, sl in enumerate(slide_lens, 1):
            require(
                front_t + front_gap + sl <= size[1] + 1e-3,
                f"Drawer {idx} slide length ({sl:.2f} mm) exceeds opening depth ({size[1]:.2f} mm) on {sid}",
            )
        for idx, fh in enumerate(heights, 1):
            box_h = fh - clr_bot - box_t - clr_top
            require(
                box_h > 10,
                f"Drawer {idx} in {sid} leaves insufficient box side height ({box_h:.2f} mm)",
            )
        slide_piece_l = entry.get("slide_piece_left")
        slide_piece_r = entry.get("slide_piece_right")
        if slide_piece_l is not None:
            material(slide_piece_l)
        if slide_piece_r is not None:
            material(slide_piece_r)
        slide_kind = entry.get("slide_kind", "slide")
        handle_kind = entry.get("handle_kind", "handle")
        material(slide_kind)
        material(handle_kind)
        include_handles = entry.get("include_handles", True)
        include_slides = entry.get("include_slides", True)
        require(type(include_handles) is bool, f"include_handles must be boolean on {sid}")
        require(type(include_slides) is bool, f"include_slides must be boolean on {sid}")
        grain = entry.get("grain", "width")
        require(grain in ("width", "height", "none"), f"Invalid grain on {sid}")
        items.append(
            {
                "id": sid,
                "origin": origin,
                "size": size,
                "face": face,
                "count": qty,
                "front_heights": heights,
                "front_material": front_mat,
                "front_t": front_t,
                "box_material": box_mat,
                "box_t": box_t,
                "slide_lengths": slide_lens,
                "slide_clearance": slide_clr,
                "side_inset": side_inset,
                "reveal": reveal,
                "clr_top": clr_top,
                "clr_bot": clr_bot,
                "front_gap": front_gap,
                "slide_piece_left": slide_piece_l,
                "slide_piece_right": slide_piece_r,
                "slide_kind": slide_kind,
                "handle_kind": handle_kind,
                "include_handles": include_handles,
                "include_slides": include_slides,
                "grain": grain,
            }
        )
    return items


_EDGE_ALIASES = {
    "left": "x-",
    "right": "x+",
    "front": "y-",
    "back": "y+",
    "rear": "y+",
    "bottom": "z-",
    "top": "z+",
    "x-": "x-",
    "x+": "x+",
    "y-": "y-",
    "y+": "y+",
    "z-": "z-",
    "z+": "z+",
}

_DEFAULT_POCKET_SCREWS = (
    "pocket-screw-1",
    "pocket-screw-1-1-4",
    "pocket-screw-2-1-2",
)


def _norm_edge(value, label):
    require(
        isinstance(value, str) and value.lower() in _EDGE_ALIASES,
        f"Invalid edge {value!r} on {label}; expected x-/x+/y-/y+/z-/z+ or left/right/front/back/bottom/top",
    )
    return _EDGE_ALIASES[value.lower()]


def _parse_flip_tops(raw):
    require(isinstance(raw, list) and len(raw) <= 8, "Expected at most 8 flip_tops entries")
    allowed = {"id", "pieces", "keepouts", "axis", "pivot_mm", "sweep_deg"}
    required = {"id", "pieces", "pivot_mm"}
    items = []
    for entry in raw:
        require(isinstance(entry, dict), "Each flip_tops entry must be a table")
        require(required <= entry.keys() <= allowed, "Missing or unknown flip_tops fields")
        fid = entry["id"]
        material(fid)
        pieces = entry["pieces"]
        require(
            isinstance(pieces, list) and 1 <= len(pieces) <= 50,
            f"flip_tops {fid} pieces must list 1 to 50 piece IDs",
        )
        for pid in pieces:
            material(pid)
        keepouts = entry.get("keepouts", [])
        require(
            isinstance(keepouts, list) and len(keepouts) <= 16,
            f"flip_tops {fid} keepouts must be a list of up to 16 IDs",
        )
        for kid in keepouts:
            material(kid)
        axis = entry.get("axis", "x")
        require(axis in ("x", "y"), f"flip_tops {fid} axis must be 'x' or 'y'")
        pivot = _vec(entry["pivot_mm"], f"flip_tops pivot_mm ({fid})", 3, -10000, 10000)
        sweep = float(number(entry.get("sweep_deg", 180.0), f"flip_tops sweep_deg ({fid})", -360, 360))
        require(sweep != 0.0, f"flip_tops {fid} sweep_deg must be non-zero")
        items.append(
            {
                "id": fid,
                "pieces": tuple(pieces),
                "keepouts": tuple(keepouts),
                "axis": axis,
                "pivot": pivot,
                "sweep_deg": sweep,
            }
        )
    return items


def _parse_edge_profiles(raw):
    require(
        isinstance(raw, list) and len(raw) <= 64,
        "Expected at most 64 edge_profiles entries",
    )
    allowed = {"id", "piece", "face", "edges", "kind", "size_mm", "radius_mm", "depth_mm"}
    required = {"id", "piece", "kind"}
    items = []
    for entry in raw:
        require(isinstance(entry, dict), "Each edge_profiles entry must be a table")
        require(
            required <= entry.keys() <= allowed,
            "Missing or unknown edge_profiles fields",
        )
        eid = entry["id"]
        material(eid)
        material(entry["piece"])
        kind = entry["kind"]
        require(
            kind in ("roundover", "chamfer", "rabbet"),
            f"edge_profiles {eid} kind must be 'roundover', 'chamfer', or 'rabbet'",
        )
        require(
            ("size_mm" in entry) ^ ("radius_mm" in entry),
            f"Specify size_mm (or radius_mm) for edge_profiles {eid}",
        )
        size = float(
            number(
                entry.get("size_mm", entry.get("radius_mm")),
                f"edge_profiles size_mm ({eid})",
                0.5,
                50.0,
            )
        )
        face = entry.get("face", "z+")
        require(
            face in ("x-", "x+", "y-", "y+", "z-", "z+"),
            f"Invalid face on edge_profiles {eid}",
        )
        raw_edges = entry.get("edges", "all")
        face_axis = face[0]
        perp = [e for e in ("x-", "x+", "y-", "y+", "z-", "z+") if e[0] != face_axis]
        if raw_edges == "all":
            edges = tuple(perp)
        else:
            require(
                isinstance(raw_edges, list) and 1 <= len(raw_edges) <= 4,
                f"edge_profiles {eid} edges must be 'all' or a list of 1 to 4 edges",
            )
            normed = []
            for ev in raw_edges:
                ne = _norm_edge(ev, f"edge_profiles {eid}")
                require(
                    ne[0] != face_axis,
                    f"Edge {ev!r} is parallel to face {face} on edge_profiles {eid}",
                )
                if ne not in normed:
                    normed.append(ne)
            edges = tuple(normed)
        depth = None
        if "depth_mm" in entry:
            require(
                kind == "rabbet",
                f"depth_mm applies only to rabbet profiles ({eid})",
            )
            depth = float(number(entry["depth_mm"], f"edge_profiles depth_mm ({eid})", 0.5, 50.0))
        elif kind == "rabbet":
            depth = size
        items.append(
            {
                "id": eid,
                "piece": entry["piece"],
                "face": face,
                "edges": edges,
                "kind": kind,
                "size_mm": size,
                "depth_mm": depth,
            }
        )
    return items


def _parse_pocket_holes(raw):
    require(
        isinstance(raw, list) and len(raw) <= 128,
        "Expected at most 128 pocket_holes entries",
    )
    allowed = {
        "id",
        "piece",
        "mate",
        "face",
        "edge",
        "offsets_mm",
        "count",
        "setback_mm",
        "screw_kind",
        "unit_cost",
    }
    required = {"id", "piece", "face", "edge"}
    items = []
    for entry in raw:
        require(isinstance(entry, dict), "Each pocket_holes entry must be a table")
        require(
            required <= entry.keys() <= allowed,
            "Missing or unknown pocket_holes fields",
        )
        pid = entry["id"]
        material(pid)
        material(entry["piece"])
        if "mate" in entry:
            material(entry["mate"])
            require(entry["mate"] != entry["piece"], f"Pocket {pid} needs a different receiving piece")
        face = entry["face"]
        require(
            face in ("x-", "x+", "y-", "y+", "z-", "z+"),
            f"Invalid face on pocket_holes {pid}",
        )
        edge = _norm_edge(entry["edge"], f"pocket_holes {pid}")
        require(
            edge[0] != face[0],
            f"pocket_holes {pid} edge {edge} must be perpendicular to face {face}",
        )
        has_offsets = "offsets_mm" in entry
        has_count = "count" in entry
        require(
            not (has_offsets and has_count),
            f"Specify either offsets_mm or count on pocket_holes {pid}, not both",
        )
        offsets = None
        qty = None
        if has_offsets:
            raw_off = entry["offsets_mm"]
            require(
                isinstance(raw_off, list) and 1 <= len(raw_off) <= 16,
                f"offsets_mm must contain 1 to 16 values on pocket_holes {pid}",
            )
            offsets = [
                float(number(v, f"pocket_holes offsets_mm ({pid})", 0.0, 10000.0))
                for v in raw_off
            ]
        else:
            qty = entry.get("count", 2)
            count(qty, f"pocket_holes count ({pid})", 12)
        setback = (
            float(number(entry["setback_mm"], f"pocket_holes setback_mm ({pid})", 5.0, 200.0))
            if "setback_mm" in entry
            else None
        )
        screw_kind = entry.get("screw_kind")
        if screw_kind is not None:
            material(screw_kind)
        unit_cost = (
            float(number(entry["unit_cost"], f"pocket_holes unit_cost ({pid})", 0.0, 100.0))
            if "unit_cost" in entry
            else None
        )
        items.append(
            {
                "id": pid,
                "piece": entry["piece"],
                "mate": entry.get("mate"),
                "face": face,
                "edge": edge,
                "offsets_mm": offsets,
                "count": qty,
                "setback_mm": setback,
                "screw_kind": screw_kind,
                "unit_cost": unit_cost,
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


def _cart_motion(raw, job):
    """Bind vertical swing groups to stock and fixed hinge stations in this build."""
    fields = {"labels", "swings", "mounted_height_mm", "wheel_diameter_mm", "plate_mm"}
    if isinstance(raw, dict):
        fields.update({"spacer_mm", "swivel_radius_mm", "swivel_offsets"} & raw.keys())
    schema(raw, fields, "cart_motion")
    labels = raw["labels"]
    require(
        isinstance(labels, list) and len(labels) == 3
        and all(isinstance(x, str) and x.strip() and x.isprintable() and len(x) <= 24 for x in labels)
        and len(set(labels)) == 3,
        "Give three distinct cart layout labels at 0, 90 and 180 degrees",
    )
    lift = number(raw["mounted_height_mm"], "mounted height", 25, 500)
    wheel = number(raw["wheel_diameter_mm"], "wheel diameter", 10, lift - 5)
    plate = _vec(raw["plate_mm"], "cart plate", 2, 10, 500)
    radius = None
    if "swivel_radius_mm" in raw:
        radius = number(raw["swivel_radius_mm"], "cart swivel radius", wheel / 2, 1000)
    groups = raw["swings"]
    require(isinstance(groups, list) and 1 <= len(groups) <= 16, "Expected 1 to 16 cart swings")
    stock = {p.id for p in job.pieces}
    hardware = {h.id: h for h in job.hardware}
    offsets = {}
    records = raw.get("swivel_offsets", [])
    require(isinstance(records, list), "Expected a list of swivel offsets")
    for entry in records:
        schema(entry, ("caster", "offset_mm"), "swivel offset")
        key = entry["caster"]
        require(
            isinstance(key, str) and key in hardware and hardware[key].kind == "caster"
            and key not in offsets,
            "Give each swivel offset a distinct caster station",
        )
        shift = _vec(entry["offset_mm"], "swivel offset", 2)
        # Keep the full square swivel housing on the plate in both directions.
        require(
            all(2 * abs(delta) + caster_collar_width(plate) <= span + 1e-5
                for delta, span in zip(shift, plate, strict=True)),
            f"Swivel housing extends beyond the plate for {key}",
        )
        offsets[key] = shift
    spacers = {}
    if "spacer_mm" in raw:
        size = _vec(raw["spacer_mm"], "cart spacer", 3, 0.01, 1000)
        by_id = {p.id: p for p in job.pieces}
        for h in job.hardware:
            if h.kind != "field-fit-spacer":
                continue
            # The station is the centre of the mounting face on a long rail.
            rail = by_id[h.piece]
            x, y, z = h.at
            front = abs(y - rail.origin[1]) < 1e-5
            require(
                (front or abs(y - rail.origin[1] - rail.size[1]) < 1e-5)
                and all(
                    rail.origin[i] + size[i] / 2 - 1e-5 <= h.at[i]
                    <= rail.origin[i] + rail.size[i] - size[i] / 2 + 1e-5
                    for i in (0, 2)
                ),
                f"Seat spacer {h.id} fully on a Y face of its support",
            )
            origin = (x - size[0] / 2, y - size[1] if front else y, z - size[2] / 2)
            spacers[h.id] = (origin, size)
        require(spacers, "Provide a field-fit-spacer station for spacer_mm")
    moving = {}
    pins = set()
    for group in groups:
        schema(group, ("hinge", "direction", "pieces", "detached_mm"), "cart swing")
        pin = group["hinge"]
        require(
            isinstance(pin, str) and pin in hardware and pin not in pins
            and hardware[pin].kind == "lift-off-hinge",
            "Each cart swing needs a unique lift-off hinge",
        )
        pins.add(pin)
        direction = group["direction"]
        require(type(direction) is int and direction in (-1, 1), "Cart direction must be -1 or 1")
        rotation = {
            "group": pin,
            "pivot": hardware[pin].at[:2],
            "direction": direction,
            "detached": _vec(group["detached_mm"], "detached offset", 2),
        }
        members = group["pieces"]
        require(isinstance(members, list) and members, "List the pieces on each moving cart")
        for key in members:
            require(
                isinstance(key, str) and key in stock and key not in moving,
                "Unknown or repeated cart piece",
            )
            moving[key] = rotation
    require(all(hardware[h].piece not in moving for h in pins), "Mount hinge pins on fixed stock")
    return {
        "labels": labels, "moving": moving, "plate_mm": plate, "spacers": spacers,
        "mounted_height_mm": lift, "wheel_diameter_mm": wheel, "swivel_radius_mm": radius,
        "swivel_offsets": offsets,
    }


def settings(data):
    data = params.normalize(data)
    require(
        isinstance(data, dict) and data.get("family") in FAMILIES, "Unknown wood family"
    )
    imperial = bool(data.get("_imperial_clearances", False))
    clean = {k: v for k, v in data.items() if k != "_imperial_clearances"}
    framed = clean["family"] in FRAMED
    explicit_family = framed or clean["family"] in ("workshop", "garage")
    is_explicit = explicit_family and clean.get("frame") == "explicit"
    purchase = stock_plan.read(clean)
    require(not purchase or is_explicit, "Plan stock lengths require an explicit frame.")
    defaults = {
        **purchase,
        "connections": [],
        "requirements": {},
        "case": {},
        "hardware": {},
        "prices": {},
        "extra_boards": [],
        "extra_panels": [],
        "extra_hardware": [],
        "drawer_stacks": [],
        "flip_tops": [],
        "edge_profiles": [],
        "pocket_holes": [],
        "screw_joints": [],
        "pull_mounts": [],
        "pending_slides": [],
        "notches": [],
        "grooves": [],
        "wings": [],
        "keepouts": [],
        "casters": None,
        "cart_motion": None,
        "appearance": None,
    }
    data = defaults | clean
    require(is_explicit or not data["connections"], "Connections require an explicit frame.")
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
    schema(data, keys + ["frame"] if (framed or is_explicit) else keys, "furniture")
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
    min_dim = 25.0 if is_explicit else 200.0
    for k in ("width_mm", "depth_mm", "height_mm"):
        number(data[k], k, min_dim)
    number(data["thickness_mm"], "thickness_mm", 15, 30)
    if is_explicit:
        require(
            data["extra_boards"] or data["extra_panels"] or data["drawer_stacks"],
            "An explicit frame needs extra_boards or extra_panels",
        )
        case = table(data, "case", CASES)
    elif framed:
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
            and all(style in (*STYLES, "open", "lower-shelf") for style in bays),
            "Choose 1 to 8 frame bays from drawers, doors, shelves, lower-shelf and open",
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
    lengths = fittings["slide_length_mm"]
    if not isinstance(lengths, list):
        lengths = [lengths] * case["drawers"]
    require(
        len(lengths) == case["drawers"],
        "Use one slide_length_mm or one length per drawer, bottom to top",
    )
    for i, length in enumerate(lengths, 1):
        number(length, f"slide_length_mm for drawer {i}", 150, 1000)
    fittings["slide_length_mm"] = lengths
    for key, lo, hi in [
        ("pin_pitch_mm", 14, 64),
        ("pull_centers_mm", 32, 320),
        ("hinge_inset_mm", 60, 160),
        ("reveal_mm", 1, 5),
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
    stock_plan.check_pieces(purchase, extra_boards)
    extra_hardware_raw = data["extra_hardware"]
    drawer_stacks_raw = data["drawer_stacks"]
    flip_tops_raw = data["flip_tops"]
    edge_profiles_raw = data["edge_profiles"]
    pocket_holes_raw = data["pocket_holes"]
    wings_raw = data["wings"]
    extra_price_keys = set()
    if data["casters"] is not None:
        extra_price_keys.add("caster")
    for entry in extra_hardware_raw if isinstance(extra_hardware_raw, list) else ():
        if isinstance(entry, dict) and isinstance(entry.get("kind"), str):
            extra_price_keys.add(entry["kind"])
    for entry in drawer_stacks_raw if isinstance(drawer_stacks_raw, list) else ():
        if isinstance(entry, dict):
            if entry.get("include_slides", True):
                extra_price_keys.add(entry.get("slide_kind", "slide"))
            if entry.get("include_handles", True):
                extra_price_keys.add(entry.get("handle_kind", "handle"))
    if isinstance(pocket_holes_raw, list) and pocket_holes_raw:
        extra_price_keys.update(_DEFAULT_POCKET_SCREWS)
        for entry in pocket_holes_raw:
            if isinstance(entry, dict) and isinstance(entry.get("screw_kind"), str):
                extra_price_keys.add(entry["screw_kind"])
    for entry in wings_raw if isinstance(wings_raw, list) else ():
        if isinstance(entry, dict):
            extra_price_keys.add(entry.get("bracket_kind", "folding-bracket"))
    price_defaults = PRICES | {k: user_prices.get(k, 0.0) for k in extra_price_keys}
    prices = table(data, "prices", price_defaults)
    for key, v in prices.items():
        number(v, key, 0, 100000)
    extra_hardware = _parse_extra_hardware(extra_hardware_raw, prices)
    drawer_stacks = _parse_drawer_stacks(drawer_stacks_raw, data | {"case": case}, prices)
    flip_tops = _parse_flip_tops(flip_tops_raw)
    edge_profiles = _parse_edge_profiles(edge_profiles_raw)
    pocket_holes = _parse_pocket_holes(pocket_holes_raw)
    raw_casters = data["casters"]
    if framed and data["frame"] == "explicit" and raw_casters is not None:
        require(isinstance(raw_casters, dict), "Expected a casters table")
        require(
            data["cart_motion"] is None,
            "Use either [casters] or [cart_motion] on an explicit frame, not both",
        )
        caster_hw = [h for h in extra_hardware if h["kind"] == "caster"]
        require(
            len(caster_hw) > 0,
            "Use extra_hardware (kind = 'caster') to locate casters on an explicit frame",
        )
        if "count" not in raw_casters and len(caster_hw) in (4, 6, 8):
            raw_casters = raw_casters | {"count": len(caster_hw)}
        casters = _parse_casters(raw_casters, data, prices)
        require(
            len(caster_hw) == casters["count"],
            f"Explicit frame [casters].count ({casters['count']}) must match "
            f"extra_hardware caster stations ({len(caster_hw)})",
        )
    else:
        casters = _parse_casters(raw_casters, data, prices)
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
        "drawer_stacks": drawer_stacks,
        "flip_tops": flip_tops,
        "edge_profiles": edge_profiles,
        "pocket_holes": pocket_holes,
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
    for st in data["drawer_stacks"]:
        sid = st["id"]
        x0, y0, z0 = st["origin"]
        sx, sy, sz = st["size"]
        face = st["face"]
        front_t = st["front_t"]
        box_t = st["box_t"]
        reveal = st["reveal"]
        front_w = sx - 2 * reveal
        front_x0 = x0 + reveal
        box_x0 = x0 + st["side_inset"] + st["slide_clearance"]
        box_w = sx - 2 * st["side_inset"] - 2 * st["slide_clearance"]
        z_cursor = z0 + reveal
        for idx, (fh, sl) in enumerate(zip(st["front_heights"], st["slide_lengths"]), 1):
            tag = f"{sid}-{idx:02d}"
            if face == "y-":
                front_y0 = y0
                handle_y = y0
                box_y0 = y0 + front_t + st["front_gap"]
                slide_y = box_y0 + sl / 2.0
            else:
                front_y0 = y0 + sy - front_t
                handle_y = y0 + sy
                box_y0 = y0 + sy - front_t - st["front_gap"] - sl
                slide_y = box_y0 + sl / 2.0
            front_piece = b.sheet(
                f"{tag}-front",
                "drawer-front",
                (front_x0, front_y0, z_cursor),
                (front_w, front_t, fh),
                normal=1,
                material=st["front_material"],
                grain=st["grain"],
            )
            box_z0 = z_cursor + st["clr_bot"]
            box_h = fh - st["clr_bot"] - box_t - st["clr_top"]
            b.sheet(
                f"{tag}-bottom",
                "drawer-box",
                (box_x0, box_y0, box_z0),
                (box_w, sl, box_t),
                normal=2,
                material=st["box_material"],
                grain="none",
            )
            left_piece = b.sheet(
                f"{tag}-left",
                "drawer-box",
                (box_x0, box_y0, box_z0 + box_t),
                (box_t, sl, box_h),
                normal=0,
                material=st["box_material"],
                grain="none",
            )
            right_piece = b.sheet(
                f"{tag}-right",
                "drawer-box",
                (box_x0 + box_w - box_t, box_y0, box_z0 + box_t),
                (box_t, sl, box_h),
                normal=0,
                material=st["box_material"],
                grain="none",
            )
            b.sheet(
                f"{tag}-fb-front",
                "drawer-box",
                (box_x0 + box_t, box_y0, box_z0 + box_t),
                (box_w - 2 * box_t, box_t, box_h),
                normal=1,
                material=st["box_material"],
                grain="none",
            )
            b.sheet(
                f"{tag}-fb-back",
                "drawer-box",
                (box_x0 + box_t, box_y0 + sl - box_t, box_z0 + box_t),
                (box_w - 2 * box_t, box_t, box_h),
                normal=1,
                material=st["box_material"],
                grain="none",
            )
            if st["include_slides"]:
                slide_z = box_z0 + box_t + box_h / 2.0
                sl_cost = float(data["prices"].get(st["slide_kind"], 0.0))
                b.job.hardware.append(
                    Hardware(
                        f"{tag}-slide-l",
                        st["slide_kind"],
                        st["slide_piece_left"] or left_piece.id,
                        (box_x0 - st["slide_clearance"], slide_y, slide_z),
                        sl_cost,
                        length_mm=sl,
                    )
                )
                b.job.hardware.append(
                    Hardware(
                        f"{tag}-slide-r",
                        st["slide_kind"],
                        st["slide_piece_right"] or right_piece.id,
                        (box_x0 + box_w + st["slide_clearance"], slide_y, slide_z),
                        sl_cost,
                        length_mm=sl,
                    )
                )
            if st["include_handles"]:
                hd_cost = float(data["prices"].get(st["handle_kind"], 0.0))
                b.job.hardware.append(
                    Hardware(
                        f"{tag}-handle",
                        st["handle_kind"],
                        front_piece.id,
                        (front_x0 + front_w / 2.0, handle_y, z_cursor + fh / 2.0),
                        hd_cost,
                    )
                )
            z_cursor += fh + reveal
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
    for prof in data["edge_profiles"]:
        piece = by_id.get(prof["piece"])
        require(piece is not None, f"Unknown piece {prof['piece']} for edge_profiles {prof['id']}")
        face = prof["face"]
        face_axis = "xyz".index(face[0])
        other = [i for i in range(3) if i != face_axis]
        size_mm = prof["size_mm"]
        depth_mm = prof["depth_mm"]
        min_face = min(piece.size[i] for i in other)
        thickness = piece.size[face_axis]
        if prof["kind"] in ("roundover", "chamfer"):
            limit = 0.96 if (prof["kind"] == "chamfer" and len(prof["edges"]) == 1) else 0.48
            require(
                size_mm < min_face * limit and size_mm < thickness * limit,
                f"Edge profile {prof['id']} ({size_mm:g} mm) is too large for {piece.id}",
            )
        else:
            require(
                size_mm < min_face * 0.48 and depth_mm < thickness - 1e-3,
                f"Edge rabbet {prof['id']} ({size_mm:g} x {depth_mm:g} mm) is too large for {piece.id}",
            )
            for edge in prof["edges"]:
                edge_axis = "xyz".index(edge[0])
                rem_axis = 3 - face_axis - edge_axis
                uv = []
                op_size = []
                for ax in other:
                    if ax == edge_axis:
                        uv.append(0.0 if edge[1] == "-" else piece.size[ax] - size_mm)
                        op_size.append(size_mm)
                    else:
                        uv.append(0.0)
                        op_size.append(piece.size[ax])
                op = Op(
                    f"{prof['id']}-{edge}",
                    piece.id,
                    face,
                    tuple(uv),
                    tuple(op_size),
                    depth_mm,
                    "rabbet",
                )
                solids.local(piece, op)
                b.job.operations.append(op)
        b.job.edge_profiles.append(
            EdgeProfile(
                prof["id"],
                piece.id,
                face,
                prof["edges"],
                prof["kind"],
                size_mm,
                depth_mm,
            )
        )
    for ph in data["pocket_holes"]:
        piece = by_id.get(ph["piece"])
        require(piece is not None, f"Unknown piece {ph['piece']} for pocket_holes {ph['id']}")
        face = ph["face"]
        edge = ph["edge"]
        face_axis = "xyz".index(face[0])
        edge_axis = "xyz".index(edge[0])
        rem_axis = 3 - face_axis - edge_axis
        other = [i for i in range(3) if i != face_axis]
        thickness = piece.size[face_axis]
        mate = None
        if ph["mate"] is not None:
            mate = by_id.get(ph["mate"])
            require(mate is not None, f"Unknown receiving piece {ph['mate']} for pocket {ph['id']}")
            exit_plane = piece.origin[edge_axis] + (piece.size[edge_axis] if edge[1] == "+" else 0)
            receiving_plane = mate.origin[edge_axis] + (mate.size[edge_axis] if edge[1] == "-" else 0)
            require(abs(exit_plane - receiving_plane) <= 1e-5,
                    f"{piece.id} at {edge} does not meet {mate.id} for pocket {ph['id']}")
        bore_d = 9.525  # 3/8" standard pocket-hole jig entry bore
        bore_depth = min(12.7, thickness * 0.55)
        span_edge = piece.size[edge_axis]
        span_rem = piece.size[rem_axis]
        setback = (
            ph["setback_mm"]
            if ph["setback_mm"] is not None
            else min(38.1, span_edge * 0.35)
        )
        require(
            bore_d / 2.0 < setback < span_edge - bore_d / 2.0,
            f"Pocket-hole setback ({setback:g} mm) does not fit on {piece.id} ({ph['id']})",
        )
        if ph["offsets_mm"] is not None:
            offsets = ph["offsets_mm"]
        else:
            qty = ph["count"]
            if qty == 1:
                offsets = [span_rem / 2.0]
            else:
                margin = min(25.4, span_rem * 0.2)
                offsets = [
                    margin + i * (span_rem - 2 * margin) / (qty - 1) for i in range(qty)
                ]
        screw_kind = ph["screw_kind"]
        if screw_kind is None:
            if thickness >= 31.75:
                screw_kind = "pocket-screw-2-1-2"
            elif thickness >= 16.5:
                screw_kind = "pocket-screw-1-1-4"
            else:
                screw_kind = "pocket-screw-1"
        cost = (
            ph["unit_cost"]
            if ph["unit_cost"] is not None
            else float(data["prices"].get(screw_kind, 0.08) or 0.08)
        )
        edge_coord = setback if edge[1] == "-" else span_edge - setback
        for idx, pos in enumerate(offsets, 1):
            require(
                bore_d / 2.0 < pos < span_rem - bore_d / 2.0,
                f"Pocket-hole offset ({pos:g} mm) does not fit on {piece.id} ({ph['id']})",
            )
            if mate is not None:
                # Test backing on the named interface, at the nominal mid-
                # thickness exit. Jig angle and physical engagement need review.
                for axis, local in ((rem_axis, pos), (face_axis, thickness * 0.5)):
                    station = piece.origin[axis] + local
                    require(mate.origin[axis] + 1e-5 < station < mate.origin[axis] + mate.size[axis] - 1e-5,
                            f"Pocket {ph['id']}-{idx:02d} misses {mate.id} at {'XYZ'[axis]}={station:g} mm")
            uv = [edge_coord if ax == edge_axis else pos for ax in other]
            op = Op(
                f"{ph['id']}-{idx:02d}",
                piece.id,
                face,
                tuple(uv),
                (bore_d,),
                bore_depth,
                "pocket-hole",
            )
            solids.local(piece, op)
            b.job.operations.append(op)
            world = list(piece.origin)
            world[face_axis] += piece.size[face_axis] if face[1] == "+" else 0.0
            world[edge_axis] += edge_coord
            world[rem_axis] += pos
            b.job.hardware.append(
                Hardware(f"{ph['id']}-screw-{idx:02d}", screw_kind, piece.id, tuple(world), cost)
            )
    connections.apply(b.job, data["connections"], data["prices"])
    keepout_ids = {k.id for k in b.job.keepouts}
    for ft in data["flip_tops"]:
        for pid in ft["pieces"]:
            require(pid in by_id, f"Unknown piece {pid} in flip_tops {ft['id']}")
        for kid in ft["keepouts"]:
            require(kid in keepout_ids, f"Unknown keepout {kid} in flip_tops {ft['id']}")
        b.job.flip_tops.append(
            FlipTop(ft["id"], ft["pieces"], ft["keepouts"], ft["axis"], ft["pivot"], ft["sweep_deg"])
        )


def parse(data: dict) -> Job:
    data = settings(data)
    b = Builder(data)
    b.job.appearance = data.get("appearance")
    b.job.steps.append(
        "Verify actual stock, hardware templates and clearances on scrap. Label each piece from its cut list."
    )
    if data.get("frame") == "explicit":
        styles = []
    elif data["family"] in FRAMED:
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
    screw_paths = joints.apply(b.job, data["screw_joints"])
    joints.fittings(b.job, data["pull_mounts"], data["pending_slides"], screw_paths)
    if data["cart_motion"] is not None:
        require(
            data.get("frame") == "explicit" and not data["wings"],
            "Use cart_motion with an explicit frame without folding panels",
        )
        b.job.cart_motion = _cart_motion(data["cart_motion"], b.job)
    steps = b.job.steps
    if data.get("frame") == "explicit":
        from .. import instructions as _inst

        wing_ids = {w.piece for w in b.job.wings} | {
            w.cleat for w in b.job.wings if w.cleat
        }
        order = _inst.connected_order(b.job)
        present_stages = {
            order.get(p.role, _inst.explicit_stage_for(p.role))[0]
            for p in b.job.pieces
            if p.id not in wing_ids and p.role not in ("wing", "wing-cleat")
        }
        explicit_step_text = {
            1: "Assemble the base, legs, aprons, and rails. Dry-fit each frame and check diagonals and bearing surfaces before fastening.",
            2: "Fit case sides, backs, cleats, and shelves square to the frame. Verify interior clearances before securing.",
            3: "Route edge profiles, check overhangs on all sides, and fasten the top using movement-allowing clips or slots.",
            4: "Assemble drawer boxes, align slide pairs or hinges, and set even reveals before attaching fronts and pulls.",
            5: "Fit and secure custom fixture boards and panels. Check alignment and clearances before tightening fasteners.",
        }
        if b.job.connections:
            explicit_step_text[1] = "Dry-fit the supporting pieces. Check their positions and square the assembly before fastening."
            explicit_step_text[2] = "Check spacing and offsets. Match each joint to the receiving piece and confirm the fastener schedule."
            explicit_step_text[3] = "Check overhangs and movement at the top. Match each joint to the scheduled pieces."
            explicit_step_text[5] = "Dry-fit the remaining members. Match each fastener to its entry face and receiving piece."
        if data.get("requirements", {}).get("joints") and any(
            row["kind"] == "dowel" for row in b.job.connections
        ):
            explicit_step_text[1] = (
                "Match the -a and -b bores by station ID. Test the dowel fit on scrap. "
                "Dry-fit the supports and square them before clamping."
            )
            explicit_step_text[2] = (
                "Dry-fit each row between the supports. Check clearances and diagonals, "
                "then close opposing joints together with even clamp pressure."
            )
        for st in sorted(present_stages):
            steps.append(explicit_step_text[st])
        if data["wings"]:
            steps.append(
                "Install folding brackets and hinged wings. Verify level alignment when deployed and full clearance when folded."
            )
        if b.job.cart_motion and b.job.cart_motion["swivel_offsets"]:
            steps.append(
                "Caster stations locate plate centers. Check the specified swivel offsets "
                "and the full brake sweep before drilling."
            )
    else:
        if b.job.cart_motion and b.job.cart_motion["swivel_offsets"]:
            steps.append(
                "Caster stations locate plate centers. Check the specified swivel offsets "
                "and the full brake sweep before drilling."
            )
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
        # Assembly plates share a shelf stage after the fronts and before the top.
        shelf_steps = []
        if "lower-shelf" in styles:
            shelf_steps.append(
                "Fit the lower shelf between the posts on both support rails. Check bearing and confirm the fastening method."
            )
        if data["case"]["shelves"] and ("doors" in styles or "shelves" in styles):
            shelf_steps.append(
                "Install four pins per adjustable shelf in the middle holes. Keep all four pins at the same level when adjusting."
            )
        if shelf_steps:
            steps.append(" ".join(shelf_steps))
        if "frame" in data and data["frame"] != "explicit":
            steps.append(
                "Check the rail pilots before fastening the replaceable top from above. Set heads flush to suit the chosen fastener."
            )
        if data["extra_boards"] or data["extra_panels"] or data["drawer_stacks"]:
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
