"""Personal workspace TOML storage, deterministic serialization, deduplication, and promotion."""

import hashlib
import json
import os
import re
import stat
import tomllib
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import schema

PACK_SUFFIX_RE = re.compile(r"-\d+$")

_HARDWARE_SCALAR_ORDER = (
    "id",
    "name",
    "category",
    "verification",
    "solves",
    "manufacturer",
    "model",
    "series",
    "variant_axis",
    "variant_value",
    "notes",
)
_HARDWARE_LIST_ORDER = (
    "tags",
    "requires",
    "best_for",
    "not_for",
    "missing_for_cad",
    "caveats",
    "evidence",
    "relates_to",
)
_PATTERN_SCALAR_ORDER = ("id", "name", "solves", "mechanism", "summary", "notes")
_PATTERN_LIST_ORDER = ("tags", "uses", "requires", "best_for", "not_for", "caveats")


def arsenal_dir(root: Path) -> Path:
    return root / "arsenal"


def hardware_path(root: Path) -> Path:
    return arsenal_dir(root) / "hardware.toml"


def patterns_path(root: Path) -> Path:
    return arsenal_dir(root) / "patterns.toml"


def _ensure_regular_dir(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    schema.require(
        not stat.S_ISLNK(st.st_mode) and not path.is_junction(),
        f"Linked arsenal directory is not supported: {path}",
    )
    schema.require(stat.S_ISDIR(st.st_mode), f"Expected a directory: {path}")
    return True


def _ensure_regular_file(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    schema.require(
        not stat.S_ISLNK(st.st_mode) and not path.is_junction(),
        f"Linked arsenal file is not supported: {path}",
    )
    schema.require(
        stat.S_ISREG(st.st_mode) and st.st_nlink == 1,
        f"Expected a regular arsenal file without links: {path}",
    )
    return True


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _toml_scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = repr(value)
        return text if ("." in text or "e" in text or "E" in text) else f"{text}.0"
    if isinstance(value, str):
        return _toml_str(value)
    raise TypeError(f"Unsupported TOML scalar type: {type(value).__name__}")


def _toml_inline_list(values: list) -> str:
    return "[" + ", ".join(_toml_scalar(v) for v in values) + "]"


def _toml_table_block(lines: list[str], header: str, data: dict) -> None:
    if not data:
        return
    lines.append(f"[{header}]")
    for k, v in data.items():
        if isinstance(v, list):
            lines.append(f"{k} = {_toml_inline_list(v)}")
        else:
            lines.append(f"{k} = {_toml_scalar(v)}")


def _format_hardware_block(item: dict) -> list[str]:
    lines = ["[[items]]"]
    for key in _HARDWARE_SCALAR_ORDER:
        if key in item and item[key] is not None:
            lines.append(f"{key} = {_toml_scalar(item[key])}")
    for key in _HARDWARE_LIST_ORDER:
        val = item.get(key)
        if val:
            lines.append(f"{key} = {_toml_inline_list(val)}")
    if item.get("mount"):
        _toml_table_block(lines, "items.mount", item["mount"])
    if item.get("dimensions"):
        _toml_table_block(lines, "items.dimensions", item["dimensions"])
    if item.get("properties"):
        _toml_table_block(lines, "items.properties", item["properties"])
    links = item.get("links") or {}
    link_scalars = {k: links[k] for k in ("product", "datasheet", "cad", "reference") if links.get(k)}
    if link_scalars:
        _toml_table_block(lines, "items.links", link_scalars)
    for insp in links.get("inspiration") or []:
        lines.append("[[items.links.inspiration]]")
        for k, v in insp.items():
            lines.append(f"{k} = {_toml_scalar(v)}")
    for listing in item.get("listings") or []:
        lines.append("[[items.listings]]")
        for k, v in listing.items():
            lines.append(f"{k} = {_toml_scalar(v)}")
    return lines


def _format_pattern_block(pattern: dict) -> list[str]:
    lines = ["[[patterns]]"]
    for key in _PATTERN_SCALAR_ORDER:
        if key in pattern and pattern[key] is not None:
            lines.append(f"{key} = {_toml_scalar(pattern[key])}")
    for key in _PATTERN_LIST_ORDER:
        val = pattern.get(key)
        if val:
            lines.append(f"{key} = {_toml_inline_list(val)}")
    links = pattern.get("links") or {}
    link_scalars = {k: links[k] for k in ("product", "datasheet", "cad", "reference") if links.get(k)}
    if link_scalars:
        _toml_table_block(lines, "patterns.links", link_scalars)
    for insp in links.get("inspiration") or []:
        lines.append("[[patterns.links.inspiration]]")
        for k, v in insp.items():
            lines.append(f"{k} = {_toml_scalar(v)}")
    return lines


def dump_collection(kind: str, rows: list[dict]) -> str:
    """Serialize validated hardware items or patterns to deterministic schema-1 TOML."""
    lines = [
        "# CAD Workshop personal hardware arsenal (schema = 1)",
        f"schema = {schema.SCHEMA_VERSION}",
    ]
    formatter = _format_hardware_block if kind == "items" else _format_pattern_block
    for row in sorted(rows, key=lambda r: r["id"]):
        lines.append("")
        lines.extend(formatter(row))
    text = "\n".join(lines) + "\n"
    # Always verify TOML round-trip before returning.
    tomllib.loads(text)
    return text


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _ensure_regular_dir(path.parent)
    if path.exists() or path.is_symlink():
        _ensure_regular_file(path)
    with NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf-8", delete=False
    ) as stream:
        tmp_path = Path(stream.name)
        stream.write(text)
        stream.flush()
    os.replace(tmp_path, path)


def _read_toml_file(path: Path) -> dict:
    _ensure_regular_file(path)
    return tomllib.loads(path.read_text(encoding="utf-8-sig"))


def load_workspace(root: Path) -> tuple[dict[str, dict], dict[str, dict]]:
    """Load and validate all personal arsenal hardware and patterns from <root>/arsenal/."""
    directory = arsenal_dir(root)
    if not _ensure_regular_dir(directory):
        return {}, {}
    hardware: dict[str, dict] = {}
    patterns: dict[str, dict] = {}
    for path in sorted(directory.glob("*.toml")):
        if path.name.startswith("_"):
            continue
        doc = _read_toml_file(path)
        schema.require(
            isinstance(doc, dict)
            and type(doc.get("schema")) is int
            and doc["schema"] == schema.SCHEMA_VERSION,
            f"{path.name}: expected schema = {schema.SCHEMA_VERSION}",
        )
        unknown_top = set(doc) - {"schema", "items", "patterns"}
        schema.require(
            not unknown_top,
            f"{path.name}: unknown top-level keys {', '.join(sorted(unknown_top))}",
        )
        for row in doc.get("items", []):
            item = schema.validate_hardware(row)
            schema.require(item["id"] not in hardware, f"Duplicate arsenal hardware ID {item['id']}")
            hardware[item["id"]] = item
        for row in doc.get("patterns", []):
            pat = schema.validate_pattern(row)
            schema.require(
                pat["id"] not in patterns and pat["id"] not in hardware,
                f"Duplicate arsenal ID {pat['id']}",
            )
            patterns[pat["id"]] = pat
    return hardware, patterns


def workspace_signature(root: Path, builtin_sig=None) -> str:
    """Compute a deterministic digest of built-in catalog + personal arsenal TOMLs."""
    hasher = hashlib.sha256()
    hasher.update(json.dumps(builtin_sig, sort_keys=True, default=str).encode("utf-8"))
    directory = arsenal_dir(root)
    if _ensure_regular_dir(directory):
        for path in sorted(directory.glob("*.toml")):
            if path.name.startswith("_"):
                continue
            _ensure_regular_file(path)
            hasher.update(path.name.encode("utf-8"))
            hasher.update(path.read_bytes())
    return hasher.hexdigest()


def _base_sku(code: str) -> str:
    return PACK_SUFFIX_RE.sub("", code.strip().casefold())


def _item_urls(item: dict) -> set[str]:
    urls = set()
    links = item.get("links") or {}
    for key in ("product", "datasheet", "cad", "reference"):
        for u in links.get(key) or []:
            urls.add(u)
    for listing in item.get("listings") or []:
        if listing.get("url"):
            urls.add(listing["url"])
    return urls


def find_duplicates(
    candidate: dict, builtin_items: dict[str, dict], arsenal_hardware: dict[str, dict]
) -> list[dict]:
    """Detect exact IDs, matching SKUs, pack variants, and identical URLs/ASINs."""
    matches = []
    cid = candidate["id"]
    cand_mfr = (candidate.get("manufacturer") or "").strip().casefold()
    cand_model = (candidate.get("model") or "").strip().casefold()
    cand_series = (candidate.get("series") or "").strip().casefold()
    cand_urls = _item_urls(candidate)
    cand_asins = {a for a in (schema.extract_asin(u) for u in cand_urls) if a}
    cand_base = _base_sku(cand_model) if cand_model else ""

    for scope, pool in (("arsenal", arsenal_hardware), ("builtin", builtin_items)):
        for existing_id, existing in pool.items():
            if existing_id.casefold() == cid.casefold():
                matches.append(
                    {
                        "reason": "exact_id",
                        "scope": scope,
                        "existing_id": existing_id,
                        "existing_name": existing["name"],
                        "suggestion": "Use --update or attach a new listing instead of overwriting.",
                    }
                )
                continue
            ex_mfr = (
                existing.get("manufacturer") or existing.get("supplier") or ""
            ).strip().casefold()
            ex_model = (
                existing.get("model") or existing.get("part_number") or ""
            ).strip().casefold()
            if cand_mfr and cand_model and ex_mfr == cand_mfr and ex_model == cand_model:
                matches.append(
                    {
                        "reason": "same_sku",
                        "scope": scope,
                        "existing_id": existing_id,
                        "existing_name": existing["name"],
                        "suggestion": "Same manufacturer and model; attach a retailer listing instead.",
                    }
                )
                continue
            if (
                cand_base
                and ex_model
                and cand_mfr == ex_mfr
                and _base_sku(ex_model) == cand_base
                and ex_model != cand_model
            ):
                matches.append(
                    {
                        "reason": "pack_variant",
                        "scope": scope,
                        "existing_id": existing_id,
                        "existing_name": existing["name"],
                        "suggestion": (
                            f"Matches {existing_id} ({ex_model}) differing only by pack count. "
                            "Attach as a retailer/pack listing or link via relates_to instead of duplicating."
                        ),
                    }
                )
            ex_urls = _item_urls(existing)
            ex_asins = {a for a in (schema.extract_asin(u) for u in ex_urls) if a}
            if (cand_urls & ex_urls) or (cand_asins & ex_asins):
                matches.append(
                    {
                        "reason": "same_url",
                        "scope": scope,
                        "existing_id": existing_id,
                        "existing_name": existing["name"],
                        "suggestion": "Product URL or ASIN already exists on this item.",
                    }
                )
            elif cand_series and cand_series == (existing.get("series") or "").strip().casefold():
                matches.append(
                    {
                        "reason": "same_series",
                        "scope": scope,
                        "existing_id": existing_id,
                        "existing_name": existing["name"],
                        "suggestion": "Shares hardware series; verify if this is a distinct variant.",
                    }
                )
    return matches


def _save_hardware_map(root: Path, items: dict[str, dict]) -> None:
    _write_atomic(hardware_path(root), dump_collection("items", list(items.values())))


def _save_patterns_map(root: Path, patterns: dict[str, dict]) -> None:
    _write_atomic(patterns_path(root), dump_collection("patterns", list(patterns.values())))


def upsert_hardware(root: Path, row: dict, *, allow_update: bool = False) -> dict:
    item = schema.validate_hardware(row)
    hardware, patterns = load_workspace(root)
    schema.require(item["id"] not in patterns, f"ID {item['id']!r} already belongs to a pattern")
    if item["id"] in hardware and not allow_update:
        raise ValueError(f"Hardware item {item['id']!r} already exists (pass --update to replace)")
    hardware[item["id"]] = item
    _save_hardware_map(root, hardware)
    return item


def upsert_pattern(root: Path, row: dict, *, allow_update: bool = False) -> dict:
    pattern = schema.validate_pattern(row)
    hardware, patterns = load_workspace(root)
    schema.require(pattern["id"] not in hardware, f"ID {pattern['id']!r} already belongs to hardware")
    if pattern["id"] in patterns and not allow_update:
        raise ValueError(f"Pattern {pattern['id']!r} already exists (pass --update to replace)")
    patterns[pattern["id"]] = pattern
    _save_patterns_map(root, patterns)
    return pattern


def attach_listing(
    root: Path,
    target_id: str,
    listing: dict,
    *,
    builtin_items: dict[str, dict] | None = None,
    inspiration: dict | None = None,
) -> dict:
    """Attach a retailer/pack listing (and optional inspiration) without duplicating the part."""
    hardware, _ = load_workspace(root)
    cleaned_listing = schema._validate_listings([listing])[0]

    if target_id in hardware:
        item = dict(hardware[target_id])
        existing_urls = {l["url"] for l in item.get("listings", [])}
        listings = list(item.get("listings", []))
        if cleaned_listing["url"] not in existing_urls:
            listings.append(cleaned_listing)
        item["listings"] = listings
        if inspiration is not None:
            links = dict(item.get("links", {}))
            insp_list = list(links.get("inspiration", []))
            insp_clean = schema._validate_links({"inspiration": [inspiration]})["inspiration"][0]
            if insp_clean["url"] not in {i["url"] for i in insp_list}:
                insp_list.append(insp_clean)
            links["inspiration"] = insp_list
            item["links"] = links
        validated = schema.validate_hardware(item)
        hardware[target_id] = validated
        _save_hardware_map(root, hardware)
        return validated

    if builtin_items and target_id in builtin_items:
        base = builtin_items[target_id]
        overlay_id = f"{target_id}-local"
        if overlay_id in hardware:
            return attach_listing(root, overlay_id, listing, inspiration=inspiration)
        category = base["category"] if base["category"] in schema.CATEGORIES else "hardware"
        row = {
            "id": overlay_id,
            "name": base["name"],
            "category": category,
            "verification": "datasheet",
            "solves": base.get("notes") or base["name"],
            "tags": list(base.get("tags", [])),
            "dimensions": dict(base.get("dimensions", {})),
            "properties": dict(base.get("properties", {})),
            "relates_to": [target_id],
            "listings": [cleaned_listing],
            "evidence": [f"Derived from built-in catalog item {target_id}"],
        }
        if base.get("supplier"):
            row["manufacturer"] = base["supplier"]
        if base.get("part_number"):
            row["model"] = base["part_number"]
        if inspiration is not None:
            row["links"] = {"inspiration": [inspiration]}
        validated = schema.validate_hardware(row)
        hardware[overlay_id] = validated
        _save_hardware_map(root, hardware)
        return validated

    raise ValueError(f"Unknown hardware ID {target_id!r}")


def promote_hardware(
    root: Path,
    item_id: str,
    *,
    verification: str,
    dimensions: dict | None = None,
    properties: dict | None = None,
    mount: dict | None = None,
    clear_missing: list[str] | None = None,
    evidence: list[str] | None = None,
    notes: str | None = None,
) -> dict:
    """Merge confirmed dimensions/evidence into a personal item and upgrade verification tier."""
    hardware, _ = load_workspace(root)
    schema.require(item_id in hardware, f"Unknown personal arsenal hardware ID {item_id!r}")
    item = dict(hardware[item_id])
    item["verification"] = verification
    cleared = set(clear_missing or [])
    if dimensions:
        merged_dims = {**item.get("dimensions", {}), **dimensions}
        item["dimensions"] = merged_dims
        cleared |= set(dimensions)
    if properties:
        item["properties"] = {**item.get("properties", {}), **properties}
    if mount:
        merged_mount = {**item.get("mount", {}), **mount}
        item["mount"] = merged_mount
        cleared |= {k for k in mount if k.endswith("_mm")}
    if cleared and item.get("missing_for_cad"):
        item["missing_for_cad"] = [m for m in item["missing_for_cad"] if m not in cleared]
    if evidence:
        existing_ev = list(item.get("evidence", []))
        for ev in evidence:
            if ev not in existing_ev:
                existing_ev.append(ev)
        item["evidence"] = existing_ev
    if notes:
        item["notes"] = notes
    validated = schema.validate_hardware(item)
    hardware[item_id] = validated
    _save_hardware_map(root, hardware)
    return validated
