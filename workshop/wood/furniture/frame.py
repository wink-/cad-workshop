"""Lumber frames carrying replaceable sheet tops and optional case modules."""

import itertools

from ...parts.catalog import require
from ..types import Hardware, Piece
from .cases import cabinet


def caster_blocks(b, w, d, inset, wide, narrow, casters, *, imperial=False):
    bt = casters["block_thickness_mm"]
    px, py = casters["plate_mm"]
    margin = 19.05 if imperial else 20
    bx = max(wide, px + margin)
    by = max(narrow, py + margin)
    per_row = casters["count"] // 2
    require(
        2 * by < d - 2 * inset and per_row * bx < w - 2 * inset,
        "Caster backing blocks do not fit within the footprint",
    )
    xs = (
        [inset]
        if per_row == 1
        else [
            inset + i * (w - 2 * inset - bx) / (per_row - 1)
            for i in range(per_row)
        ]
    )
    mat = casters["block_material"]
    cost = casters["unit_cost"]
    idx = 0
    for end, y in (("front", inset), ("rear", d - inset - by)):
        for col, x in enumerate(xs, 1):
            idx += 1
            block = b.sheet(
                f"caster-block-{end}-{col:02}",
                "caster-block",
                (x, y, 0),
                (bx, by, bt),
                material=mat,
                grain="width",
            )
            b.job.hardware.append(
                Hardware(
                    f"caster-{idx:02}",
                    "caster",
                    block.id,
                    (x + bx / 2, y + by / 2, 0.0),
                    cost,
                )
            )
    return bt


def frame(b, data):
    cfg = data["frame"]
    w, d, h = (data[key + "_mm"] for key in ("width", "depth", "height"))
    narrow = cfg["thickness_mm"]
    wide = cfg["width_mm"]
    bays = cfg["bays"]
    n = len(bays)
    sections = cfg["top_sections"]
    inset = cfg["inset_mm"]
    sill = cfg["lower_rail_z_mm"]
    require(
        n % sections == 0, "Use an equal number of frame bays under each top section"
    )
    require(
        wide >= narrow and d >= 2 * (narrow + inset) + 100,
        "Check rail section and frame depth",
    )
    # Equally spaced interior posts center on the seams of the removable tops.
    posts = [inset] + [w * i / n - wide / 2 for i in range(1, n)] + [w - inset - wide]
    clear = [right - left - wide for left, right in itertools.pairwise(posts)]
    require(min(clear) >= 150, "Frame bays too narrow for legs and cross rails")
    length = w - 2 * inset
    rail_z = h - b.t - wide
    imperial = bool(data.get("_imperial_clearances", False))
    casters = data.get("casters")
    leg_z0 = 0
    if casters:
        bt = casters["block_thickness_mm"]
        require(
            sill >= bt,
            "Raise lower_rail_z_mm at least to caster block_thickness_mm",
        )
        require(
            rail_z - bt >= 150,
            "Frame is too short above caster backing blocks for the upper rails",
        )
        leg_z0 = caster_blocks(
            b, w, d, inset, wide, narrow, casters, imperial=imperial
        )
    else:
        require(rail_z >= 150, "Frame is too short for the upper rails")
    rows = (("front", inset), ("rear", d - inset - narrow))

    def board(name, role, origin, size, axes):
        return b.add(
            Piece(name, origin, size, cfg["material"], "board", axes, "width", role)
        )

    caster_spans = (
        [
            (p.origin[0], p.origin[0] + p.size[0])
            for p in b.job.pieces
            if p.role == "caster-block"
        ]
        if casters
        else []
    )
    rails = []
    for end, y in rows:
        rails.append(
            board(
                f"rail-{end}",
                "rail",
                (inset, y, rail_z),
                (length, narrow, wide),
                (0, 1, 2),
            )
        )
        for i, x in enumerate(posts, 1):
            idx = i - 1
            is_interior = 0 < idx < len(posts) - 1
            has_caster = any(x < cx1 and x + wide > cx0 for cx0, cx1 in caster_spans)
            has_lower_rail = is_interior and (
                bays[idx - 1] != "open" or bays[idx] != "open"
            )
            post_z0 = (
                sill
                if (
                    casters
                    and is_interior
                    and not has_caster
                    and sill > leg_z0
                    and has_lower_rail
                )
                else leg_z0
            )
            board(
                f"post-{i:02}-{end}",
                "leg",
                (x, y, post_z0),
                (wide, narrow, rail_z - post_z0),
                (2, 1, 0),
            )

    def cross(name, center):
        board(
            "cross-" + name,
            "brace",
            (center - narrow / 2, inset + narrow, rail_z),
            (narrow, d - 2 * (inset + narrow), wide),
            (1, 0, 2),
        )

    for i, x in enumerate(posts, 1):
        cross(f"post-{i:02}", x + wide / 2)
    for i, (style, span) in enumerate(zip(bays, clear), 1):
        name = f"bay-{i:02}"
        x = posts[i - 1] + wide
        cross(name, x + span / 2)
        if style == "open":
            continue
        if style != "lower-shelf":
            front = 0 if style == "shelves" else b.t + b.fittings["reveal_mm"]
            require(
                narrow >= max(front, b.case["back_mm"]) + 8,
                "Keep at least 8 mm of case bearing on each lower rail",
            )
        for end, y in rows:
            board(
                f"{name}-support-{end}",
                "support",
                (x, y, sill),
                (span, narrow, wide),
                (0, 1, 2),
            )
        z = sill + wide
        clr = 1.5875 if imperial else 2
        if style == "lower-shelf":
            require(z + b.t < rail_z, "Leave room above the lower shelf.")
            b.sheet(f"{name}-lower-shelf", "shelf", (x + clr, inset, z),
                    (span - 2 * clr, d - 2 * inset, b.t))
            continue
        cabinet(
            b,
            name,
            style,
            (x + clr, inset, z),
            (span - 2 * clr, d - 2 * inset, rail_z - z - 2 * clr),
        )

    # Top sheets can be removed independently. The pilot bores stop in each rail.
    width = w / sections
    require(
        width >= 2 * (inset + wide) + 25, "Top section too narrow for fastener spacing"
    )
    for i in range(sections):
        name = f"top-{i + 1:02}"
        top = b.sheet(name, "top", (i * width, 0, h - b.t), (width, d, b.t))
        for rail, (end, y) in zip(rails, rows):
            for hand, u in (("left", inset + wide), ("right", width - inset - wide)):
                label = f"{end}-{hand}"
                uv = (u, y + narrow / 2)
                b.drill(top, label + "-clear", "z+", uv, 5, b.t, "through")
                b.drill(
                    rail,
                    name + "-" + hand,
                    "z+",
                    (i * width + u - inset, narrow / 2),
                    3,
                    25,
                )
                b.fitting(top, label + "-screw", "top-screw", "z+", uv)
