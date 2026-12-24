"""Parametric [params] expression resolution and Imperial unit normalization."""

import ast
import copy
import math
import operator
import re

from ..parts.catalog import require

INCH_MM = 25.4

__all__ = [
    "INCH_MM",
    "STOCK_PRESETS",
    "normalize",
    "resolve_params",
    "stock_preset_warnings",
]

STOCK_PRESETS = {
    "us-ply-nominal": {
        "label": "US Nominal Plywood (3/4, 1/2, 1/4 in. + 2x4)",
        "thickness_mm": 19.05,
        "drawer_mm": 12.7,
        "back_mm": 6.35,
        "frame_thickness_mm": 38.1,
        "frame_width_mm": 88.9,
    },
    "us-ply-23-32": {
        "label": "US Big-Box Actual Plywood (23/32, 15/32, 7/32 in. + 2x4)",
        "thickness_mm": 18.25625,
        "drawer_mm": 11.90625,
        "back_mm": 5.55625,
        "frame_thickness_mm": 38.1,
        "frame_width_mm": 88.9,
    },
    "baltic-birch-18": {
        "label": "Baltic Birch Metric Ply (18, 12, 6 mm + 2x4)",
        "thickness_mm": 18.0,
        "drawer_mm": 12.0,
        "back_mm": 6.0,
        "frame_thickness_mm": 38.1,
        "frame_width_mm": 88.9,
    },
    "metric-18": {
        "label": "Metric Sheet & CLS Frame (18, 12, 6 mm + 40x90 mm)",
        "thickness_mm": 18.0,
        "drawer_mm": 12.0,
        "back_mm": 6.0,
        "frame_thickness_mm": 40.0,
        "frame_width_mm": 90.0,
    },
}

_MAX_EXPR_LEN = 256
_MAX_AST_DEPTH = 16
_MAX_PARAMS = 128
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_ALLOWED_FUNCS = {
    "min": min,
    "max": max,
    "abs": abs,
    "round": round,
}

_JOINERY_FAMILIES = ("dado", "rabbet", "dowel", "mortise-tenon")


def _parse_expr(expr: str) -> tuple[ast.Expression, list[str]]:
    require(
        isinstance(expr, str) and bool(expr.strip()),
        "Parameter expression must be a non-empty string",
    )
    require(
        len(expr) <= _MAX_EXPR_LEN,
        f"Parameter expression exceeds {_MAX_EXPR_LEN} characters",
    )
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid parameter expression {expr!r}: {exc.msg}") from exc
    deps: list[str] = []
    _inspect_ast(tree, deps, depth=0)
    return tree, deps


def _inspect_ast(node: ast.AST, deps: list[str], *, depth: int) -> None:
    require(
        depth <= _MAX_AST_DEPTH,
        f"Parameter expression exceeds maximum AST depth of {_MAX_AST_DEPTH}",
    )
    if isinstance(node, ast.Expression):
        _inspect_ast(node.body, deps, depth=depth + 1)
    elif isinstance(node, ast.BinOp):
        require(
            type(node.op) in _BIN_OPS,
            f"Unsupported operator in parameter expression: {type(node.op).__name__}",
        )
        _inspect_ast(node.left, deps, depth=depth + 1)
        _inspect_ast(node.right, deps, depth=depth + 1)
    elif isinstance(node, ast.UnaryOp):
        require(
            type(node.op) in _UNARY_OPS,
            f"Unsupported unary operator in parameter expression: {type(node.op).__name__}",
        )
        _inspect_ast(node.operand, deps, depth=depth + 1)
    elif isinstance(node, ast.Constant):
        require(
            type(node.value) in (int, float) and math.isfinite(node.value),
            f"Unsupported constant in parameter expression: {node.value!r}",
        )
    elif isinstance(node, ast.Name):
        require(isinstance(node.ctx, ast.Load), "Invalid variable context")
        if node.id not in deps:
            deps.append(node.id)
    elif isinstance(node, ast.Call):
        require(
            isinstance(node.func, ast.Name) and node.func.id in _ALLOWED_FUNCS,
            "Only min, max, abs, and round calls are allowed in parameter expressions",
        )
        require(
            not node.keywords,
            "Keyword arguments are not allowed in parameter expressions",
        )
        for arg in node.args:
            _inspect_ast(arg, deps, depth=depth + 1)
    else:
        raise ValueError(
            f"Unsupported syntax in parameter expression: {type(node).__name__}"
        )


def _eval_node(node: ast.AST, env: dict[str, float]):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise ValueError(f"Unknown parameter: {node.id}")
        val = env[node.id]
        require(
            type(val) in (int, float) and math.isfinite(val),
            f"Parameter {node.id!r} must be a finite number",
        )
        return val
    if isinstance(node, ast.UnaryOp):
        val = _eval_node(node.operand, env)
        try:
            res = _UNARY_OPS[type(node.op)](val)
        except (OverflowError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid unary operation: {exc}") from exc
        require(
            type(res) in (int, float) and math.isfinite(res),
            "Parameter expression evaluated to a non-finite value",
        )
        return res
    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, env)
        right = _eval_node(node.right, env)
        try:
            res = _BIN_OPS[type(node.op)](left, right)
        except ZeroDivisionError as exc:
            raise ValueError("Division by zero in parameter expression") from exc
        except (OverflowError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid arithmetic operation: {exc}") from exc
        require(
            type(res) in (int, float) and math.isfinite(res),
            "Parameter expression evaluated to a non-finite value",
        )
        return res
    if isinstance(node, ast.Call):
        fn = _ALLOWED_FUNCS[node.func.id]
        args = [_eval_node(arg, env) for arg in node.args]
        if (
            node.func.id == "round"
            and len(args) == 2
            and type(args[1]) is float
            and args[1].is_integer()
        ):
            args[1] = int(args[1])
        try:
            res = fn(*args)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                f"Invalid call to {node.func.id}() in parameter expression: {exc}"
            ) from exc
        require(
            type(res) in (int, float) and math.isfinite(res),
            "Parameter expression evaluated to a non-finite value",
        )
        return res
    raise ValueError(
        f"Unsupported syntax in parameter expression: {type(node).__name__}"
    )


def _eval_expr(expr: str, env: dict[str, float]) -> float:
    tree, _ = _parse_expr(expr)
    result = _eval_node(tree, env)
    require(
        type(result) in (int, float) and math.isfinite(result),
        "Parameter expression must evaluate to a finite number",
    )
    return float(result)


def resolve_params(raw_params: dict) -> dict[str, float]:
    """Validate and topologically resolve a [params] mapping to floats."""
    require(isinstance(raw_params, dict), "params must be a table")
    require(
        len(raw_params) <= _MAX_PARAMS,
        f"Expected at most {_MAX_PARAMS} parameters",
    )
    parsed: dict[str, tuple[str, object, list[str]]] = {}
    for key, val in raw_params.items():
        require(
            isinstance(key, str) and _IDENT_RE.fullmatch(key) is not None,
            f"Invalid parameter name: {key!r}",
        )
        if type(val) in (int, float):
            require(math.isfinite(val), f"Parameter {key!r} must be finite")
            parsed[key] = ("num", float(val), [])
        elif isinstance(val, str):
            expr = val.strip()
            if expr.startswith("="):
                expr = expr[1:].strip()
            _, deps = _parse_expr(expr)
            parsed[key] = ("expr", expr, deps)
        else:
            raise ValueError(
                f"Parameter {key!r} must be a number or expression string, got {type(val).__name__}"
            )

    resolved: dict[str, float] = {}
    state: dict[str, int] = {}

    def visit(name: str, stack: list[str]) -> float:
        st = state.get(name, 0)
        if st == 2:
            return resolved[name]
        if st == 1:
            idx = stack.index(name)
            cycle = " -> ".join([*stack[idx:], name])
            raise ValueError(f"Circular parameter reference: {cycle}")
        state[name] = 1
        stack.append(name)
        kind, payload, deps = parsed[name]
        if kind == "num":
            val = payload
        else:
            for dep in deps:
                if dep not in parsed:
                    raise ValueError(
                        f"Unknown parameter {dep!r} referenced by {name!r}"
                    )
                visit(dep, stack)
            val = _eval_expr(payload, resolved)
        stack.pop()
        state[name] = 2
        resolved[name] = val
        return val

    for key in parsed:
        visit(key, [])
    return resolved


def _eval_formulas(obj, env: dict[str, float]):
    if isinstance(obj, dict):
        return {k: _eval_formulas(v, env) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_eval_formulas(item, env) for item in obj]
    if isinstance(obj, str) and obj.startswith("="):
        return round(_eval_expr(obj[1:].strip(), env), 6)
    return obj


def _scale_in_to_mm(val, key: str):
    if type(val) in (int, float):
        require(math.isfinite(val), f"{key} must be finite")
        return round(val * INCH_MM, 6)
    if isinstance(val, list):
        return [_scale_in_to_mm(item, key) for item in val]
    raise ValueError(f"Expected a number or list of numbers for {key!r}")


def _convert_in_to_mm(obj):
    if isinstance(obj, dict):
        for key in obj:
            if key.endswith("_in"):
                mm_key = key[:-3] + "_mm"
                if mm_key in obj:
                    raise ValueError(
                        f"Conflicting unit keys {key!r} and {mm_key!r} in the same table"
                    )
        converted = {}
        for key, val in obj.items():
            if key == "appearance":
                # Material and part IDs may end in "_in". Finishes have no lengths.
                converted[key] = val
            elif key.endswith("_in"):
                converted[key[:-3] + "_mm"] = _scale_in_to_mm(val, key)
            else:
                converted[key] = _convert_in_to_mm(val)
        return converted
    if isinstance(obj, list):
        return [_convert_in_to_mm(item) for item in obj]
    return obj


def stock_preset_warnings(raw_data: dict) -> list[str]:
    """Return advisory warnings for raw un-normalized wood design data."""
    if not isinstance(raw_data, dict):
        return []
    if raw_data.get("units") != "in":
        return []
    preset = raw_data.get("stock_preset")
    if preset not in (None, "", "us-ply-nominal"):
        return []
    # An explicit solid-wood frame can use 3/4" boards with no plywood at all.
    if not preset and raw_data.get("frame") == "explicit" and raw_data.get("material") in (
        "pine", "cedar", "fir", "oak", "maple", "walnut", "cherry", "poplar", "spruce",
        "ash", "white-oak", "red-oak", "beech", "hickory", "teak",
    ):
        parts = [*raw_data.get("extra_boards", []), *raw_data.get("extra_panels", [])]
        if all(isinstance(p, dict) and "ply" not in str(p.get("material", "")).lower() for p in parts):
            return []

    t_in = raw_data.get("thickness_in")
    uses_nominal_three_quarter = (
        type(t_in) in (int, float)
        and math.isfinite(t_in)
        and math.isclose(t_in, 0.75, rel_tol=0.0, abs_tol=1e-6)
    )
    if not uses_nominal_three_quarter and preset == "us-ply-nominal":
        if (
            isinstance(t_in, str)
            and t_in.strip().startswith("=")
            and t_in.strip()[1:].strip() == "preset_ply_t"
        ):
            uses_nominal_three_quarter = True
        elif t_in is None and "thickness_mm" not in raw_data:
            uses_nominal_three_quarter = True

    if not uses_nominal_three_quarter:
        return []

    return [
        'If you are using 3/4" plywood, check the actual thickness with calipers. '
        'For 23/32" stock, consider setting stock_preset = "us-ply-23-32".'
    ]


def normalize(data: dict) -> dict:
    """Resolve [params] formulas and normalize Imperial units to millimeters."""
    require(isinstance(data, dict), "Design data must be a mapping")
    out = copy.deepcopy(data)

    preset_name = out.pop("stock_preset", None)
    if preset_name == "":
        preset_name = None
    if preset_name is not None:
        require(
            isinstance(preset_name, str) and preset_name in STOCK_PRESETS,
            f"Unknown stock_preset {preset_name!r}; expected one of {', '.join(STOCK_PRESETS)}",
        )

    raw_units = out.get("units", "mm")
    if out.get("kind") == "wood":
        require(raw_units in ("mm", "in"), "Expected units to be 'mm' or 'in'")

    preset_env: dict[str, float] = {}
    if preset_name is not None:
        preset = STOCK_PRESETS[preset_name]
        scale = (1.0 / INCH_MM) if raw_units == "in" else 1.0
        preset_env = {
            "preset_ply_t": round(preset["thickness_mm"] * scale, 6),
            "preset_drawer_t": round(preset["drawer_mm"] * scale, 6),
            "preset_back_t": round(preset["back_mm"] * scale, 6),
            "preset_frame_t": round(preset["frame_thickness_mm"] * scale, 6),
            "preset_frame_w": round(preset["frame_width_mm"] * scale, 6),
        }

    raw_params = out.pop("params", None)
    if raw_params is not None:
        require(isinstance(raw_params, dict), "params must be a table")
        merged_params = {**preset_env, **raw_params}
    else:
        merged_params = preset_env
    env = resolve_params(merged_params) if merged_params else {}
    # Independent targets cannot follow the same parameters as the edited geometry.
    targets = out.pop("requirements", None)
    out = _eval_formulas(out, env)
    if targets is not None:
        out["requirements"] = _eval_formulas(targets, {})

    units = out.get("units", "mm")
    if out.get("kind") == "wood":
        require(units in ("mm", "in"), "Expected units to be 'mm' or 'in'")

    if units == "in":
        out["units"] = "mm"
        out["_imperial_clearances"] = True
        out = _convert_in_to_mm(out)

    non_joinery = out.get("family") not in _JOINERY_FAMILIES
    if preset_name is not None and non_joinery:
        preset = STOCK_PRESETS[preset_name]
        out.setdefault("thickness_mm", preset["thickness_mm"])
        case = out.setdefault("case", {})
        require(isinstance(case, dict), "Expected a case table")
        case.setdefault("drawer_mm", preset["drawer_mm"])
        case.setdefault("back_mm", preset["back_mm"])
        if "frame" in out and isinstance(out["frame"], dict):
            out["frame"].setdefault("thickness_mm", preset["frame_thickness_mm"])
            out["frame"].setdefault("width_mm", preset["frame_width_mm"])

    if units == "in" and non_joinery:
        case = out.setdefault("case", {})
        require(isinstance(case, dict), "Expected a case table")
        case.setdefault("back_mm", 6.35)
        case.setdefault("drawer_mm", 12.7)
        hardware = out.setdefault("hardware", {})
        require(isinstance(hardware, dict), "Expected a hardware table")
        hardware.setdefault("reveal_mm", 1.5875)
        hardware.setdefault("hinge_inset_mm", 88.9)
    return out
