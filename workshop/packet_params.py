"""Safe parameter parsing, surgical TOML updates, and project rebuild helpers."""

import json
import math
import os
import re
import shutil
import tempfile
import tomllib
from pathlib import Path

from . import cutting, wood
from .parts.catalog import require
from .review import records
from .wood import params as wood_params

_MIXED_FRAC_RE = re.compile(r"^(\d+)\s*[-\s]\s*(\d+)\s*/\s*(\d+)$")
_SIMPLE_FRAC_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")
_SECTION_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")
_ARRAY_TABLE_RE = re.compile(r"^\s*\[\[([^\[\]]+)\]\]\s*(?:#.*)?$")
_KV_RE = re.compile(
    r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*=\s*)([^#\r\n]*?)([ \t]*(?:#[^\r\n]*)?)(\r?\n?)$"
)
_PRESET_LINE_RE = re.compile(
    r"^(\s*stock_preset\s*=\s*)([^#\r\n]*?)([ \t]*(?:#[^\r\n]*)?)(\r?\n?)$"
)
_CUT_DIR_RE = re.compile(r"cutting-\d{8}-\d{6}-\d{6}Z")


def parse_num_or_fraction(val, *, allow_zero: bool = False) -> float:
    """Parse a positive (or optionally zero) number or fractional inch string."""
    if isinstance(val, bool):
        raise ValueError("Measurement cannot be a boolean")
    if isinstance(val, (int, float)):
        num_val = float(val)
    elif isinstance(val, str):
        s = val.strip()
        if not s:
            raise ValueError("Measurement cannot be empty")
        mixed = _MIXED_FRAC_RE.fullmatch(s)
        simple = _SIMPLE_FRAC_RE.fullmatch(s)
        if mixed:
            whole, num, den = (int(g) for g in mixed.groups())
            if den <= 0:
                raise ValueError(f"Invalid fraction denominator in {val!r}")
            num_val = whole + num / den
        elif simple:
            num, den = (int(g) for g in simple.groups())
            if den <= 0:
                raise ValueError(f"Invalid fraction denominator in {val!r}")
            num_val = num / den
        else:
            if "_" in s:
                raise ValueError(f"Invalid measurement syntax: {val!r}")
            try:
                num_val = float(s)
            except ValueError as exc:
                raise ValueError(f"Invalid measurement syntax: {val!r}") from exc
    else:
        raise ValueError(f"Measurement must be a number or string, got {type(val).__name__}")

    if not math.isfinite(num_val):
        raise ValueError(f"Measurement must be finite, got {val!r}")
    if allow_zero:
        if num_val < 0:
            raise ValueError(f"Measurement must be >= 0, got {val!r}")
    elif num_val <= 0:
        raise ValueError(f"Measurement must be > 0, got {val!r}")
    return float(num_val)


def _preset_env(data: dict, stock_presets: dict) -> dict[str, float]:
    preset_name = data.get("stock_preset")
    if not isinstance(preset_name, str) or preset_name not in stock_presets:
        return {}
    preset = stock_presets[preset_name]
    scale = (1.0 / wood_params.INCH_MM) if data.get("units") == "in" else 1.0
    return {
        "preset_ply_t": round(preset["thickness_mm"] * scale, 6),
        "preset_drawer_t": round(preset["drawer_mm"] * scale, 6),
        "preset_back_t": round(preset["back_mm"] * scale, 6),
        "preset_frame_t": round(preset["frame_thickness_mm"] * scale, 6),
        "preset_frame_w": round(preset["frame_width_mm"] * scale, 6),
    }


def read_editable_params(folder: Path) -> dict:
    """Return editable [params] metadata and stock preset warnings for a wood project."""
    folder = records.regular(Path(folder), True)
    design_path = records.regular(folder / "design.toml")
    data = tomllib.loads(design_path.read_text(encoding="utf-8-sig"))
    if data.get("kind") != "wood":
        return {
            "editable": False,
            "reason": "Live editing is supported for wood projects only.",
        }

    stock_presets = getattr(wood_params, "STOCK_PRESETS", {})
    warnings_fn = getattr(wood_params, "stock_preset_warnings", None)
    warnings = list(warnings_fn(data)) if callable(warnings_fn) else []

    raw_params = data.get("params")
    if raw_params is None:
        raw_params = {}
    require(isinstance(raw_params, dict), "params must be a table")

    preset_env = _preset_env(data, stock_presets)
    resolved = (
        wood_params.resolve_params({**preset_env, **raw_params})
        if raw_params
        else {}
    )

    base_params = []
    derived_params = []
    for key, val in raw_params.items():
        if type(val) in (int, float):
            base_params.append({"key": key, "value": float(val), "raw": val})
        else:
            derived_params.append(
                {"key": key, "formula": val, "value": resolved.get(key)}
            )

    preset_name = data.get("stock_preset")
    return {
        "editable": True,
        "units": data.get("units", "mm"),
        "stock_preset": preset_name if isinstance(preset_name, str) else "",
        "stock_presets": [
            {"id": k, "label": v.get("label", k)} for k, v in stock_presets.items()
        ],
        "warnings": warnings,
        "base_params": base_params,
        "derived_params": derived_params,
    }


def _format_num(value: float) -> str:
    text = format(value, ".6f").rstrip("0").rstrip(".")
    return text or "0"


def _rewrite_design_toml(
    raw_text: str, updates: dict[str, float], stock_preset: str | None
) -> str:
    nl = "\r\n" if "\r\n" in raw_text else "\n"
    lines = raw_text.splitlines(keepends=True)
    section = ""
    first_section_idx = None
    replaced: set[str] = set()
    out_lines: list[str] = []

    for idx, line in enumerate(lines):
        if _ARRAY_TABLE_RE.match(line):
            if first_section_idx is None:
                first_section_idx = len(out_lines)
            section = "__array__"
            out_lines.append(line)
            continue
        sec_m = _SECTION_RE.match(line)
        if sec_m:
            if first_section_idx is None:
                first_section_idx = len(out_lines)
            section = sec_m.group(1).strip()
            out_lines.append(line)
            continue

        if section == "params" and updates:
            kv = _KV_RE.match(line)
            if kv and kv.group(2) in updates:
                key = kv.group(2)
                replaced.add(key)
                line = (
                    f"{kv.group(1)}{key}{kv.group(3)}"
                    f"{_format_num(updates[key])}{kv.group(5)}{kv.group(6)}"
                )
        out_lines.append(line)

    missing = sorted(set(updates) - replaced)
    require(not missing, f"Could not update [params] keys: {', '.join(missing)}")

    if stock_preset is not None:
        top_limit = first_section_idx if first_section_idx is not None else len(out_lines)
        preset_idx = None
        for i in range(top_limit):
            if _PRESET_LINE_RE.match(out_lines[i]):
                preset_idx = i
                break
        if stock_preset == "":
            if preset_idx is not None:
                del out_lines[preset_idx]
        else:
            quoted = json.dumps(stock_preset)
            if preset_idx is not None:
                pm = _PRESET_LINE_RE.match(out_lines[preset_idx])
                assert pm is not None
                ending = pm.group(4) or nl
                out_lines[preset_idx] = (
                    f"{pm.group(1)}{quoted}{pm.group(3)}{ending}"
                )
            else:
                insert_at = top_limit
                while insert_at > 0 and not out_lines[insert_at - 1].strip():
                    insert_at -= 1
                if insert_at > 0 and not out_lines[insert_at - 1].endswith(("\n", "\r")):
                    out_lines[insert_at - 1] += nl
                out_lines.insert(insert_at, f"stock_preset = {quoted}{nl}")

    return "".join(out_lines)


def update_design_params(
    folder: Path, updates: dict, *, stock_preset: str | None = None
) -> dict:
    """Validate and atomically apply scalar [params] and stock_preset edits to design.toml."""
    folder = records.regular(Path(folder), True)
    design_path = records.regular(folder / "design.toml")
    raw_text = design_path.read_text(encoding="utf-8-sig")
    data = tomllib.loads(raw_text)
    require(
        data.get("kind") == "wood",
        "Live editing is supported for wood projects only.",
    )
    require(isinstance(updates, dict), "updates must be a mapping")

    raw_params = data.get("params") or {}
    require(isinstance(raw_params, dict), "params must be a table")

    parsed_updates: dict[str, float] = {}
    for key, val in updates.items():
        require(
            isinstance(key, str) and key in raw_params,
            f"Unknown parameter {key!r} in [params]",
        )
        old_val = raw_params[key]
        require(
            type(old_val) in (int, float),
            f"Parameter {key!r} is derived or non-numeric and cannot be edited directly",
        )
        parsed_updates[key] = parse_num_or_fraction(val, allow_zero=(old_val == 0))

    stock_presets = getattr(wood_params, "STOCK_PRESETS", {})
    if stock_preset is not None:
        require(isinstance(stock_preset, str), "stock_preset must be a string")
        stock_preset = stock_preset.strip()
        if stock_preset and stock_presets and stock_preset not in stock_presets:
            raise ValueError(f"Unknown stock_preset: {stock_preset!r}")

    new_text = _rewrite_design_toml(raw_text, parsed_updates, stock_preset)
    parsed_data = tomllib.loads(new_text)
    wood.parse(parsed_data)

    fd, tmp_name = tempfile.mkstemp(dir=folder, prefix=".design-", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(new_text)
        os.replace(tmp_path, design_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    return {
        "updated": parsed_updates,
        "stock_preset": (
            stock_preset if stock_preset is not None else data.get("stock_preset", "")
        ),
    }


def rebuild_project(folder: Path, *, run_cut: bool = True, previous_cut=False) -> dict:
    """Rebuild and validate the wood project and optionally refresh its cut plan."""
    folder = records.regular(Path(folder), True)
    rev_dir, report = wood.build(folder)
    wood.validate(folder)

    cut_dir = None
    if run_cut:
        has_cfg = (folder / "src" / "cutting.toml").is_file()
        out_dir = folder / "out"
        has_cut = out_dir.is_dir() and any(
            p.is_dir() and _CUT_DIR_RE.fullmatch(p.name) for p in out_dir.iterdir()
        )
        if has_cfg or has_cut or previous_cut:
            cut_dir, _ = cutting.build(folder)
            cutting.validate(folder)

    return {
        "revision": rev_dir.name,
        "checks": report["checks"],
        "cutting": cut_dir.name if cut_dir else None,
    }


def stage_edit(folder, updates, *, stock_preset=None, before_publish=None):
    """Build from isolated input bytes. Only promote a validated, current edit."""
    from . import intent

    folder = records.regular(folder, True)
    out = records.regular(folder / "out", True)
    design = folder / "design.toml"
    source = records.read(folder)
    spec = intent.current(folder)

    def stock_input():
        src = folder / "src"
        if src.exists() or src.is_symlink() or src.is_junction():
            cfg = records.regular(src, True) / "cutting.toml"
            if cfg.exists() or cfg.is_symlink() or cfg.is_junction():
                return records.regular(cfg).read_bytes()
        return None

    def newest_cut():
        return max((p.name for p in out.iterdir() if _CUT_DIR_RE.fullmatch(p.name)), default=None)

    stock, previous_cut = stock_input(), newest_cut()
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        staged = Path(tmp) / folder.name
        staged.mkdir()
        target = staged / "design.toml"
        target.write_bytes(source.files["design.toml"])
        if stock is not None:
            (staged / "src").mkdir()
            (staged / "src" / "cutting.toml").write_bytes(stock)
        update_design_params(staged, updates, stock_preset=stock_preset)
        shutil.copymode(design, target)
        result = rebuild_project(staged, previous_cut=bool(previous_cut))
        intent.enforce(records.read(staged), spec)
        lock = out / ".workshop-save"
        lock.mkdir()
        published = []
        try:
            if before_publish:
                before_publish()
            require(
                records.read(folder).identity() == source.identity()
                and intent.digest(intent.current(folder)) == intent.digest(spec)
                and stock == stock_input() and previous_cut == newest_cut()
                and result["revision"] > source.directory.name
                and (not previous_cut or result["cutting"] > previous_cut),
                "Project changed during rebuild. Review and retry.",
            )
            for name in (result["revision"], result["cutting"]):
                if not name:
                    continue
                new = staged / "out" / name
                dest = out / name
                require(not dest.exists() and not dest.is_symlink(), "Existing revision.")
                new.rename(dest)
                published.append((new, dest))
            os.replace(target, design)
        except BaseException:
            for new, dest in reversed(published):
                dest.rename(new)
            raise
        finally:
            lock.rmdir()
    return result
