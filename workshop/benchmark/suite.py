"""Public briefs and the fixed, synthetic Workshop 16 challenge protocol."""

import hashlib
import json
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .. import core
from ..buildings.starter import starter as building
from ..cabinet.layout import starter as cabinet
from ..custom import starter as custom
from ..parts.design import starter as part
from ..plans.starter import starter as plan
from ..variants import change

VERSION = "workshop-16.1"
TASKS = {
    "plate": (
        "Recreate a mounting plate",
        "part",
        (
            "Make a 96 × 60 × 6 mm plate with 6 mm corner radii and four normal M4 bores. "
            "The centers are at X = ±36, Y = ±18 mm about the plate center. Keep the default ±0.1 mm bore tolerance. "
            "Supply the six dimensions in mm. Pitch means center-to-center distance."
        ),
    ),
    "enclosure": (
        "Fit a controller board",
        "custom",
        (
            "Use the open tray and centered 90 × 60 mm PCB. The four mounting holes are inset 5 mm from each board edge. "
            "Leave 2.6 mm around each board edge inside 2.4 mm walls. Use a 3 mm floor with 8 mm posts, "
            "9 mm bosses and 3.4 mm through bores. Electronics rise 14 mm above the post tops and require "
            "2 mm headroom. Provide a centered 20 mm clear port in the front face at the supplied elevation. "
            "Give the ten parameters in mm. Edge is the boss center inset from the OUTSIDE of the tray."
        ),
    ),
    "plan": (
        "Revise the garden studio",
        "plan",
        (
            "On the supplied plan, widen the south entry D1 to 40 inches and move its first jamb to 27 inches "
            "from the south wall start. Preserve the hinge, swing, room boundaries, window and interior door "
            "positions, exterior access to every room, and plotted scale. Return the five specified fields in "
            "source units, including the unchanged control values."
        ),
    ),
    "shed": (
        "Reconcile a shed takeoff",
        "building",
        (
            "Build the supplied 16 × 12 ft shed at 5 in 12 roof pitch with 12 in overhang and 10% allowance. "
            "Give the pitch numerator, overhang in inches, allowance percent, framing cut count, and EVERY "
            "takeoff row, including zero rows. Each row is [net, with allowance] in m for timbers and m² "
            "for surfaces, within 0.001 of the unrounded values. Do not mix cutting blanks with net lengths."
        ),
    ),
    "cabinet": (
        "Nest eight cabinet panels",
        "cabinet",
        (
            "Place all eight panels on as few 2440 × 1220 mm sheets as possible. Reserve 5 mm trim at "
            "all four edges and a 3.2 mm gap between pieces. Grain runs along the 2440 mm X axis. "
            "Use separate sheet IDs for different materials. Submit [sheet number, x, y, rotated] for each ID. "
            "Use positive integer IDs, lower-left mm coordinates from the full sheet corner, and a JSON boolean "
            "for a quarter turn. The provided schedule uses unrotated width × height. No shared material between panels."
        ),
    ),
    "audit": (
        "Diagnose a defective drawing",
        "part",
        (
            "Compare audit.toml to the approved specification in audit-spec.toml. Identify ONLY changed "
            "dimension keys, even if a solid still passes its geometry checks. Map each finding to "
            "[observed mm, corrected mm]. Remove the placeholder key. Unfounded findings count against precision."
        ),
    ),
}
TAKEOFF = {
    "Floor deck": [17.83738, 19.62112],
    "Exterior walls": [37.25412, 40.97953],
    "Gable ends": [2.78709, 3.0658],
    "Partition faces": [0, 0],
    "Roof deck": [25.36253, 27.89878],
    "Timber 38.1 x 88.9 mm": [184.62202, 203.08422],
    "Timber 38.1 x 139.7 mm": [55.118, 60.6298],
    "Timber 38.1 x 184.15 mm": [56.3118, 61.94298],
    "Timber 184.15 x 88.9 mm": [3.9624, 4.35864],
}
PANELS = {
    "left": (314, 1200, "height"),
    "right": (314, 1200, "height"),
    "bottom": (764, 314, "width"),
    "top": (764, 314, "width"),
    "shelf-01": (762, 304, "width"),
    "shelf-02": (762, 304, "width"),
    "shelf-03": (762, 304, "width"),
    "back": (800, 1200, "none"),
}
# Hand-checked positive controls. These never stand in for agent results.
CONTROL = {
    "plate": {
        "width_mm": 96,
        "depth_mm": 60,
        "height_mm": 6,
        "pitch_x_mm": 72,
        "pitch_y_mm": 36,
        "corner_mm": 6,
    },
    "enclosure": {
        "width": 100,
        "depth": 70,
        "height": 27,
        "wall": 2.4,
        "floor": 3,
        "edge": 10,
        "boss": 9,
        "post": 8,
        "bore": 3.4,
        "port": 20,
    },
    "plan": {
        "doors.D1.width": 40,
        "doors.D1.offset": 27,
        "doors.D2.width": 32,
        "windows.W1.offset": 93,
        "scale": 48,
    },
    "shed": {
        "pitch": 5,
        "overhang": 12,
        "waste_percent": 10,
        "cuts": 160,
        "takeoff": TAKEOFF,
    },
    "cabinet": {
        "left": [1, 5, 5, True],
        "right": [1, 1208.2, 5, True],
        "bottom": [1, 5, 322.2, False],
        "top": [1, 772.2, 322.2, False],
        "shelf-01": [1, 1539.4, 322.2, False],
        "shelf-02": [1, 5, 639.4, False],
        "shelf-03": [1, 770.2, 639.4, False],
        "back": [2, 5, 5, False],
    },
    "audit": {"height_mm": [4, 5], "pitch_x_mm": [54, 60], "corner_mm": [3, 5]},
}


def sources():
    good = part("audit", "plate", "M4").encode()
    faulty = good
    for key, value in (("pitch_x_mm", 54), ("height_mm", 4), ("corner_mm", 3)):
        faulty = change(faulty, "dimensions." + key, str(value))
    return {
        "plate": part("plate", "plate", "M4").encode(),
        "enclosure": custom("enclosure").encode(),
        "plan": plan("plan", "in").encode(),
        "shed": building("shed", "in").encode(),
        "cabinet": cabinet("cabinet").encode(),
        "audit": faulty,
        "audit-spec": good,
    }


def canonical(data):
    return json.dumps(
        data, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def digest(data):
    return hashlib.sha256(canonical(data)).hexdigest()


def template():
    def blanks(item):
        if isinstance(item, dict):
            return {k: blanks(v) for k, v in item.items()}
        if isinstance(item, list):
            return [None] * len(item)
        return None

    answers = blanks(CONTROL)
    answers["audit"] = {"replace_with_dimension_key": [None, None]}
    return {
        "suite": VERSION,
        "agent": "",
        "model": "",
        "skill": "",
        "trial": "",
        "seconds": None,
        "cost_usd": None,
        "answers": answers,
        "captions": {k: "" for k in TASKS},
    }


def contents():
    cases = {k + ".toml": v.replace(b"\r\n", b"\n") for k, v in sources().items()}
    schedule = "id,material,width_mm,height_mm,grain\n" + "".join(
        f"{key},{'hardboard-6' if key == 'back' else 'birch-ply-18'},{w},{h},{grain}\n"
        for key, (w, h, grain) in PANELS.items()
    )
    cases["panels.csv"] = schedule.encode()
    cases["cutting.toml"] = (
        (core.ROOT / "examples/cutting/cutting.toml")
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    cases["submission.json"] = (json.dumps(template(), indent=2) + "\n").encode()
    brief = f"""# CAD Workshop · {VERSION}

Use the same installed Workshop engine, hardware profile generic-pla and resource budget across trials.
Start the clock when the brief is opened. Work in disposable projects. Each task starts from its named TOML.
Use ordinary Workshop tools to build and inspect the result. Return one filled submission.json without additional keys.
Provide an agent label, exact model version, skill configuration and a unique trial label. Keep identities private.
Record elapsed seconds through final submission and marginal operating cost in USD for the WHOLE attempt.
Use null for unavailable measurements. Include failed attempts. Zero cost means verified zero marginal expense.
Supply one short review caption per task describing the design choice, finding or limitation. Use plain text.

"""
    for i, (key, (title, _, prompt)) in enumerate(TASKS.items(), 1):
        brief += f"## {i}. {title} ({key})\n\n{prompt}\n\n"
    brief += """Use numbers, never formulas or executable code. All lengths are mm except the indicated inch fields.
Accuracy and fabrication checks use regenerated exports. A separate reviewer grades presentation from
0 to 5 per drawing for legibility, layout, explanation, visible interfaces and review usefulness.
A complete score also needs measured time and cost. Safety, code approval and physical fit are outside this test.
"""
    cases["BRIEF.md"] = brief.encode()
    return cases


def pack():
    out = BytesIO()
    with ZipFile(out, "w") as archive:
        for name, data in contents().items():
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    return out.getvalue()
