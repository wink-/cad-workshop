"""Standardized AI intake validation, deduplication review cards, and commit."""

from pathlib import Path

from ..catalog import records as catalog_records
from . import index, schema, store


def _split_draft(data: dict) -> tuple[list[dict], list[dict]]:
    schema.require(isinstance(data, dict), "Draft must be a JSON object or TOML table")
    if "items" in data or "patterns" in data:
        allowed = {"schema", "items", "patterns"}
        unknown = set(data) - allowed
        schema.require(not unknown, "Unknown draft keys: " + ", ".join(sorted(unknown)))
        if "schema" in data:
            schema.require(
                type(data["schema"]) is int and data["schema"] == schema.SCHEMA_VERSION,
                f"Expected schema = {schema.SCHEMA_VERSION}",
            )
        items = data.get("items", [])
        patterns = data.get("patterns", [])
        schema.require(
            isinstance(items, list) and isinstance(patterns, list),
            "Draft items and patterns must be lists",
        )
        schema.require(bool(items or patterns), "Draft contains no items or patterns")
        clean_items = [
            {k: v for k, v in r.items() if k != "kind"} if isinstance(r, dict) else r
            for r in items
        ]
        clean_patterns = [
            {k: v for k, v in r.items() if k != "kind"} if isinstance(r, dict) else r
            for r in patterns
        ]
        return clean_items, clean_patterns

    kind = data.get("kind")
    if kind == "pattern" or ("mechanism" in data and "category" not in data):
        cleaned = {k: v for k, v in data.items() if k != "kind"}
        return [], [cleaned]
    cleaned = {k: v for k, v in data.items() if k != "kind"}
    return [cleaned], []


def inspect_draft(data: dict, root: Path) -> dict:
    """Validate a single or batch draft without writing anything to disk."""
    raw_items, raw_patterns = _split_draft(data)
    builtin_items = catalog_records.builtin()
    arsenal_hw, arsenal_pat = store.load_workspace(root)

    entries = []
    batch_hw_ids = set()
    batch_pat_ids = set()
    all_ok = True

    for raw in raw_items:
        cid = raw.get("id", "<missing-id>") if isinstance(raw, dict) else "<invalid>"
        entry = {
            "kind": "hardware",
            "id": cid,
            "ok": False,
            "errors": [],
            "warnings": [],
            "duplicates": [],
            "normalized": None,
            "decision_card": None,
        }
        try:
            normalized = schema.validate_hardware(raw)
            if normalized["id"] in batch_hw_ids or normalized["id"] in batch_pat_ids:
                raise ValueError(f"Duplicate ID {normalized['id']!r} within draft")
            batch_hw_ids.add(normalized["id"])
            dupes = store.find_duplicates(normalized, builtin_items, arsenal_hw)
            if normalized["id"] in arsenal_pat:
                dupes.append(
                    {
                        "reason": "exact_id",
                        "scope": "arsenal",
                        "existing_id": normalized["id"],
                        "existing_name": arsenal_pat[normalized["id"]]["name"],
                        "suggestion": "ID already belongs to a pattern record.",
                    }
                )
            warnings = schema.check_warnings(normalized)
            doc = {
                "id": normalized["id"],
                "kind": "hardware",
                "source": "arsenal",
                "category": normalized["category"],
                "verification": normalized["verification"],
                "record": normalized,
            }
            entry.update(
                ok=True,
                id=normalized["id"],
                warnings=warnings,
                duplicates=dupes,
                normalized=normalized,
                decision_card=index.decision_card(doc),
            )
        except ValueError as exc:
            all_ok = False
            entry["errors"].append(str(exc))
        entries.append(entry)

    known_hw_ids = set(arsenal_hw) | set(builtin_items) | batch_hw_ids
    for raw in raw_patterns:
        cid = raw.get("id", "<missing-id>") if isinstance(raw, dict) else "<invalid>"
        entry = {
            "kind": "pattern",
            "id": cid,
            "ok": False,
            "errors": [],
            "warnings": [],
            "duplicates": [],
            "normalized": None,
            "decision_card": None,
        }
        try:
            normalized = schema.validate_pattern(raw)
            if normalized["id"] in batch_hw_ids or normalized["id"] in batch_pat_ids:
                raise ValueError(f"Duplicate ID {normalized['id']!r} within draft")
            batch_pat_ids.add(normalized["id"])
            dupes = []
            if normalized["id"] in arsenal_pat:
                dupes.append(
                    {
                        "reason": "exact_id",
                        "scope": "arsenal",
                        "existing_id": normalized["id"],
                        "existing_name": arsenal_pat[normalized["id"]]["name"],
                        "suggestion": "Pass --update to replace existing pattern.",
                    }
                )
            elif normalized["id"] in arsenal_hw:
                dupes.append(
                    {
                        "reason": "exact_id",
                        "scope": "arsenal",
                        "existing_id": normalized["id"],
                        "existing_name": arsenal_hw[normalized["id"]]["name"],
                        "suggestion": "ID already belongs to a hardware item.",
                    }
                )
            warnings = []
            dangling = [u for u in normalized.get("uses", []) if u not in known_hw_ids]
            if dangling:
                warnings.append(
                    "Pattern references unknown hardware IDs in uses: " + ", ".join(dangling)
                )
            doc = {
                "id": normalized["id"],
                "kind": "pattern",
                "source": "arsenal",
                "category": "pattern",
                "verification": "pattern",
                "record": normalized,
            }
            entry.update(
                ok=True,
                id=normalized["id"],
                warnings=warnings,
                duplicates=dupes,
                normalized=normalized,
                decision_card=index.decision_card(doc),
            )
        except ValueError as exc:
            all_ok = False
            entry["errors"].append(str(exc))
        entries.append(entry)

    return {
        "ok": all_ok,
        "hardware_count": len(raw_items),
        "pattern_count": len(raw_patterns),
        "entries": entries,
    }


def commit_draft(data: dict, root: Path, *, allow_update: bool = False) -> dict:
    """Validate and commit a draft batch into the personal workspace arsenal."""
    review = inspect_draft(data, root)
    if not review["ok"]:
        problems = [
            f"{e['kind']} {e['id']}: {'; '.join(e['errors'])}"
            for e in review["entries"]
            if not e["ok"]
        ]
        raise ValueError("Intake validation failed: " + " | ".join(problems))

    if not allow_update:
        conflicts = [
            f"{e['id']} ({d['existing_id']})"
            for e in review["entries"]
            for d in e["duplicates"]
            if d["reason"] == "exact_id" and d["scope"] == "arsenal"
        ]
        schema.require(
            not conflicts,
            "Existing arsenal ID conflict (pass --update to replace): "
            + ", ".join(conflicts),
        )

    committed = []
    for entry in review["entries"]:
        norm = entry["normalized"]
        if entry["kind"] == "hardware":
            store.upsert_hardware(root, norm, allow_update=allow_update)
        else:
            store.upsert_pattern(root, norm, allow_update=allow_update)
        committed.append({"kind": entry["kind"], "id": norm["id"]})

    idx_info = index.refresh(root)
    return {
        "committed": committed,
        "warnings": [
            {"id": e["id"], "warnings": e["warnings"]}
            for e in review["entries"]
            if e["warnings"]
        ],
        "duplicates": [
            {"id": e["id"], "matches": e["duplicates"]}
            for e in review["entries"]
            if e["duplicates"]
        ],
        "index": idx_info,
    }


def template_for(category: str | None = None) -> dict:
    """Return canonical intake rules, rubrics, and a starter skeleton."""
    if category is not None:
        schema.require(
            category in schema.CATEGORIES or category == "pattern",
            f"Unknown category {category!r}",
        )
    if category == "pattern":
        return {
            "kind": "pattern",
            "schema_version": schema.SCHEMA_VERSION,
            "required_fields": ["id", "name", "solves", "mechanism", "summary"],
            "starter": {
                "id": "example-pattern-id",
                "name": "Short descriptive pattern title",
                "solves": "Plain-English engineering problem this pattern solves.",
                "mechanism": "e.g. modular-wing-latching",
                "summary": "How the hardware works together and key geometry rules.",
                "tags": ["modular", "workbench"],
                "uses": ["hardware-id-1"],
                "links": {"inspiration": [{"url": "https://youtu.be/VIDEO_ID", "note": "Where seen"}]},
            },
        }

    rubrics = (
        {category: schema.rubric_for(category)}
        if category is not None
        else dict(schema.RUBRICS)
    )
    out = {
        "schema_version": schema.SCHEMA_VERSION,
        "categories": list(schema.CATEGORIES),
        "verifications": list(schema.VERIFICATIONS),
        "mount_kinds": list(schema.MOUNT_KINDS),
        "rubrics": rubrics,
        "intake_rules": [
            "Strip tracking/playlist query strings from URLs.",
            "Deduplicate against built-in catalog and existing arsenal before creating a new ID.",
            "Normalize all dimensions to mm (25.4 mm/in) and ratings to 1 unit (never pack totals).",
            "Never fabricate missing dimensions; list unknowns in missing_for_cad or save as 'bookmark'.",
            "Include requires, best_for, and not_for so AI search filters incompatible parts.",
        ],
    }
    if category is not None:
        rub = schema.rubric_for(category)
        out["starter"] = {
            "id": f"example-{category}",
            "name": f"Example {category}",
            "category": category,
            "verification": "bookmark",
            "solves": f"Explain what problem this {category} solves.",
            "tags": [category],
            "requires": [],
            "best_for": [],
            "not_for": [],
            "mount": {"kind": rub["mount_kinds"][0], "datum": rub["default_datum"]},
            "dimensions": {},
            "properties": {},
            "missing_for_cad": list(rub["cad_recommended_dims"]),
            "links": {"product": ["https://example.com/product"]},
        }
    return out
