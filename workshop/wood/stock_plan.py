"""Purchase lengths are independent of finished blanks and layout parameters."""

from __future__ import annotations

from math import isfinite

from ..parts.catalog import require


def _sizes(values, scale, *, section=False):
    require(isinstance(values, list) and (len(values) == 2 if section else 1 <= len(values) <= 32),
            "Supply two actual section dimensions." if section else "Supply 1 to 32 board lengths.")
    result = []
    for value in values:
        require(type(value) in (int, float) and 0 < value <= 100000 and isfinite(value),
                "Use positive numeric stock dimensions, independent of layout parameters.")
        mm = round(value * scale, 5)
        require(0 < mm <= 100000, "Stock dimensions must be positive and at most 100 m.")
        result.append(mm)
    return sorted(result if section else set(result))


def read(source, *, scale=None):
    """Return native mm fields from a program or an already normalized design."""
    suffix = "_mm" if scale is None else ""
    scale = scale or 1
    plan = {}
    if "board_lengths" + suffix in source:
        plan["board_lengths_mm"] = _sizes(source["board_lengths" + suffix], scale)
    rules = source.get("board_rules", [])
    require(isinstance(rules, list) and len(rules) <= 32, "Use up to 32 board section rules.")
    seen = set()
    for rule in rules:
        require(isinstance(rule, dict) and set(rule) == {"section" + suffix, "lengths" + suffix},
                "Each board rule needs an actual section and purchase lengths.")
        section = _sizes(rule["section" + suffix], scale, section=True)
        require(tuple(section) not in seen, "Use one purchase rule per board section.")
        seen.add(tuple(section))
        lengths = _sizes(rule["lengths" + suffix], scale)
        if "board_lengths_mm" in plan:
            require(set(lengths) <= set(plan["board_lengths_mm"]),
                    "Section lengths conflict with the overall board lengths in the plan.")
        plan.setdefault("board_rules", []).append(dict(section_mm=section, lengths_mm=lengths))
    return plan


def check_pieces(plan, pieces, *, board_trim_mm=0):
    """Screen a single blank. Kerf between adjacent blanks belongs to nesting."""
    require(type(board_trim_mm) in (int, float) and 0 <= board_trim_mm <= 100000,
            "Board trim must be a nonnegative dimension in mm.")
    if not plan:
        return
    rules = {tuple(r["section_mm"]): r["lengths_mm"] for r in plan.get("board_rules", [])}
    seen = set()
    for piece in pieces:
        if piece.stock != "board":
            continue
        length, a, b = [round(piece.size[i], 5) for i in piece.axes]
        section = tuple(sorted((a, b)))
        seen.add(section)
        allowed = rules.get(section, plan.get("board_lengths_mm"))
        if allowed:
            require(length <= max(allowed),
                    f"{piece.id} needs {length:g} mm before trim. The longest permitted board is {max(allowed):g} mm.")
            if board_trim_mm:
                from ..cutting.packing import ticks

                require(ticks(length) + 2 * ticks(board_trim_mm, zero=True) <= ticks(max(allowed)),
                        f"{piece.id} needs {length + 2 * board_trim_mm:g} mm including "
                        f"{board_trim_mm:g} mm trim at each end. The longest permitted board "
                        f"is {max(allowed):g} mm. Check actual trim and stock lengths.")
    require(seen, "Board purchase lengths need at least one lumber part.")
    require(rules.keys() <= seen, "A board length rule does not match any actual stock section.")


def restrict(plan, available=None):
    """Intersect plan requirements with an explicit local supply list, never the sample defaults."""
    def allowed(lengths):
        if available is None:
            return lengths
        common = sorted(set(lengths) & set(available))
        require(common, "The plan and local cutting settings have no board length in common. "
                        "Check the available lengths in src/cutting.toml.")
        return common

    out = {}
    if "board_lengths_mm" in plan:
        out["board_lengths_mm"] = allowed(plan["board_lengths_mm"])
    if plan.get("board_rules"):
        out["board_rules"] = [dict(row, lengths_mm=allowed(row["lengths_mm"])) for row in plan["board_rules"]]
    return out
