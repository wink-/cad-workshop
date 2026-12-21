"""Two-piece joinery studies. Dimensions and operations share one XYZ datum."""

import re
from pathlib import Path

from .. import core
from ..parts.catalog import number, require, schema
from .appearance import normalize_appearance
from .types import Hardware, Job, Op, Piece

_PANEL = ("side_thickness_mm", "mate_thickness_mm", "housing_depth_mm")
_FIELDS = {
    "dado": (*_PANEL, "shelf_z_mm", "slot_allowance_mm"),
    "rabbet": _PANEL,
    "dowel": (
        "seam_y_mm",
        "dowel_count",
        "edge_offset_mm",
        "dowel_diameter_mm",
        "dowel_length_mm",
        "end_gap_mm",
        "dowel_unit_cost",
    ),
    "mortise-tenon": (
        "stile_width_mm",
        "rail_height_mm",
        "rail_z_mm",
        "tenon_thickness_mm",
        "tenon_height_mm",
        "tenon_length_mm",
        "end_gap_mm",
    ),
}
FAMILIES = tuple(_FIELDS)
_ZERO_OK = {"rail_z_mm", "clearance_mm", "end_gap_mm", "slot_allowance_mm"}


_IMPERIAL_STARTERS = {
    "dado": """# Two pieces of test stock, assembled outside dimensions in inches.
name = "dado"
kind = "wood"
family = "dado"
units = "in"
currency = "USD"
width_in = 8
depth_in = 4.5
height_in = 6
material = "birch-ply"

# Replace both thicknesses with measured values.
side_thickness_in = 0.75
mate_thickness_in = 0.75
housing_depth_in = 0.25   # into the side from X+
clearance_in = 0.015      # between the shelf end and housing root
shelf_z_in = 2.75         # underside above the side bottom
slot_allowance_in = 0.01  # extra space above the shelf
""",
    "rabbet": """# The top of the cap sits flush with the top of the vertical side.
name = "rabbet"
kind = "wood"
family = "rabbet"
units = "in"
currency = "USD"
width_in = 8
depth_in = 4.5
height_in = 6
material = "birch-ply"

side_thickness_in = 0.75
mate_thickness_in = 0.75  # measured cap thickness
housing_depth_in = 0.25   # into the side from X+
clearance_in = 0.015      # between the cap end and rabbet root
""",
    "dowel": """# Two planks with long grain along X. Use the same left end as datum.
name = "dowel"
kind = "wood"
family = "dowel"
units = "in"
currency = "USD"
width_in = 8
depth_in = 5
height_in = 0.75  # common 3/4" board thickness
material = "maple"

seam_y_in = 2.5         # front plank width
dowel_count = 3         # equally spaced
edge_offset_in = 1.25   # outer hole centers from left and right ends
dowel_diameter_in = 0.3125
dowel_length_in = 1.5
clearance_in = 0.005    # total increase in bore diameter
end_gap_in = 0.0625     # extra depth beyond each pin tip
dowel_unit_cost = 0.15  # example price per pin
""",
    "mortise-tenon": """# Vertical stile on the left, horizontal rail on the right.
name = "mortise-tenon"
kind = "wood"
family = "mortise-tenon"
units = "in"
currency = "USD"
width_in = 8
depth_in = 1     # common 4/4 board thickness
height_in = 6
material = "maple"

stile_width_in = 2.25
rail_height_in = 2.25
rail_z_in = 2            # rail underside above the stile bottom
tenon_thickness_in = 0.375
tenon_height_in = 1.25
tenon_length_in = 1
clearance_in = 0.01      # total increase in each mortise opening dimension
end_gap_in = 0.0625      # extra depth beyond the tenon tip
""",
}


def starter(name: str, family: str, units: str = "mm") -> str:
    core.valid_name(name)
    require(family in FAMILIES, "Unknown joinery family")
    require(units in ("in", "mm"), "Choose units 'in' or 'mm'")
    if units == "in":
        return _IMPERIAL_STARTERS[family].replace(
            f'name = "{family}"', f'name = "{name}"', 1
        )
    path = Path(__file__).parents[2] / "examples" / "joinery" / f"{family}.toml"
    return path.read_text(encoding="utf8").replace(
        f'name = "{family}"', f'name = "{name}"'
    )


def parse(data: dict) -> Job:
    require(
        isinstance(data, dict) and data.get("family") in FAMILIES,
        "Unknown joinery family",
    )
    family = data["family"]
    fields = {
        "name",
        "kind",
        "family",
        "units",
        "currency",
        "material",
        "width_mm",
        "depth_mm",
        "height_mm",
        "clearance_mm",
    }
    schema(
        {
            k: v
            for k, v in data.items()
            if k not in ("appearance", "_imperial_clearances")
        },
        fields.union(_FIELDS[family]),
        family,
    )
    app = normalize_appearance(data.get("appearance"))
    require(
        data["kind"] == "wood" and data["units"] == "mm",
        "Expected a wood project in mm",
    )
    for key in ("name", "material"):
        require(isinstance(data[key], str), f"Use a portable {key} ID")
        core.valid_name(data[key])
    currency = data["currency"]
    require(
        isinstance(currency, str) and re.fullmatch("[A-Z]{3}", currency),
        "Use a three-letter uppercase currency",
    )
    for key, value in data.items():
        if key.endswith("_mm"):
            number(value, key, 0 if key in _ZERO_OK else 1)
    if family in ("dado", "rabbet"):
        return _housing(data, app)
    if family == "dowel":
        return _dowel(data, app)
    return _mortise(data, app)


def _housing(d, appearance=None):
    """The mate bears on the lower shoulder. At the top a rabbet is open."""
    w, y, h = d["width_mm"], d["depth_mm"], d["height_mm"]
    t, m = d["side_thickness_mm"], d["mate_thickness_mm"]
    cut, gap = d["housing_depth_mm"], d["clearance_mm"]
    require(w >= t + 1, "Width must extend beyond the side")
    require(cut <= t - 1, "Keep at least 1 mm behind the housing")
    require(cut >= gap + 1, "Leave at least 1 mm of engagement after clearance")
    x = t - cut + gap
    if d["family"] == "dado":
        mate = "shelf"
        bottom = d["shelf_z_mm"]
        opening = m + d["slot_allowance_mm"]
        require(bottom + opening <= h - 1, "Keep at least 1 mm above the dado")
    else:
        mate = "cap"
        bottom, opening = h - m, m
        require(bottom >= 1, "Leave a shoulder below the rabbet")
    side = Piece(
        "side",
        (0, 0, 0),
        (t, y, h),
        d["material"],
        axes=(1, 2, 0),
        grain="height",
        role="side",
    )
    panel = Piece(mate, (x, 0, bottom), (w - x, y, m), d["material"], role=mate)
    op = Op("housing", "side", "x+", (0, bottom), (y, opening), cut, d["family"])
    return Job(
        [side, panel],
        [op],
        [],
        [
            f"Check measured side and {mate} thicknesses. Mark the front and bottom datums.",
            f"Check a {cut:g} mm deep {d['family']} from front to back in scrap. Set its lower edge at Z = {bottom:g} mm.",
            f"Seat the {mate} on the lower shoulder. Allow {gap:g} mm behind its end and verify square before bonding.",
        ],
        appearance=appearance,
    )


def _dowel(d, appearance=None):
    """Edge-join two planks with pairs of coaxial blind seats along Y."""
    w, depth, h = d["width_mm"], d["depth_mm"], d["height_mm"]
    seam, edge = d["seam_y_mm"], d["edge_offset_mm"]
    dia, length = d["dowel_diameter_mm"], d["dowel_length_mm"]
    bore = dia + d["clearance_mm"]
    cut = length / 2 + d["end_gap_mm"]
    n = d["dowel_count"]
    require(type(n) is int and 2 <= n <= 64, "Use 2 to 64 dowels")
    price = number(d["dowel_unit_cost"], "dowel_unit_cost", 0)
    require(min(seam, depth - seam) >= cut + 1, "Keep 1 mm beyond both blind bores")
    require(
        h >= bore + 2 and edge >= bore / 2 + 1, "Keep bores 1 mm inside the stock edges"
    )
    pitch = (w - 2 * edge) / (n - 1)
    require(pitch >= bore + 1, "Leave at least 1 mm between dowel bores")
    require(
        w >= max(h, seam, depth - seam), "Run the long grain of both planks along X"
    )
    front = Piece(
        "front", (0, 0, 0), (w, seam, h), d["material"], "board", role="plank"
    )
    rear = Piece(
        "rear", (0, seam, 0), (w, depth - seam, h), d["material"], "board", role="plank"
    )
    ops = []
    pins = []
    for i in range(n):
        label = f"dowel-{i + 1:02}"
        x = edge + i * pitch
        for piece, face in (("front", "y+"), ("rear", "y-")):
            ops.append(
                Op(
                    f"{label}-{piece}",
                    piece,
                    face,
                    (x, h / 2),
                    (bore,),
                    cut,
                    "dowel-bore",
                )
            )
        pins.append(
            Hardware(
                label,
                f"dowel-{dia:.12g}x{length:.12g}-mm".replace(".", "p"),
                "front",
                (x, seam, h / 2),
                price,
            )
        )
    return Job(
        [front, rear],
        ops,
        pins,
        [
            "Mark the same left end and bottom on both planks. Check the mating edges for straightness.",
            f"Verify the {bore:g} mm bores from the common left end and test {dia:g} x {length:g} mm dowels in scrap.",
            f"Center the pins at the seam. Check {d['end_gap_mm']:g} mm beyond each tip and dry-fit the two faces flush.",
        ],
        appearance=appearance,
    )


def _mortise(d, appearance=None):
    """Four non-overlapping rail cuts leave an integral, centered tenon."""
    width, depth, h = d["width_mm"], d["depth_mm"], d["height_mm"]
    stile_w, rail_h, z = d["stile_width_mm"], d["rail_height_mm"], d["rail_z_mm"]
    t, tall, length = (
        d["tenon_thickness_mm"],
        d["tenon_height_mm"],
        d["tenon_length_mm"],
    )
    slack = d["clearance_mm"]
    cut = length + d["end_gap_mm"]
    require(stile_w >= cut + 1, "Leave 1 mm of stile beyond the blind mortise")
    require(
        width >= stile_w + 1 and z + rail_h <= h, "Fit the rail within the assembly"
    )
    require(
        t + slack + 2 <= depth and tall + slack + 2 <= rail_h,
        "Leave 1 mm around the mortise inside the rail outline",
    )
    x = stile_w - length
    require(
        h >= max(stile_w, depth) and width - x >= max(rail_h, depth),
        "Run long grain up the stile and along the rail",
    )
    stile = Piece(
        "stile",
        (0, 0, 0),
        (stile_w, depth, h),
        d["material"],
        "board",
        (2, 0, 1),
        role="stile",
    )
    rail = Piece(
        "rail",
        (x, 0, z),
        (width - x, depth, rail_h),
        d["material"],
        "board",
        (0, 2, 1),
        role="rail",
    )

    a, b = (depth - t) / 2, (rail_h - tall) / 2
    pocket = Op(
        "mortise",
        "stile",
        "x+",
        (a - slack / 2, z + b - slack / 2),
        (t + slack, tall + slack),
        cut,
        "mortise",
    )
    ops = [
        pocket,
        Op("front-cheek", "rail", "y-", (0, 0), (length, rail_h), a, "tenon-cheek"),
        Op("rear-cheek", "rail", "y+", (0, 0), (length, rail_h), a, "tenon-cheek"),
        Op("lower-shoulder", "rail", "z-", (0, a), (length, t), b, "tenon-shoulder"),
        Op("upper-shoulder", "rail", "z+", (0, a), (length, t), b, "tenon-shoulder"),
    ]
    return Job(
        [stile, rail],
        ops,
        [],
        [
            f"Mark the rail underside {z:g} mm above the stile bottom. Reference the same front face on both boards.",
            f"Check a square-cornered mortise {cut:g} mm deep against a scrap fit sample.",
            f"Form both cheeks before the shoulders. Keep the {t:g} x {tall:g} mm tenon centered on the rail end.",
            f"Dry-fit the shoulders flush with the stile. Check {d['end_gap_mm']:g} mm beyond the tenon tip.",
        ],
        appearance=appearance,
    )
