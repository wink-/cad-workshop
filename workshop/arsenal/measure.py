"""Close-the-loop physical tape/caliper measurement workflow for personal hardware arsenal."""

import copy
import json
import math
import re
import tomllib
from datetime import UTC, datetime
from pathlib import Path

from . import index, schema, store

INCH_MM = 25.4

_MEASUREMENT_RE = re.compile(
    r'^(?P<value>(?:\d+(?:-|\s+)\d+/\d+)|(?:\d+/\d+)|(?:\d+(?:\.\d+)?|\.\d+))\s*'
    r'(?P<unit>mm|in|inch|inches|"|″)?$',
    re.IGNORECASE,
)
_MOUNT_TEXT_FIELDS = frozenset({"kind", "datum", "fastener", "included_hardware", "notes"})


def parse_measurement(raw: str | int | float, *, default_unit: str = "mm") -> float:
    """Parse metric or fractional/decimal imperial measurement into millimeters."""
    if default_unit not in ("mm", "in"):
        raise ValueError(f"Unsupported default_unit {default_unit!r}; expected 'mm' or 'in'")
    if isinstance(raw, bool) or raw is None:
        raise ValueError(f"Invalid measurement value: {raw!r}")

    if isinstance(raw, (int, float)):
        numeric = float(raw)
        if not math.isfinite(numeric) or numeric <= 0:
            raise ValueError(f"Measurement must be finite and > 0, got {raw!r}")
        unit = default_unit
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValueError("Measurement string cannot be empty")
        match = _MEASUREMENT_RE.fullmatch(text)
        if match is None:
            raise ValueError(
                f"Malformed measurement {raw!r}; expected positive mm or inch/fraction (e.g. '336.5mm', '13-1/4\"', '1/2')"
            )
        val_str = match.group("value")
        unit_token = match.group("unit")
        if "/" in val_str:
            if "-" in val_str or " " in val_str:
                whole_s, frac_s = re.split(r"[- ]+", val_str, maxsplit=1)
                whole = int(whole_s)
            else:
                whole = 0
                frac_s = val_str
            num_s, den_s = frac_s.split("/", 1)
            num, den = int(num_s), int(den_s)
            if den <= 0:
                raise ValueError(f"Fraction denominator must be positive in {raw!r}")
            numeric = whole + (num / den)
        else:
            numeric = float(val_str)

        if not math.isfinite(numeric) or numeric <= 0:
            raise ValueError(f"Measurement must be finite and > 0, got {raw!r}")

        if unit_token is None:
            unit = default_unit
        elif unit_token.lower() == "mm":
            unit = "mm"
        else:
            unit = "in"
    else:
        raise ValueError(f"Expected string or number for measurement, got {type(raw).__name__}")

    mm_value = numeric * (INCH_MM if unit == "in" else 1.0)
    rounded = round(mm_value, 4)
    if not math.isfinite(rounded) or rounded <= 0:
        raise ValueError(f"Measurement rounds to non-positive mm value: {raw!r}")
    return rounded


def format_imperial_16th(mm: float) -> str:
    """Format millimeters as a clean 1/16\" tape-measure string."""
    if isinstance(mm, bool) or not isinstance(mm, (int, float)):
        raise ValueError(f"Expected numeric mm value, got {mm!r}")
    val = float(mm)
    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"Measurement must be finite and > 0, got {mm!r}")

    inches = val / INCH_MM
    sixteenths = round(inches * 16)
    err_in = abs(inches - (sixteenths / 16.0))
    prefix = "~" if err_in > 0.004 else ""

    if sixteenths == 0:
        return f'~{inches:.3f}"'

    whole, rem = divmod(sixteenths, 16)
    if rem == 0:
        return f'{prefix}{whole}"'
    divisor = math.gcd(rem, 16)
    frac = f"{rem // divisor}/{16 // divisor}"
    if whole == 0:
        return f'{prefix}{frac}"'
    return f'{prefix}{whole}-{frac}"'


def measurement_template(root: Path, item_id: str) -> dict:
    """Build a ready-to-fill TOML measurement worksheet for a personal arsenal item."""
    hardware, _ = store.load_workspace(root)
    schema.require(item_id in hardware, f"Unknown personal arsenal hardware ID {item_id!r}")
    item = hardware[item_id]

    current_dims = dict(item.get("dimensions", {}))
    current_dims_in = {k: format_imperial_16th(v) for k, v in current_dims.items()}
    current_mount_mm = {
        k: v for k, v in (item.get("mount") or {}).items() if k.endswith("_mm")
    }
    missing = list(item.get("missing_for_cad", []))

    if missing:
        set_args = " ".join(f"--set {k}=VALUE" for k in missing)
    else:
        rubric = schema.rubric_for(item["category"])
        fallback_key = (
            next(iter(current_dims), None)
            or (rubric["cad_recommended_dims"][0] if rubric["cad_recommended_dims"] else None)
            or "length_mm"
        )
        set_args = f"--set {fallback_key}=VALUE"
    suggested_command = f"cad arsenal measure {item_id} {set_args} --promote"

    lines = [
        f"# Measurement worksheet for {item_id} ({item['name']})",
        f"# Category: {item['category']} | Verification: {item['verification']}",
        "#",
        "# Uncomment and fill EITHER the _mm OR the _in line for each measured dimension",
        "# (do not provide both _mm and _in for the same dimension).",
        '# Fractions and units are accepted, e.g. 13-1/4", "13 1/4 in", 3/4, or 336.5.',
        "#",
        "# Ready-to-copy CLI command:",
        f"#   {suggested_command}",
        "",
        '# evidence = "Physical tape/caliper measurement recorded on YYYY-MM-DD"',
        "",
    ]

    if current_dims or current_mount_mm:
        lines.append("# Current recorded dimensions (reference):")
        for k, v in current_dims.items():
            lines.append(f"#   {k} = {v:g}  # ({current_dims_in[k]})")
        for k, v in current_mount_mm.items():
            lines.append(f"#   mount.{k} = {v:g}  # ({format_imperial_16th(v)})")
        lines.append("")

    lines.append("[dimensions]")
    if missing:
        lines.append("# Missing for CAD:")
        for key in missing:
            base = key[:-3] if key.endswith("_mm") else key
            lines.append(f"# {base}_mm = 0.0")
            lines.append(f'# {base}_in = "0"')
    else:
        lines.append("# No missing_for_cad keys recorded; add any *_mm or *_in measurements below.")
        rubric = schema.rubric_for(item["category"])
        present = set(current_dims) | set(current_mount_mm)
        suggestions = [k for k in rubric["cad_recommended_dims"] if k not in present]
        for key in suggestions:
            base = key[:-3] if key.endswith("_mm") else key
            lines.append(f"# {base}_mm = 0.0")
            lines.append(f'# {base}_in = "0"')

    worksheet_toml = "\n".join(lines) + "\n"
    tomllib.loads(worksheet_toml)

    return {
        "id": item_id,
        "name": item["name"],
        "category": item["category"],
        "verification": item["verification"],
        "current_dimensions": current_dims,
        "current_dimensions_in": current_dims_in,
        "current_mount_mm": current_mount_mm,
        "missing_for_cad": missing,
        "suggested_command": suggested_command,
        "worksheet_toml": worksheet_toml,
    }


def _read_spec_file(path: Path) -> dict:
    schema.require(path.is_file(), f"Measurement file not found: {path}")
    text = path.read_text(encoding="utf-8-sig")
    data = json.loads(text) if path.suffix.lower() == ".json" else tomllib.loads(text)
    schema.require(isinstance(data, dict), f"Expected JSON/TOML object in {path}")
    return data


def _parse_property_value(raw_val: str):
    if raw_val == "true":
        return True
    if raw_val == "false":
        return False
    if re.fullmatch(r"[+-]?\d+", raw_val):
        return int(raw_val)
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?", raw_val):
        fval = float(raw_val)
        if math.isfinite(fval):
            return fval
    return raw_val


def apply_measurements(
    root: Path,
    item_id: str,
    *,
    pairs: list[str] | tuple[str, ...] = (),
    spec_file: Path | None = None,
    evidence: str | None = None,
    promote: bool = False,
    dry_run: bool = False,
) -> dict:
    """Apply physical measurements from --set pairs and/or --from file to a personal item."""
    hardware, _ = store.load_workspace(root)
    schema.require(item_id in hardware, f"Unknown personal arsenal hardware ID {item_id!r}")
    item = hardware[item_id]

    dim_updates: dict[str, float] = {}
    mount_updates: dict[str, object] = {}
    prop_updates: dict[str, object] = {}
    clear_missing: list[str] = []
    file_evidence: list[str] = []
    notes: str | None = None

    seen_mm: set[tuple[str, str]] = set()
    seen_in: set[tuple[str, str]] = set()

    def default_metric_section(key: str) -> str:
        norm_key = f"{key[:-3]}_mm" if key.endswith("_in") else key
        item_mount = item.get("mount") or {}
        item_dims = item.get("dimensions") or {}
        if norm_key in item_mount and norm_key not in item_dims:
            return "mount"
        return "dimensions"

    def record_metric(section: str, key: str, raw_val) -> None:
        schema.require(
            schema.KEY_RE.fullmatch(key) is not None,
            f"Invalid measurement key {key!r}",
        )
        if key.endswith("_in"):
            base = key[:-3]
            schema.require(bool(base), f"Invalid measurement key {key!r}")
            mm_key = f"{base}_mm"
            schema.require(
                schema.KEY_RE.fullmatch(mm_key) is not None,
                f"Invalid measurement key {key!r}",
            )
            if (section, base) in seen_mm:
                raise ValueError(
                    f"Cannot specify both {base}_in and {base}_mm for the same dimension"
                )
            seen_in.add((section, base))
            mm_val = parse_measurement(raw_val, default_unit="in")
        elif key.endswith("_mm"):
            base = key[:-3]
            schema.require(bool(base), f"Invalid measurement key {key!r}")
            mm_key = key
            if (section, base) in seen_in:
                raise ValueError(
                    f"Cannot specify both {base}_in and {base}_mm for the same dimension"
                )
            seen_mm.add((section, base))
            mm_val = parse_measurement(raw_val, default_unit="mm")
        else:
            raise ValueError(f"Measurement key {key!r} must end in _mm or _in")

        if section == "mount":
            mount_updates[mm_key] = mm_val
        else:
            dim_updates[mm_key] = mm_val

    if spec_file is not None:
        spec = _read_spec_file(Path(spec_file))
        for top_key, top_val in spec.items():
            if top_key == "dimensions":
                schema.require(isinstance(top_val, dict), "dimensions must be a table")
                for k, v in top_val.items():
                    record_metric("dimensions", k, v)
            elif top_key == "mount":
                schema.require(isinstance(top_val, dict), "mount must be a table")
                for k, v in top_val.items():
                    if k in _MOUNT_TEXT_FIELDS:
                        mount_updates[k] = v
                    else:
                        record_metric("mount", k, v)
            elif top_key == "properties":
                schema.require(isinstance(top_val, dict), "properties must be a table")
                prop_updates.update(top_val)
            elif top_key == "evidence":
                if isinstance(top_val, str):
                    file_evidence.append(schema.check_text(top_val, "evidence", 300))
                elif isinstance(top_val, list):
                    file_evidence.extend(
                        schema.check_string_list(top_val, "evidence", max_items=20, item_limit=300)
                    )
                else:
                    raise ValueError("evidence must be a string or list of strings")
            elif top_key == "clear_missing":
                if isinstance(top_val, str):
                    clear_missing.append(schema.check_text(top_val, "clear_missing item", 80))
                elif isinstance(top_val, list):
                    clear_missing.extend(
                        schema.check_string_list(
                            top_val, "clear_missing", max_items=30, item_limit=80
                        )
                    )
                else:
                    raise ValueError("clear_missing must be a list of strings")
            elif top_key == "notes":
                notes = schema.check_text(top_val, "notes", 1000)
            elif top_key.endswith("_mm") or top_key.endswith("_in"):
                record_metric(default_metric_section(top_key), top_key, top_val)
            else:
                raise ValueError(f"Unsupported key in measurement file: {top_key!r}")

    for pair in pairs:
        schema.require(
            isinstance(pair, str) and "=" in pair,
            f"Expected KEY=VALUE measurement pair, got {pair!r}",
        )
        raw_key, raw_val = pair.split("=", 1)
        raw_key = raw_key.strip()
        raw_val_s = raw_val.strip()
        schema.require(
            bool(raw_key) and bool(raw_val_s),
            f"Expected non-empty KEY=VALUE measurement pair, got {pair!r}",
        )
        if raw_key.startswith("mount."):
            inner = raw_key[len("mount.") :]
            if inner in _MOUNT_TEXT_FIELDS:
                mount_updates[inner] = raw_val_s
            else:
                record_metric("mount", inner, raw_val_s)
        elif raw_key.startswith("dimensions."):
            inner = raw_key[len("dimensions.") :]
            record_metric("dimensions", inner, raw_val_s)
        elif raw_key.startswith("properties."):
            inner = raw_key[len("properties.") :]
            schema.require(
                schema.KEY_RE.fullmatch(inner) is not None,
                f"Invalid property key {inner!r}",
            )
            prop_updates[inner] = _parse_property_value(raw_val_s)
        else:
            schema.require(
                "." not in raw_key,
                f"Unsupported key prefix in {raw_key!r} (expected dimensions., mount., or properties.)",
            )
            record_metric(default_metric_section(raw_key), raw_key, raw_val_s)

    has_changes = bool(dim_updates or mount_updates or prop_updates or clear_missing)
    if not dry_run:
        schema.require(
            has_changes,
            "Provide at least one measurement (--set / --from) or clear_missing",
        )

    added_or_updated_mm: dict[str, float] = {
        **dim_updates,
        **{k: v for k, v in mount_updates.items() if k.endswith("_mm")},
    }
    before_missing = list(item.get("missing_for_cad", []))
    cleared_set = set(clear_missing) | set(added_or_updated_mm)
    cleared_missing = [m for m in before_missing if m in cleared_set]
    remaining_missing = [m for m in before_missing if m not in cleared_set]
    target_verification = "measured" if promote else item["verification"]

    ev_list = list(file_evidence)
    if evidence is not None:
        ev_clean = schema.check_text(evidence, "evidence", 300)
        if ev_clean not in ev_list:
            ev_list.append(ev_clean)
    if not ev_list and (has_changes or not dry_run):
        utc_date = datetime.now(UTC).strftime("%Y-%m-%d")
        ev_list = [f"Physical tape/caliper measurement recorded on {utc_date}"]

    if dry_run:
        candidate = copy.deepcopy(item)
        candidate["verification"] = target_verification
        if dim_updates:
            candidate["dimensions"] = {**candidate.get("dimensions", {}), **dim_updates}
        if prop_updates:
            candidate["properties"] = {**candidate.get("properties", {}), **prop_updates}
        if mount_updates:
            candidate["mount"] = {**candidate.get("mount", {}), **mount_updates}
        if before_missing:
            candidate["missing_for_cad"] = remaining_missing
        if ev_list:
            existing_ev = list(candidate.get("evidence", []))
            for ev in ev_list:
                if ev not in existing_ev:
                    existing_ev.append(ev)
            candidate["evidence"] = existing_ev
        if notes:
            candidate["notes"] = notes
        validated = schema.validate_hardware(candidate)
        return {
            "dry_run": True,
            "id": item_id,
            "verification": validated["verification"],
            "previous_verification": item["verification"],
            "added_or_updated_mm": added_or_updated_mm,
            "added_or_updated_in": {
                k: format_imperial_16th(v) for k, v in added_or_updated_mm.items()
            },
            "before_missing": before_missing,
            "cleared_missing": cleared_missing,
            "remaining_missing": remaining_missing,
            "warnings": schema.check_warnings(validated),
            "item": validated,
        }

    updated = store.promote_hardware(
        root,
        item_id,
        verification=target_verification,
        dimensions=dim_updates or None,
        properties=prop_updates or None,
        mount=mount_updates or None,
        clear_missing=clear_missing or None,
        evidence=ev_list,
        notes=notes,
    )
    idx = index.refresh(root)
    return {
        "dry_run": False,
        "id": item_id,
        "verification": updated["verification"],
        "previous_verification": item["verification"],
        "added_or_updated_mm": added_or_updated_mm,
        "added_or_updated_in": {
            k: format_imperial_16th(v) for k, v in added_or_updated_mm.items()
        },
        "before_missing": before_missing,
        "cleared_missing": cleared_missing,
        "remaining_missing": remaining_missing,
        "warnings": schema.check_warnings(updated),
        "item": updated,
        "index": idx,
    }
