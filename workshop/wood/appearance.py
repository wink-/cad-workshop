"""Finish presets, prop presets, color parsing, and piece color resolution for wood designs."""

import re

from .. import core
from ..parts.catalog import require


def retain_appearance(spec, previous):
    """Keep saved finishes on program edits. A supplied map replaces that map."""
    if (not previous or previous.get("frame") != "explicit" or not previous.get("appearance")
            or not isinstance(spec, dict) or "wood_program" not in spec):
        return spec
    app = spec.get("appearance", {})
    require(isinstance(app, dict), "Expected an appearance table.")
    return {**spec, "appearance": {**previous["appearance"], **app}}


FINISH_PRESETS: dict[str, str] = {
    # Wood and neutral tones
    "natural-birch": "#d9be96",
    "warm-oak": "#c49a6c",
    "walnut": "#6f4e37",
    "pine": "#e0c292",
    "cedar": "#b47548",
    "ash": "#d6bd94",
    "poplar": "#d1c094",
    "maple": "#e3c698",
    "white": "#f2f1ed",
    "off-white": "#ebe7dc",
    "light-gray": "#b8c0c4",
    "charcoal": "#3a4046",
    "matte-black": "#22252a",
    # Paint colors
    "blue": "#2f5d8a",
    "slate-blue": "#4b6b88",
    "navy": "#1f3a5c",
    "cobalt-blue": "#2457a6",
    "teal": "#2a7b76",
    "sage-green": "#6c8474",
    "forest-green": "#2c5545",
    "terracotta": "#b85d43",
    "red": "#9e3229",
    "yellow": "#d4a22a",
}

PROP_PRESETS: dict[str, dict] = {
    "tote-27gal": {
        "label": "27-gal black tote (yellow lid)",
        "size_mm": [524.0, 778.0, 365.0],
        "kind": "tote",
        "body_color": [0.11, 0.12, 0.14],
        "lid_color": [0.95, 0.78, 0.12],
    },
    "tote-17gal": {
        "label": "17-gal black tote (yellow lid)",
        "size_mm": [419.0, 622.0, 318.0],
        "kind": "tote",
        "body_color": [0.11, 0.12, 0.14],
        "lid_color": [0.95, 0.78, 0.12],
    },
    "tote-12gal": {
        "label": "12-gal black tote (yellow lid)",
        "size_mm": [394.0, 546.0, 318.0],
        "kind": "tote",
        "body_color": [0.11, 0.12, 0.14],
        "lid_color": [0.95, 0.78, 0.12],
    },
}

_APPEARANCE_KEYS = {"frame_color", "panel_color", "accent_color", "finish", "sheen", "preset", "color_source",
                    "materials", "parts"}
_WOOD_TONE_PRESETS = {"natural-birch", "warm-oak", "walnut", "pine", "cedar", "ash", "poplar", "maple"}
_COLOR_KEYS = ("frame_color", "panel_color", "accent_color")
_VALID_FINISHES = ("natural", "painted-matte", "painted-satin", "stained", "clear-coat")
_VALID_SHEENS = ("matte", "satin", "gloss")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

_PHRASE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("natural-birch", ("natural birch", "natural-birch", "natural wood", "unpainted", "birch")),
    ("warm-oak", ("warm oak", "warm-oak", "oak")),
    ("walnut", ("walnut",)),
    ("pine", ("pine",)),
    ("cedar", ("cedar",)),
    ("ash", ("ash",)),
    ("poplar", ("poplar",)),
    ("maple", ("maple",)),
    ("off-white", ("off-white", "off white")),
    ("white", ("white",)),
    ("light-gray", ("light-gray", "light gray", "light grey", "gray", "grey")),
    ("charcoal", ("charcoal",)),
    ("matte-black", ("matte-black", "matte black", "black")),
    ("slate-blue", ("slate-blue", "slate blue")),
    ("cobalt-blue", ("cobalt-blue", "cobalt blue", "cobalt")),
    ("navy", ("navy blue", "navy")),
    ("teal", ("teal",)),
    ("blue", ("blue",)),
    ("sage-green", ("sage-green", "sage green", "sage")),
    ("forest-green", ("forest-green", "forest green", "green")),
    ("terracotta", ("terracotta", "terra cotta")),
    ("red", ("red",)),
    ("yellow", ("yellow",)),
)

_COMPILED_PHRASES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        preset,
        re.compile(
            r"(?<![a-z0-9])(?:"
            + "|".join(re.escape(p) for p in phrases)
            + r")(?![a-z0-9])"
        ),
    )
    for preset, phrases in _PHRASE_RULES
)


def _normalize_color_spec(spec: object, key: str) -> str:
    require(isinstance(spec, str) and bool(spec.strip()), f"Invalid appearance {key}")
    cleaned = spec.strip().lower()
    if cleaned in FINISH_PRESETS:
        return cleaned
    require(
        _HEX_RE.fullmatch(cleaned) is not None,
        f"Unknown color preset or hex in appearance.{key}: {spec!r}. "
        f"Valid presets: {', '.join(FINISH_PRESETS)} (or #RRGGBB hex)",
    )
    return cleaned


def normalize_appearance(raw) -> dict | None:
    """Validate optional [appearance] table and return normalized dict or None."""
    if raw is None:
        return None
    require(isinstance(raw, dict), "Expected an appearance table")
    unknown = set(raw) - _APPEARANCE_KEYS
    require(
        not unknown,
        f"Unknown appearance fields: {', '.join(sorted(unknown))}. "
        f"Valid fields: {', '.join(sorted(_APPEARANCE_KEYS))}",
    )

    out = {}
    for group in ("materials", "parts"):
        if group not in raw:
            continue
        entries = raw[group]
        require(isinstance(entries, dict) and 1 <= len(entries) <= 100,
                f"Specify 1 to 100 finishes in appearance.{group}.")
        out[group] = {}
        for key, value in entries.items():
            require(isinstance(key, str), "Name the finish target.")
            core.valid_name(key)
            if isinstance(value, str):
                value = {"color": value}
            require(isinstance(value, dict) and value and value.keys() <= {"color", "finish", "sheen"},
                    f"Use color, finish or sheen in appearance.{group}.{key}.")
            fields = {}
            if "color" in value:
                fields["color"] = _normalize_color_spec(value["color"], f"{group}.{key}.color")
            for attr, valid in (("finish", _VALID_FINISHES), ("sheen", _VALID_SHEENS)):
                if attr in value:
                    v = value[attr]
                    require(isinstance(v, str) and v.strip().lower() in valid,
                            f"Unknown {attr} on {key}. Choose from {', '.join(valid)}.")
                    fields[attr] = v.strip().lower()
            out[group][key] = fields
    if "color_source" in raw:
        require(raw["color_source"] in ("photo", "material", "specified"),
                "Choose photo, material or specified as the color source.")
        out["color_source"] = raw["color_source"]
    for key in _COLOR_KEYS:
        val = raw.get(key)
        if val is not None:
            out[key] = _normalize_color_spec(val, key)

    preset = raw.get("preset")
    preset_key: str | None = None
    if preset is not None:
        cleaned_preset = preset.strip().lower() if isinstance(preset, str) else ""
        require(
            cleaned_preset in FINISH_PRESETS,
            f"appearance.preset must be one of {', '.join(sorted(FINISH_PRESETS))}",
        )
        preset_key = cleaned_preset
        out.setdefault("frame_color", preset_key)
        out.setdefault("panel_color", preset_key)

    finish = raw.get("finish")
    if finish is not None:
        cleaned_finish = finish.strip().lower() if isinstance(finish, str) else ""
        if cleaned_finish in _VALID_FINISHES:
            out["finish"] = cleaned_finish
        elif cleaned_finish in FINISH_PRESETS:
            out.setdefault("frame_color", cleaned_finish)
            out.setdefault("panel_color", cleaned_finish)
            out["finish"] = (
                "natural" if cleaned_finish in _WOOD_TONE_PRESETS else "painted-satin"
            )
        else:
            raise ValueError(
                f"Unknown appearance.finish {finish!r}; must be one of {', '.join(_VALID_FINISHES)}"
            )
    elif preset_key is not None:
        out["finish"] = "natural" if preset_key in _WOOD_TONE_PRESETS else "painted-satin"

    sheen = raw.get("sheen")
    if sheen is not None:
        require(
            isinstance(sheen, str) and sheen.strip().lower() in _VALID_SHEENS,
            f"Unknown appearance.sheen {sheen!r}; must be one of {', '.join(_VALID_SHEENS)}",
        )
        out["sheen"] = sheen.strip().lower()

    return out or None


def color_to_rgb01(spec: str) -> list[float]:
    """Convert a FINISH_PRESETS name or #RRGGBB hex string to [r, g, b] in [0.0, 1.0]."""
    require(isinstance(spec, str) and bool(spec.strip()), "Color spec must be a non-empty string")
    cleaned = spec.strip().lower()
    hex_val = FINISH_PRESETS.get(cleaned, cleaned)
    require(_HEX_RE.fullmatch(hex_val) is not None, f"Invalid color specification: {spec!r}")
    return [
        round(int(hex_val[1:3], 16) / 255.0, 4),
        round(int(hex_val[3:5], 16) / 255.0, 4),
        round(int(hex_val[5:7], 16) / 255.0, 4),
    ]


def check_targets(pieces, appearance):
    if not appearance:
        return
    for group, names in (("materials", {p.material for p in pieces}), ("parts", {p.id for p in pieces})):
        missing = set(appearance.get(group, {})) - names
        require(not missing, f"Unknown finish target in {group}: {', '.join(sorted(missing))}.")


def _base_color(piece, appearance, *, legacy_palette=False):
    if not appearance:
        return None
    if appearance.get("color_source") == "material":
        tone = material_tone(getattr(piece, "material", ""))
        if tone:
            return color_to_rgb01(tone)
    role = (getattr(piece, "role", "") or "").lower()
    pid = (getattr(piece, "id", "") or "").lower()
    stock = (getattr(piece, "stock", "") or "").lower()

    # Stock type alone cannot distinguish a hardwood shelf from its frame.
    # A front-edge slat remains part of the shelf, regardless of its ID.
    if not legacy_palette and role in ("slat", "shelf-slat", "shelf", "deck", "top", "seat", "top-slat"):
        spec = appearance.get("panel_color") or appearance.get("frame_color")
        return color_to_rgb01(spec) if spec else None
    is_front = role in ("front", "door", "drawer", "drawer-front", "wing", "wing-cleat") or any(
        tok in pid for tok in ("front", "door", "drawer", "wing")
    )
    is_frame = stock == "board" or role in (
        "frame",
        "leg",
        "rail",
        "brace",
        "support",
        "stretcher",
        "custom-board",
    )

    if is_frame:
        spec = appearance.get("frame_color") or appearance.get("panel_color")
    elif is_front:
        spec = (
            appearance.get("accent_color")
            or appearance.get("panel_color")
            or appearance.get("frame_color")
        )
    else:
        spec = appearance.get("panel_color") or appearance.get("frame_color")

    if not spec:
        return None
    return color_to_rgb01(spec)


def resolve_piece_finish(piece, appearance):
    """Resolve each attribute independently. A part override wins over the species finish."""
    if not appearance:
        return {}
    fields = {k: appearance[k] for k in ("finish", "sheen") if k in appearance}
    if color := _base_color(piece, appearance):
        fields["color"] = color
    for group, key in (("materials", piece.material), ("parts", piece.id)):
        row = appearance.get(group, {}).get(key, {})
        for k, value in row.items():
            fields[k] = color_to_rgb01(value) if k == "color" else value
    return fields


def resolve_piece_color(piece, appearance: dict | None, *, legacy_palette=False) -> list[float] | None:
    """sRGB display channels from 0 to 1, shared by the drawing and the preview."""
    if legacy_palette:
        return _base_color(piece, appearance, legacy_palette=True)
    return resolve_piece_finish(piece, appearance).get("color")


def linear_rgb(color):
    """Convert sRGB display colors to the linear channels used by STEP and glTF."""
    def channel(value):
        value = round(value * 255) / 255
        return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
    return [channel(value) for value in color]


def parse_color_phrase(text: str) -> tuple[str, str] | None:
    """Match a natural-language color or wood finish phrase to (preset_name, hex)."""
    if not isinstance(text, str) or not text.strip():
        return None
    low = text.lower()
    for preset, pattern in _COMPILED_PHRASES:
        if pattern.search(low):
            return preset, FINISH_PRESETS[preset]
    return None


def material_tone(material):
    """Stock names supply display tones only. The reverse inference is unsafe."""
    tone = parse_color_phrase(material.replace("-", " ").replace("_", " "))
    return tone[0] if tone and tone[0] in _WOOD_TONE_PRESETS else None
