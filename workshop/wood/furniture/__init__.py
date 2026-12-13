"""Configurable furniture with sheet casework, lumber frames and hardware stations."""

from pathlib import Path

from ... import core
from ...parts.catalog import number, require, schema
from ..types import Job
from .cases import cabinet, feet
from .frame import frame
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


def settings(data):
    require(
        isinstance(data, dict) and data.get("family") in FAMILIES, "Unknown wood family"
    )
    framed = data["family"] in FRAMED
    defaults = {"case": {}, "hardware": {}, "prices": {}}
    data = defaults | data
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
    prices = table(data, "prices", PRICES)
    for key, v in prices.items():
        number(v, key, 0, 100000)
    return data | {"case": case, "hardware": fittings, "prices": prices}


def parse(data: dict) -> Job:
    data = settings(data)
    b = Builder(data)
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
        z = data["case"]["plinth_mm"]
        feet(b, w, d)
        if z:
            b.job.steps.append(
                "Square and secure the recessed plinth before adding the case."
            )
        styles = [data["case"]["fronts"]]
        cabinet(b, "case", styles[0], (0, 0, z), (w, d, h - z))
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
    steps.append(
        "Review load capacity, joints, stability and restraints before use. Fit anchorage appropriate to the site."
    )
    return b.job
