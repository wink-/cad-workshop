"""Personal workspace settings schema, validation, legacy migration, and atomic storage."""

from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path

from . import _stateio, core
from .parts import catalog
from .review import records
from .wood.appearance import FINISH_PRESETS

CATEGORIES: tuple[str, ...] = (
    "units",
    "ai_roles",
    "designer",
    "wood",
    "printing",
    "viewer",
)

DISPLAY_UNITS: tuple[str, ...] = ("in", "mm")
IMPERIAL_PRECISIONS: tuple[int, ...] = (8, 16, 32)
DESIGNER_START_MODES: tuple[str, ...] = ("3d", "photoreal")
WOOD_STOCK_PRESETS: tuple[str, ...] = (
    "us-ply-23-32",
    "us-ply-nominal",
    "baltic-birch-18",
    "metric-18",
)
VIEWER_CAMERAS: tuple[str, ...] = ("iso", "front", "top", "right")

CHAT_ENGINES: tuple[str, ...] = (
    "offline",
    "opencode",
    "codex",
    "openai",
    "gemini",
    "anthropic",
    "openrouter",
    "ollama",
)
IMAGE_ENGINES: tuple[str, ...] = ("grounded3d", "gemini", "openai")
VISION_ENGINES = ("offline", "codex", "opencode", "gemini", "openai", "anthropic", "ollama")
ENCLOSURE_ROLE = "ai_roles.enclosure_edit"

_PRINTER_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_RESERVED_DEVICE_RE = re.compile(r"^(?:con|prn|aux|nul|com[0-9]|lpt[0-9])$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SECRET_KEY_TOKENS = (
    "api_key",
    "apikey",
    "secret",
    "token",
    "password",
    "passphrase",
    "credential",
    "private_key",
    "auth_key",
    "bearer",
)
_SECRET_VALUE_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    r"|\b(?:gh[pousr]_|github_pat_|sk-[A-Za-z0-9_-]{4,})[\w-]*"
    r"|\bAKIA[A-Z0-9]{16}\b"
    r"|\bAIza[0-9A-Za-z_-]{16,}",
)

_IMAGE_MODEL_MIGRATIONS: dict[tuple[str, str], str] = {
    ("gemini", "gemini-nano-banana-2.1"): "gemini-nano-banana-3",
    ("openai", "gpt-image-1"): "gpt-image-2.6-flare",
}

_VISION_MODEL_MIGRATIONS: dict[tuple[str, str], str] = {
    ("gemini", "gemini-2.5-flash"): "gemini-3.5-flash-lite",
    ("gemini", "gemini-2.5-pro"): "gemini-3.8-flash",
    ("openai", "gpt-5-mini"): "gpt-5",
}


def normalize_model(engine: str, model: str | None, *, vision: bool = False) -> str | None:
    """Resolve direct provider aliases without rewriting CLI model identifiers."""
    if engine == "gemini" and model == "gemini-4-helium":
        return "gemini-helium"
    if vision and model:
        return _VISION_MODEL_MIGRATIONS.get((engine, model), model)
    return model


SETTINGS_SCHEMA: dict[str, dict] = {
    "units.display_units": {
        "category": "units",
        "type": "string",
        "enum": list(DISPLAY_UNITS),
        "default": "in",
        "description": "Default display and dimension units in the Studio.",
    },
    "units.imperial_precision": {
        "category": "units",
        "type": "integer",
        "enum": list(IMPERIAL_PRECISIONS),
        "default": 16,
        "description": "Fractional inch precision denominator (1/8, 1/16, or 1/32 in).",
    },
    "ai_roles.design_chat": {
        "category": "ai_roles",
        "type": "object",
        "default": {"engine": "offline", "model": None},
        "allowed_engines": list(CHAT_ENGINES),
        "description": "AI engine and model for Designer chat and layout ideation.",
    },
    "ai_roles.studio_cad": {
        "category": "ai_roles",
        "type": "object",
        "default": {"engine": "offline", "model": None},
        "allowed_engines": list(CHAT_ENGINES),
        "description": "AI engine and model for Studio CAD editing and engineering Q&A.",
    },
    ENCLOSURE_ROLE: {
        "category": "ai_roles",
        "type": "object",
        "default": {"engine": "offline", "model": None, "models": {}},
        "description": "Planner and remembered models for prepared enclosure edits.",
    },
    "ai_roles.design_image": {
        "category": "ai_roles",
        "type": "object",
        "default": {"engine": "grounded3d", "model": None},
        "allowed_engines": list(IMAGE_ENGINES),
        "description": "Image provider and model for photoreal Designer concepts.",
    },
    "ai_roles.design_vision": {
        "category": "ai_roles",
        "type": "object",
        "default": {"engine": "offline", "model": None},
        "allowed_engines": list(VISION_ENGINES),
        "description": "AI engine and model for vision and blueprint reading.",
    },
    "designer.auto_connect": {
        "category": "designer",
        "type": "boolean",
        "default": False,
        "description": "Load model lists for configured subscriptions at Studio startup. No prompts or designs are sent.",
    },
    "designer.default_start_mode": {
        "category": "designer",
        "type": "string",
        "enum": list(DESIGNER_START_MODES),
        "default": "3d",
        "description": "Initial Designer mode (3D preview or photoreal render).",
    },
    "designer.default_finish": {
        "category": "designer",
        "type": "string",
        "enum": list(FINISH_PRESETS.keys()),
        "default": "natural-birch",
        "description": "Default wood or paint finish preset for new Designer concepts.",
    },
    "designer.show_props": {
        "category": "designer",
        "type": "boolean",
        "default": True,
        "description": "Show contextual scale props in Designer previews.",
    },
    "wood.default_stock_preset": {
        "category": "wood",
        "type": "string",
        "enum": list(WOOD_STOCK_PRESETS),
        "default": "us-ply-23-32",
        "description": "Default sheet-goods stock preset for woodworking projects.",
    },
    "wood.default_kerf_mm": {
        "category": "wood",
        "type": "number",
        "min": 0.5,
        "max": 6.0,
        "default": 3.175,
        "description": "Default saw blade kerf allowance in millimeters.",
    },
    "wood.default_trim_mm": {
        "category": "wood",
        "type": "number",
        "min": 0.0,
        "max": 50.0,
        "default": 12.7,
        "description": "Default sheet perimeter trim allowance in millimeters.",
    },
    "printing.default_printer_profile": {
        "category": "printing",
        "type": "string",
        "default": "generic-pla",
        "description": "Default FDM printer profile slug for part builds.",
    },
    "viewer.show_edges": {
        "category": "viewer",
        "type": "boolean",
        "default": True,
        "description": "Show silhouette and feature edges in the 3D viewport.",
    },
    "viewer.show_keepouts": {
        "category": "viewer",
        "type": "boolean",
        "default": True,
        "description": "Show keepout and clearance volumes in the 3D viewport.",
    },
    "viewer.show_hardware": {
        "category": "viewer",
        "type": "boolean",
        "default": True,
        "description": "Show fastener and hardware silhouettes in the 3D viewport.",
    },
    "viewer.default_camera": {
        "category": "viewer",
        "type": "string",
        "enum": list(VIEWER_CAMERAS),
        "default": "iso",
        "description": "Default camera orientation when opening a 3D viewport.",
    },
}


def _resolve_root(root: Path | None) -> Path:
    return Path(root) if root is not None else core.data_root()


def _settings_path(root: Path) -> Path:
    return root / ".cad" / "settings.json"


_check_existing_regular = _stateio.check_existing_regular
_ensure_regular_dir = _stateio.ensure_regular_dir
_write_atomic_0600 = _stateio.write_atomic_0600


def _is_secret_key(key: str) -> bool:
    low = key.lower()
    return any(tok in low for tok in _SECRET_KEY_TOKENS)


def _contains_secret(value: object) -> bool:
    if isinstance(value, str):
        return _SECRET_VALUE_RE.search(value) is not None
    if isinstance(value, dict):
        return any(
            _is_secret_key(str(k)) or _contains_secret(v) for k, v in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_contains_secret(item) for item in value)
    return False


def _available_printer_profiles(root: Path | None) -> list[str]:
    names: set[str] = set()
    builtin_dir = catalog.PROFILES / "print"
    if (
        builtin_dir.is_dir()
        and not builtin_dir.is_symlink()
        and not builtin_dir.is_junction()
    ):
        for p in builtin_dir.glob("*.toml"):
            if p.is_file() and not p.is_symlink() and not p.is_junction():
                names.add(p.stem)
    if root is not None:
        local_dir = Path(root) / "profiles" / "local"
        if (
            local_dir.is_dir()
            and not local_dir.is_symlink()
            and not local_dir.is_junction()
        ):
            for p in local_dir.glob("*.toml"):
                if p.is_file() and not p.is_symlink() and not p.is_junction():
                    names.add(p.stem)
    return sorted(names)


def _validate_category(category: str | None) -> None:
    if category is not None and (
        not isinstance(category, str) or category not in CATEGORIES
    ):
        raise ValueError(f"Unknown settings category: {category!r}")


def _validate_ai_role(key: str, value: object, allowed_engines: list[str]) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{key} must be an object with 'engine' and optional 'model'")
    unknown = set(value) - {"engine", "model"}
    if unknown:
        for uk in unknown:
            if _is_secret_key(str(uk)):
                raise ValueError(f"Secret keys are not permitted in {key}")
        raise ValueError(f"Unknown fields in {key}: {', '.join(sorted(unknown))}")
    if "engine" not in value or not isinstance(value["engine"], str):
        raise ValueError(f"{key}.engine must be a string")
    engine = value["engine"].strip().lower()
    if engine not in allowed_engines:
        raise ValueError(
            f"{key}.engine must be one of: {', '.join(allowed_engines)}"
        )
    raw_model = value.get("model")
    if raw_model is None:
        model: str | None = None
    elif isinstance(raw_model, str):
        stripped = raw_model.strip()
        if not stripped:
            model = None
        else:
            if _contains_secret(stripped):
                raise ValueError(f"Secret values are not permitted in {key}.model")
            if not _MODEL_RE.fullmatch(stripped):
                raise ValueError(f"Invalid model identifier for {key}.model")
            if engine in ("offline", "grounded3d"):
                model = None
            else:
                model = stripped
    else:
        raise ValueError(f"{key}.model must be a string or null")

    if key == "ai_roles.design_image" and model is not None:
        model = _IMAGE_MODEL_MIGRATIONS.get((engine, model), model)
    else:
        model = normalize_model(engine, model, vision=key == "ai_roles.design_vision")

    return {"engine": engine, "model": model}


def _validate_enclosure_role(value: object) -> dict:
    from .intelligence import edit_providers

    if not isinstance(value, dict) or set(value) - {"engine", "model", "models"}:
        raise ValueError("Choose an enclosure planner and model.")
    engine, model = value.get("engine"), value.get("model")
    models = value.get("models", {})
    if not isinstance(models, dict):
        raise ValueError("Expected a mapping of enclosure providers to models.")
    for provider, remembered in models.items():
        edit_providers.validate_model(provider, remembered)
    if engine == "offline":
        if model is not None:
            raise ValueError("Offline commands do not use a model.")
    else:
        edit_providers.validate_model(engine, model)
        models = {**models, engine: model}
    return {"engine": engine, "model": model, "models": dict(models)}


def _validate_value(key: str, value: object, *, root: Path | None) -> object:
    if key not in SETTINGS_SCHEMA:
        if _is_secret_key(key):
            raise ValueError(f"Secret setting key is not permitted: {key}")
        raise ValueError(f"Unknown setting key: {key}")
    if _contains_secret(value):
        raise ValueError(f"Secret values are not permitted in {key}")

    if key == ENCLOSURE_ROLE:
        return _validate_enclosure_role(value)
    spec = SETTINGS_SCHEMA[key]
    kind = spec["type"]

    if kind == "boolean":
        if type(value) is not bool:
            raise ValueError(f"{key} must be a boolean")
        return value

    if kind == "integer":
        if isinstance(value, bool) or type(value) is not int:
            raise ValueError(f"{key} must be an integer")
        if "enum" in spec and value not in spec["enum"]:
            raise ValueError(
                f"{key} must be one of {', '.join(str(x) for x in spec['enum'])}"
            )
        return value

    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a finite number")
        num = float(value)
        if not math.isfinite(num):
            raise ValueError(f"{key} must be a finite number")
        low, high = spec["min"], spec["max"]
        if not (low <= num <= high):
            raise ValueError(f"{key} must be between {low} and {high}")
        return num

    if kind == "object":
        return _validate_ai_role(key, value, spec["allowed_engines"])

    # string
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    cleaned = value.strip()
    if key == "printing.default_printer_profile":
        if (
            not _PRINTER_SLUG_RE.fullmatch(cleaned)
            or ".." in cleaned
            or _RESERVED_DEVICE_RE.fullmatch(cleaned)
        ):
            raise ValueError(
                f"{key} must be a safe lowercase slug matching [a-z0-9][a-z0-9._-]{{0,63}}"
            )
        available = _available_printer_profiles(root)
        if available and cleaned not in available:
            raise ValueError(
                f"Unknown printer profile {cleaned!r}; available: {', '.join(available)}"
            )
        return cleaned

    if "enum" in spec:
        lowered = cleaned.lower()
        if lowered not in spec["enum"]:
            raise ValueError(f"{key} must be one of: {', '.join(spec['enum'])}")
        return lowered
    return cleaned


def _flatten_mapping(raw: dict) -> dict[str, object]:
    if not isinstance(raw, dict):
        raise ValueError("Settings payload must be a JSON object")
    flat: dict[str, object] = {}
    for raw_key, raw_val in raw.items():
        if not isinstance(raw_key, str) or not raw_key:
            raise ValueError("Setting keys must be non-empty strings")
        if _is_secret_key(raw_key):
            raise ValueError(f"Secret setting key is not permitted: {raw_key}")
        if raw_key in SETTINGS_SCHEMA:
            if raw_key in flat:
                raise ValueError(f"Duplicate setting key in patch: {raw_key}")
            flat[raw_key] = raw_val
        elif raw_key in CATEGORIES:
            if not isinstance(raw_val, dict):
                raise ValueError(f"Category {raw_key!r} must map to an object")
            for sub_key, sub_val in raw_val.items():
                if not isinstance(sub_key, str) or not sub_key:
                    raise ValueError(f"Invalid key inside {raw_key}")
                if _is_secret_key(sub_key):
                    raise ValueError(
                        f"Secret setting key is not permitted: {raw_key}.{sub_key}"
                    )
                dotted = f"{raw_key}.{sub_key}"
                if dotted not in SETTINGS_SCHEMA:
                    raise ValueError(f"Unknown setting key: {dotted}")
                if dotted in flat:
                    raise ValueError(f"Duplicate setting key in patch: {dotted}")
                flat[dotted] = sub_val
        else:
            raise ValueError(f"Unknown setting key: {raw_key}")
    return flat


def defaults() -> dict[str, object]:
    """Return a fresh flat dictionary of default setting values."""
    return {k: copy.deepcopy(spec["default"]) for k, spec in SETTINGS_SCHEMA.items()}


def to_nested(flat: dict[str, object]) -> dict[str, dict[str, object]]:
    """Convert a flat dotted settings dict to a category-nested dictionary."""
    nested: dict[str, dict[str, object]] = {cat: {} for cat in CATEGORIES}
    for key, val in flat.items():
        cat, field = key.split(".", 1)
        nested[cat][field] = copy.deepcopy(val)
    return nested


def schema_info(
    category: str | None = None, *, root: Path | None = None
) -> list[dict]:
    """Return schema descriptors for all settings or a single category."""
    _validate_category(category)
    items: list[dict] = []
    for key, spec in SETTINGS_SCHEMA.items():
        if category is not None and spec["category"] != category:
            continue
        entry: dict[str, object] = {
            "key": key,
            "category": spec["category"],
            "type": spec["type"],
            "default": copy.deepcopy(spec["default"]),
            "description": spec["description"],
        }
        if "enum" in spec:
            entry["enum"] = list(spec["enum"])
        if "min" in spec:
            entry["min"] = spec["min"]
        if "max" in spec:
            entry["max"] = spec["max"]
        if "allowed_engines" in spec:
            entry["allowed_engines"] = list(spec["allowed_engines"])
        if key == ENCLOSURE_ROLE:
            from .intelligence import edit_providers

            entry["allowed_engines"] = ["offline", *edit_providers.CHOICES]
            entry["providers"] = edit_providers.catalog()
        if key == "printing.default_printer_profile":
            choices = _available_printer_profiles(root)
            if choices:
                entry["choices"] = choices
        items.append(entry)
    return items


def settings_mtime_ns(root: Path | None = None) -> int:
    """Return settings.json mtime_ns, or 0 if absent. Rejects linked paths."""
    root_path = _resolve_root(root)
    if _stateio.is_link(root_path):
        raise ValueError("Linked paths are not supported")
    if root_path.exists():
        records.regular(root_path, directory=True)
    cad_dir = root_path / ".cad"
    if not _check_existing_regular(cad_dir, directory=True):
        return 0
    target = cad_dir / "settings.json"
    if not _check_existing_regular(target, directory=False):
        return 0
    return int(target.stat().st_mtime_ns)


def load(root: Path | None = None) -> dict[str, object]:
    """Load workspace settings merged with defaults and legacy migrations."""
    root_path = _resolve_root(root)
    if _stateio.is_link(root_path):
        raise ValueError("Linked paths are not supported")
    if root_path.exists():
        records.regular(root_path, directory=True)
    merged = defaults()
    cad_dir = root_path / ".cad"
    if not _check_existing_regular(cad_dir, directory=True):
        return merged
    target = cad_dir / "settings.json"
    if not _check_existing_regular(target, directory=False):
        return merged
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise ValueError("Invalid workspace settings file (.cad/settings.json)") from exc
    flat = _flatten_mapping(raw)
    for key, val in flat.items():
        merged[key] = _validate_value(key, val, root=root_path)
    return merged


def describe(root: Path | None = None, *, category: str | None = None) -> dict:
    """Return current settings, schema entries, and file mtime_ns version."""
    _validate_category(category)
    root_path = _resolve_root(root)
    current = load(root_path)
    schema = schema_info(category, root=root_path)
    if category is not None:
        filtered = {entry["key"]: current[entry["key"]] for entry in schema}
    else:
        filtered = current
    return {
        "settings": filtered,
        "schema": schema,
        "version": settings_mtime_ns(root_path),
    }


def _values_equal(a: object, b: object) -> bool:
    return type(a) is type(b) and a == b


def apply_patch(
    current: dict[str, object],
    patch: dict,
    *,
    root: Path | None = None,
) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    """Validate and apply a settings patch to an in-memory settings dictionary."""
    flat = _flatten_mapping(patch)
    updated = copy.deepcopy(current)
    changed: dict[str, dict[str, object]] = {}
    for key, raw_val in flat.items():
        validated = _validate_value(key, raw_val, root=root)
        old_val = updated[key]
        if key == ENCLOSURE_ROLE:
            # Selecting Offline keeps remembered models. Reset clears them.
            validated["models"] = {**old_val["models"], **validated["models"]}
        if not _values_equal(old_val, validated):
            changed[key] = {
                "before": copy.deepcopy(old_val),
                "after": copy.deepcopy(validated),
            }
            updated[key] = copy.deepcopy(validated)
    return updated, changed


def apply_reset(
    current: dict[str, object],
    keys: list[str] | None = None,
    *,
    category: str | None = None,
) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    """Reset selected or all settings in an in-memory dictionary back to defaults."""
    _validate_category(category)
    if keys is not None:
        if not isinstance(keys, (list, tuple)) or any(
            not isinstance(k, str) for k in keys
        ):
            raise ValueError("keys must be a list of setting key strings")
        target_keys: list[str] = []
        for k in keys:
            if k not in SETTINGS_SCHEMA:
                raise ValueError(f"Unknown setting key: {k}")
            if category is not None and SETTINGS_SCHEMA[k]["category"] != category:
                raise ValueError(
                    f"Setting {k} does not belong to category {category!r}"
                )
            if k not in target_keys:
                target_keys.append(k)
    elif category is not None:
        target_keys = [
            k for k, spec in SETTINGS_SCHEMA.items() if spec["category"] == category
        ]
    else:
        target_keys = list(SETTINGS_SCHEMA.keys())

    defs = defaults()
    updated = copy.deepcopy(current)
    changed: dict[str, dict[str, object]] = {}
    for key in target_keys:
        old_val = updated[key]
        new_val = defs[key]
        if not _values_equal(old_val, new_val):
            changed[key] = {
                "before": copy.deepcopy(old_val),
                "after": copy.deepcopy(new_val),
            }
            updated[key] = copy.deepcopy(new_val)
    return updated, changed


def _save(root_path: Path, data: dict[str, object]) -> None:
    records.regular(root_path, directory=True)
    cad_dir = _ensure_regular_dir(root_path / ".cad")
    target = cad_dir / "settings.json"
    _check_existing_regular(target, directory=False)
    payload = (json.dumps(data, indent=2, allow_nan=False) + "\n").encode("utf-8")
    _write_atomic_0600(target, payload)


def update(
    patch: dict,
    root: Path | None = None,
    *,
    dry_run: bool = False,
) -> dict:
    """Validate and apply a settings patch to .cad/settings.json (unless dry_run)."""
    if type(dry_run) is not bool:
        raise ValueError("dry_run must be a boolean")
    root_path = _resolve_root(root)
    current = load(root_path)
    updated, changed = apply_patch(current, patch, root=root_path)
    if not dry_run and changed:
        _save(root_path, updated)
    return {
        "changed": changed,
        "settings": updated,
        "dry_run": dry_run,
    }


def reset(
    keys: list[str] | None = None,
    *,
    category: str | None = None,
    root: Path | None = None,
) -> dict:
    """Reset workspace settings to defaults and persist atomically if changed."""
    root_path = _resolve_root(root)
    current = load(root_path)
    updated, changed = apply_reset(current, keys, category=category)
    if changed:
        _save(root_path, updated)
    return {
        "changed": changed,
        "settings": updated,
    }


def _parse_cli_value(raw: str):
    try:
        return _stateio.decode_strict_json(raw)
    except json.JSONDecodeError:
        return raw


def register(sub) -> None:
    sp = sub.add_parser(
        "settings",
        help="inspect, update, or reset personal workspace settings",
    )
    actions = sp.add_subparsers(dest="settings_action", required=True)

    s_list = actions.add_parser("list", help="list workspace settings and schema")
    s_list.add_argument(
        "--category", choices=CATEGORIES, help="filter by settings category"
    )
    s_list.add_argument("--json", action="store_true")

    s_get = actions.add_parser("get", help="read one workspace setting")
    s_get.add_argument("key", help="dotted setting key, e.g. units.display_units")
    s_get.add_argument("--json", action="store_true")

    s_set = actions.add_parser("set", help="update one workspace setting")
    s_set.add_argument("key", help="dotted setting key, e.g. units.display_units")
    s_set.add_argument(
        "value", help="new value (JSON for objects/booleans/numbers, or string)"
    )
    s_set.add_argument("--json", action="store_true")

    s_reset = actions.add_parser("reset", help="reset workspace settings to defaults")
    s_reset.add_argument("keys", nargs="*", help="optional setting keys to reset")
    s_reset.add_argument(
        "--category", choices=CATEGORIES, help="reset all keys in a category"
    )
    s_reset.add_argument("--json", action="store_true")


def run(args) -> int:
    action = args.settings_action
    if action == "list":
        report = describe(category=args.category)
        if args.json:
            print(json.dumps(report, indent=2, allow_nan=False))
        else:
            for key, val in report["settings"].items():
                formatted = (
                    val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
                )
                print(f"{key} = {formatted}")
        return 0
    if action == "get":
        if args.key not in SETTINGS_SCHEMA:
            raise ValueError(f"Unknown setting key: {args.key}")
        val = load()[args.key]
        if args.json:
            print(json.dumps({"key": args.key, "value": val}, indent=2, allow_nan=False))
        else:
            print(val if isinstance(val, str) else json.dumps(val, ensure_ascii=False))
        return 0
    if action == "set":
        parsed = _parse_cli_value(args.value)
        result = update({args.key: parsed})
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        else:
            val = result["settings"][args.key]
            formatted = (
                val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
            )
            print(f"{args.key} = {formatted}")
        return 0
    if action == "reset":
        result = reset(args.keys or None, category=args.category)
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        else:
            if result["changed"]:
                print(
                    f"Reset {len(result['changed'])} setting(s): {', '.join(result['changed'])}"
                )
            else:
                print("Workspace settings already at defaults.")
        return 0
    raise ValueError(f"Unknown settings action: {action}")
