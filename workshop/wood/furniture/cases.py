"""Butt-jointed case modules with removable shelves, doors or drawer boxes."""

import itertools
import math

from ...parts.catalog import require


def feet(b, w, d, z0=0):
    h = b.case["plinth_mm"]
    if not h:
        return
    toe = b.case["toe_mm"]
    t = b.t
    require(h >= t and d - toe >= 3 * t, "Check toe recess and plinth height")
    for hand, x in (("left", 0), ("right", w - t)):
        b.sheet("base-" + hand, "plinth", (x, toe, z0), (t, d - toe, h), 0)
    for end, y in (("front", toe), ("rear", d - t)):
        b.sheet("base-" + end, "plinth", (t, y, z0), (w - 2 * t, t, h), 1)


def shelves(b, name, sides, with_doors):
    t, bay = b.t, b.case
    count = bay["shelves"]
    if not count:
        return
    imperial = bool(getattr(b, "imperial", False))
    left, right = sides
    x, y, z = left.origin
    _, d, h = left.size
    width = right.origin[0] - x - t
    pitch = b.fittings["pin_pitch_mm"]
    setback = (76.2 if with_doors else 6.35) if imperial else (80 if with_doors else 5)
    side_gap = 1.5875 if imperial else 1
    back_gap = 6.35 if imperial else 5
    rows = (setback + 32, d - 37)
    require(d - setback >= 100, "Shelf depth too small for two support rows")
    step = (h - t) / (count + 1)
    levels = bay["shelf_bottoms_mm"] or [
        round(step * i, 5) for i in range(1, count + 1)
    ]
    # Leave clearance when adjacent shelves are shifted toward one another.
    require(
        levels[0] >= t + pitch + 10
        and h - levels[-1] >= 2 * t + pitch + 10
        and all(hi - lo >= 2 * pitch + t + 10 for lo, hi in itertools.pairwise(levels)),
        "Give each shelf room for three distinct pin positions",
    )
    for i, level in enumerate(levels, 1):
        label = f"shelf-{i:02}"
        b.sheet(
            f"{name}-{label}",
            "shelf",
            (x + t + side_gap, y + setback, z + level),
            (width - 2 * side_gap, d - setback - back_gap, t),
        )
        for panel, face in ((left, "x+"), (right, "x-")):
            for end, u in zip(("front", "rear"), rows):
                ref = f"{label}-{end}"
                for pos, delta in (("low", -pitch), ("mid", 0), ("high", pitch)):
                    b.drill(
                        panel,
                        ref + "-" + pos,
                        face,
                        (u, level - 3 + delta),
                        5,
                        10,
                        "pin-hole",
                    )
                b.fitting(panel, ref + "-pin", "shelf-pin", face, (u, level - 3))


def doors(b, name, sides, front):
    left, right = sides
    x, _, z = left.origin
    _, _, h = left.size
    w = right.origin[0] + b.t - x
    count = b.case["doors"]
    gap = b.fittings["reveal_mm"]
    pitch = b.fittings["pull_centers_mm"]
    edge = b.fittings["hinge_inset_mm"]
    width = (w - gap * (count + 1)) / count
    height = h - 2 * gap
    require(
        width >= 160 and height >= max(2 * edge + 100, pitch + 80),
        "Door too small for hinges or pull",
    )
    # Concealed hinge assumptions: 35 mm cup, 5 mm edge margin, 45 mm screw centers.
    hinge_count = 2 if height < 1000 else (3 if height < 1700 else 4)
    hands = ("left", "right") if count == 2 else (b.case["single_hinge"],)
    for i, hand in enumerate(hands):
        right_hung = hand == "right"
        panel = right if right_hung else left
        face = "x-" if right_hung else "x+"
        leaf = b.sheet(
            f"{name}-door-{hand}",
            "door",
            (x + gap + i * (width + gap), front, z + gap),
            (width, b.t, height),
            1,
            grain="height",
        )
        cup = width - 22.5 if right_hung else 22.5
        screw = width - 32 if right_hung else 32
        for k in range(hinge_count):
            y = edge + (height - 2 * edge) * k / (hinge_count - 1)
            label = f"hinge-{k + 1:02}"
            b.drill(leaf, label + "-cup", "y+", (cup, y), 35, 12, "hinge-cup")
            b.fitting(leaf, label, "hinge", "y+", (cup, y))
            for end, sign in (("low", -1), ("high", 1)):
                b.drill(leaf, f"{label}-{end}", "y+", (screw, y + sign * 22.5), 2.5, 9)
                b.drill(
                    panel,
                    f"{label}-plate-{end}",
                    face,
                    (37, gap + y + sign * 16),
                    2.5,
                    10,
                    "plate-pilot",
                )
        u = 45 if right_hung else width - 45
        b.fitting(leaf, "pull", "handle", "y-", (u, height / 2))
        for end, sign in (("low", -1), ("high", 1)):
            b.drill(
                leaf,
                "pull-" + end,
                "y-",
                (u, (height + sign * pitch) / 2),
                5,
                b.t,
                "handle",
            )


def drawers(b, name, sides, front):
    left, right = sides
    x, y, z = left.origin
    t, d, h = left.size
    w = right.origin[0] + t - x
    count = b.case["drawers"]
    stock = b.case["drawer_mm"]
    lengths = b.fittings["slide_length_mm"]
    if not isinstance(lengths, list):
        lengths = [lengths] * count
    gap = b.fittings["reveal_mm"]
    clearance = b.fittings["slide_clearance_mm"]
    pitch = b.fittings["pull_centers_mm"]
    ratios = b.case["drawer_ratios"] or [1] * count
    imperial = bool(getattr(b, "imperial", False))
    unit_height = (h - gap * (count + 1)) / sum(ratios)
    margin = t + (3.175 if imperial else 4)
    # Full overlay fronts fasten directly to each drawer box.
    box_w = w - 2 * (t + clearance)
    box_x = x + t + clearance
    box_y = front + t
    require(box_w - 2 * stock > pitch + 40, "Drawer box too narrow for pull spacing")
    face_z = z + gap
    for i, (ratio, length) in enumerate(zip(ratios, lengths, strict=True)):
        require(
            d >= length + 5,
            f"Slide length leaves too little setback for the drawer back ({name}, drawer {i + 1})",
        )
        fh = unit_height * ratio
        wall = fh - 2 * margin - stock
        require(
            wall >= 60, "Drawer layout leaves less than 60 mm of drawer side height"
        )
        ref = f"{name}-drawer-{i + 1:02}"
        bottom = face_z + margin
        side_z = bottom + stock
        face = b.sheet(
            ref + "-face",
            "drawer-front",
            (x + gap, front, face_z),
            (w - 2 * gap, t, fh),
            1,
        )
        material = b.case["drawer_material"]
        b.sheet(
            ref + "-floor",
            "drawer-bottom",
            (box_x, box_y, bottom),
            (box_w, length, stock),
            material=material,
        )
        ends = []
        for end, v in (("front", box_y), ("rear", box_y + length - stock)):
            ends.append(
                b.sheet(
                    ref + "-" + end,
                    "drawer-end",
                    (box_x + stock, v, side_z),
                    (box_w - 2 * stock, stock, wall),
                    1,
                    material=material,
                )
            )
        b.fitting(face, "pull", "handle", "y-", ((w - 2 * gap) / 2, fh / 2))
        for hand, sign in (("left", -1), ("right", 1)):
            b.drill(
                face,
                "pull-" + hand,
                "y-",
                ((w - 2 * gap + sign * pitch) / 2, fh / 2),
                5,
                t,
                "handle",
            )
            b.drill(
                ends[0],
                "pull-" + hand,
                "y-",
                ((box_w - 2 * stock + sign * pitch) / 2, fh / 2 - margin - stock),
                5,
                stock,
                "handle",
            )
        for panel, hand, u, inside, outside in (
            (left, "left", box_x, "x+", "x-"),
            (right, "right", box_x + box_w - stock, "x-", "x+"),
        ):
            side = b.sheet(
                ref + "-" + hand,
                "drawer-side",
                (u, box_y, side_z),
                (stock, length, wall),
                0,
                material=material,
            )
            at = side_z + 25 - z
            label = f"slide-{i + 1:02}"
            b.fitting(panel, label, "slide", inside, (length / 2, at), length_mm=length)
            for end, pos in (("front", 37), ("rear", length - 45)):
                b.drill(
                    panel, label + "-" + end, inside, (pos, at), 2.5, 9, "slide-pilot"
                )
                b.drill(
                    side,
                    "slide-" + end,
                    outside,
                    (pos + y - box_y, 25),
                    2.5,
                    9,
                    "slide-pilot",
                )
        face_z += fh + gap


def cabinet(b, name, style, origin, size):
    x, front, z = origin
    w, d, h = size
    t = b.t
    back = b.case["back_mm"]
    inset = 0 if style == "shelves" else t + b.fittings["reveal_mm"]
    body = d - inset - back
    y = front + inset
    require(w >= 200 and body >= 160 and h >= 160, "Case opening is too small")
    sides = []
    for hand, u in (("left", x), ("right", x + w - t)):
        sides.append(
            b.sheet(
                name + "-" + hand, "side", (u, y, z), (t, body, h), 0, grain="height"
            )
        )
    for end, v in (("base", 0), ("cap", h - t)):
        shelf = b.sheet(
            name + "-" + end, "case-end", (x + t, y, z + v), (w - 2 * t, body, t)
        )
        for panel, hand, outward in zip(sides, ("left", "right"), ("x-", "x+")):
            for edge, u in (("front", 37), ("rear", body - 37)):
                uv = (u, v + t / 2)
                ref = end + "-" + edge
                b.drill(panel, ref + "-clear", outward, uv, 4.5, t, "through")
                b.drill(shelf, hand + "-" + edge, outward, (u, t / 2), 3, 25)
                b.fitting(panel, ref + "-screw", "case-screw", outward, uv)
    max_w = 1200 if h > 1200 else 2400
    if w <= max_w:
        b.sheet(
            name + "-back",
            "back",
            (x, front + d - back, z),
            (w, back, h),
            1,
            material=b.case["back_material"],
            grain="none",
        )
    else:
        n_backs = math.ceil(w / max_w)
        panel_w = w / n_backs
        for i in range(1, n_backs + 1):
            b.sheet(
                f"{name}-back-{i:02}",
                "back",
                (x + (i - 1) * panel_w, front + d - back, z),
                (panel_w, back, h),
                1,
                material=b.case["back_material"],
                grain="none",
            )
    if style == "drawers":
        drawers(b, name, sides, front)
    else:
        shelves(b, name, sides, style == "doors")
        if style == "doors":
            doors(b, name, sides, front)
