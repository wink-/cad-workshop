"""Offline SQLite FTS5 search index and compact Agent Decision Cards."""

import json
import math
import operator
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from ..catalog import records as catalog_records
from . import schema, store

OPS = {
    "<": operator.lt,
    "<=": operator.le,
    "=": operator.eq,
    ">=": operator.ge,
    ">": operator.gt,
}

WHERE_RE = re.compile(
    r"([a-z][a-z0-9_]*)\s*(>=|<=|=|<|>)\s*(\d+(?:\.\d+)?|\.\d+)"
)
TOKEN_RE = re.compile(r"[a-z0-9]+")

# Canonical aliases so AI agents can filter across slightly different category field names.
NUMERIC_ALIASES = {
    "load_kg": (
        "load_rating_per_unit_kg",
        "nominal_load_rating_kg",
        "holding_force_kg",
        "load_rating_per_pair_kg",
        "nominal_pair_load_kg",
    ),
    "load_per_unit_kg": (
        "load_rating_per_unit_kg",
        "nominal_load_rating_kg",
        "holding_force_kg",
    ),
    "holding_kg": ("holding_force_kg", "load_rating_per_unit_kg"),
    "height_mm": (
        "height_rolling_mm",
        "mounted_height_mm",
        "overall_height_mm",
        "height_mm",
        "section_height_mm",
    ),
    "length_mm": (
        "length_mm",
        "overall_length_mm",
        "arm_length_mm",
        "closed_length_mm",
        "retracted_length_mm",
        "plate_length_mm",
    ),
    "diameter_mm": (
        "wheel_diameter_mm",
        "cup_diameter_mm",
        "outside_mm",
        "body_diameter_mm",
        "bore_mm",
    ),
    "stroke_mm": ("stroke_mm", "travel_mm", "extension_mm"),
}

_BUILTIN_HINTS = {
    "caster": ("caster", ["caster", "wheel", "rolling", "mobile"]),
    "hinge": ("hinge", ["hinge", "door", "cup-hinge"]),
    "drawer": ("slide", ["slide", "drawer-slide", "linear"]),
    "folding-bracket": ("bracket", ["bracket", "folding", "shelf"]),
    "pocket-hole": ("fastener", ["screw", "pocket-hole", "fastener"]),
}


def _infer_builtin_hints(item: dict) -> tuple[str, list[str]]:
    text = f"{item['id']} {item['name']} {' '.join(item.get('tags', []))}".casefold()
    extra = []
    inferred_cat = item["category"]
    for needle, (cat, hints) in _BUILTIN_HINTS.items():
        if needle in text:
            if item["category"] == "cabinet":
                inferred_cat = cat
            extra.extend(hints)
    return inferred_cat, extra


def _corpus_docs(root: Path) -> tuple[list[dict], str]:
    builtin_items = catalog_records.builtin()
    arsenal_hw, arsenal_pat = store.load_workspace(root)
    docs: list[dict] = []

    for hw_id, item in sorted(arsenal_hw.items()):
        docs.append(
            {
                "id": hw_id,
                "kind": "hardware",
                "source": "arsenal",
                "category": item["category"],
                "verification": item["verification"],
                "record": item,
            }
        )

    for pat_id, pat in sorted(arsenal_pat.items()):
        docs.append(
            {
                "id": pat_id,
                "kind": "pattern",
                "source": "arsenal",
                "category": "pattern",
                "verification": "pattern",
                "record": pat,
            }
        )

    for b_id, item in sorted(builtin_items.items()):
        inferred_cat, hints = _infer_builtin_hints(item)
        tags = list(dict.fromkeys([*item.get("tags", []), *hints]))
        mapped = {
            "id": b_id,
            "name": item["name"],
            "category": item["category"],
            "inferred_category": inferred_cat,
            "verification": "datasheet",
            "solves": item.get("notes") or item["name"],
            "tags": tags,
            "dimensions": dict(item.get("dimensions", {})),
            "properties": dict(item.get("properties", {})),
            "source_ref": item.get("source", ""),
            "notes": item.get("notes", ""),
        }
        if item.get("supplier"):
            mapped["manufacturer"] = item["supplier"]
        if item.get("part_number"):
            mapped["model"] = item["part_number"]
        docs.append(
            {
                "id": b_id,
                "kind": "hardware",
                "source": "builtin",
                "category": inferred_cat,
                "verification": "datasheet",
                "record": mapped,
            }
        )

    # Combine built-in digest + workspace signature for accurate cache invalidation.
    full_sig = store.workspace_signature(
        root, catalog_records.digest({k: v["id"] for k, v in builtin_items.items()})
    )
    return docs, full_sig


def _fts_fields(doc: dict) -> tuple[str, ...]:
    rec = doc["record"]
    tags = list(rec.get("tags", []))
    if doc["category"] != rec.get("category"):
        tags.append(doc["category"])
    tags.append(rec.get("category", ""))
    if doc["kind"] == "pattern":
        tags.extend(rec.get("uses", []))
        tags.append(rec.get("mechanism", ""))
    constraints = " ".join(
        [
            *rec.get("requires", []),
            *rec.get("best_for", []),
            *rec.get("not_for", []),
            *rec.get("caveats", []),
        ]
    )
    specs_parts = []
    for k, v in (rec.get("dimensions") or {}).items():
        specs_parts.append(f"{k} {v}")
    for k, v in (rec.get("properties") or {}).items():
        specs_parts.append(f"{k} {v}")
    if rec.get("mount"):
        specs_parts.append(rec["mount"].get("kind", ""))
        specs_parts.append(rec["mount"].get("fastener", ""))
    series = " ".join(
        str(rec.get(k, ""))
        for k in ("manufacturer", "model", "series", "id", "mechanism")
        if rec.get(k)
    )
    return (
        doc["id"],
        rec["name"],
        f"{rec.get('solves', '')} {rec.get('summary', '')}".strip(),
        " ".join(dict.fromkeys(t for t in tags if t)),
        constraints,
        " ".join(specs_parts),
        series,
    )


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS docs ("
        "id TEXT PRIMARY KEY, kind TEXT, source TEXT, category TEXT, verification TEXT, payload_json TEXT)"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5("
        "id UNINDEXED, name, solves, tags, constraints, specs, series, tokenize='porter unicode61')"
    )


def _rebuild_db(conn: sqlite3.Connection, docs: list[dict], sig: str) -> None:
    conn.execute("DROP TABLE IF EXISTS docs")
    conn.execute("DROP TABLE IF EXISTS docs_fts")
    conn.execute("DROP TABLE IF EXISTS meta")
    _create_schema(conn)
    conn.execute("INSERT INTO meta (key, value) VALUES ('signature', ?)", (sig,))
    conn.execute(
        "INSERT INTO meta (key, value) VALUES ('schema', ?)",
        (str(schema.SCHEMA_VERSION),),
    )
    doc_rows = []
    fts_rows = []
    for doc in docs:
        doc_rows.append(
            (
                doc["id"],
                doc["kind"],
                doc["source"],
                doc["category"],
                doc["verification"],
                json.dumps(doc, ensure_ascii=False),
            )
        )
        fts_rows.append(_fts_fields(doc))
    conn.executemany(
        "INSERT INTO docs (id, kind, source, category, verification, payload_json) VALUES (?, ?, ?, ?, ?, ?)",
        doc_rows,
    )
    conn.executemany(
        "INSERT INTO docs_fts (id, name, solves, tags, constraints, specs, series) VALUES (?, ?, ?, ?, ?, ?, ?)",
        fts_rows,
    )
    conn.commit()


def _open_index(root: Path) -> sqlite3.Connection:
    docs, sig = _corpus_docs(root)
    db_path = root / ".cad" / "arsenal.sqlite3"
    conn = None
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        _create_schema(conn)
        row = conn.execute("SELECT value FROM meta WHERE key = 'signature'").fetchone()
        if row is None or row[0] != sig:
            _rebuild_db(conn, docs, sig)
        return conn
    except (OSError, sqlite3.Error):
        if conn is not None:
            conn.close()
        mem = sqlite3.connect(":memory:")
        _rebuild_db(mem, docs, sig)
        return mem


def refresh(root: Path) -> dict:
    """Force index validation/refresh and return corpus counts."""
    docs, sig = _corpus_docs(root)
    db_path = root / ".cad" / "arsenal.sqlite3"
    with closing(_open_index(root)) as conn:
        count = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    return {
        "signature": sig,
        "indexed_docs": count,
        "db_exists": db_path.is_file(),
    }


def _mount_summary(rec: dict) -> str | None:
    mount = rec.get("mount")
    if not mount:
        return None
    parts = [mount["kind"]]
    if "hole_spacing_x_mm" in mount and "hole_spacing_y_mm" in mount:
        parts.append(f"{mount['hole_spacing_x_mm']:g}x{mount['hole_spacing_y_mm']:g}mm")
    elif "cup_diameter_mm" in rec.get("dimensions", {}):
        parts.append(f"cup {rec['dimensions']['cup_diameter_mm']:g}mm")
    if "fastener" in mount:
        parts.append(mount["fastener"])
    return " ".join(parts)


def _headline_specs(rec: dict) -> dict:
    combined = {**(rec.get("dimensions") or {}), **(rec.get("properties") or {})}
    priority = (
        "load_rating_per_unit_kg",
        "nominal_load_rating_kg",
        "holding_force_kg",
        "load_rating_per_pair_kg",
        "nominal_pair_load_kg",
        "wheel_diameter_mm",
        "height_rolling_mm",
        "height_leveled_max_mm",
        "mounted_height_mm",
        "cup_diameter_mm",
        "cup_depth_mm",
        "boring_distance_mm",
        "opening_angle_deg",
        "overall_length_mm",
        "length_mm",
        "for_stock_thickness_mm",
        "stroke_mm",
        "retracted_length_mm",
        "force_n",
        "arm_length_mm",
    )
    out = {}
    for key in priority:
        if key in combined and len(out) < 6:
            out[key] = combined[key]
    for key, val in combined.items():
        if len(out) >= 6:
            break
        if key not in out and isinstance(val, (int, float, bool)):
            out[key] = val
    return out


def decision_card(doc: dict) -> dict:
    """Build a low-token, decision-ready search hit for an AI agent."""
    rec = doc["record"]
    card = {
        "id": doc["id"],
        "kind": doc["kind"],
        "source": doc["source"],
        "name": rec["name"],
        "category": doc["category"],
        "verification": doc["verification"],
        "solves": rec.get("solves", ""),
        "tags": rec.get("tags", [])[:8],
    }
    if doc["kind"] == "pattern":
        card["mechanism"] = rec.get("mechanism", "")
        card["uses"] = rec.get("uses", [])
    else:
        specs = _headline_specs(rec)
        if specs:
            card["headline_specs"] = specs
        ms = _mount_summary(rec)
        if ms:
            card["mount_summary"] = ms
        if rec.get("series"):
            card["series"] = rec["series"]
        if rec.get("missing_for_cad"):
            card["missing_for_cad"] = rec["missing_for_cad"]
    for key in ("requires", "best_for", "not_for"):
        if rec.get(key):
            card[key] = rec[key]
    return card


def _parse_where(expressions: list[str] | tuple[str, ...]) -> list[tuple[str, callable, float]]:
    filters = []
    for expr in expressions:
        m = WHERE_RE.fullmatch(expr.strip())
        schema.require(m is not None, f"Invalid filter {expr!r}; use e.g. 'load_kg>=100'")
        key, op, raw_val = m.groups()
        val = float(raw_val)
        schema.require(math.isfinite(val), "Filter threshold must be finite")
        filters.append((key, OPS[op], val))
    return filters


def _matches_where(rec: dict, filters: list[tuple[str, callable, float]]) -> bool:
    if not filters:
        return True
    values = {}
    values.update(rec.get("dimensions") or {})
    values.update(rec.get("properties") or {})
    if rec.get("mount"):
        for k, v in rec["mount"].items():
            if k.endswith("_mm") and isinstance(v, (int, float)):
                values[k] = v
    for key, op, target in filters:
        candidates = (key, *NUMERIC_ALIASES.get(key, ()))
        matched = False
        for ck in candidates:
            if ck in values and type(values[ck]) in (int, float):
                if op(float(values[ck]), target):
                    matched = True
                break
        if not matched:
            return False
    return True


def _build_fts_query(query: str) -> tuple[str, list[str]]:
    tokens = [t for t in TOKEN_RE.findall(query.casefold()) if t]
    if not tokens:
        return "", []
    # Deduplicate while preserving order.
    uniq = list(dict.fromkeys(tokens))
    clauses = []
    for tok in uniq:
        if len(tok) >= 3:
            clauses.append(f"({tok} OR {tok}*)")
        else:
            clauses.append(tok)
    return " OR ".join(clauses), uniq


def search(
    root: Path,
    query: str = "",
    *,
    kind: str = "all",
    scope: str = "all",
    category: str | None = None,
    verification: str | None = None,
    cad_ready: bool = False,
    where: list[str] | tuple[str, ...] = (),
    limit: int = 20,
) -> dict:
    """Ranked offline search returning compact Agent Decision Cards."""
    schema.require(kind in ("all", "hardware", "pattern"), f"Unknown kind {kind!r}")
    schema.require(scope in ("all", "arsenal", "builtin"), f"Unknown scope {scope!r}")
    schema.require(
        verification is None or verification in (*schema.VERIFICATIONS, "pattern"),
        f"Unknown verification {verification!r}",
    )
    schema.require(1 <= limit <= 100, "limit must be between 1 and 100")
    filters = _parse_where(where)
    fts_expr, tokens = _build_fts_query(query)

    clauses = []
    params: list = []
    if kind != "all":
        clauses.append("d.kind = ?")
        params.append(kind)
    if scope != "all":
        clauses.append("d.source = ?")
        params.append(scope)
    if category:
        clauses.append("d.category = ?")
        params.append(category)
    if verification:
        clauses.append("d.verification = ?")
        params.append(verification)
    elif cad_ready:
        clauses.append("d.verification IN ('datasheet', 'measured')")

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    with closing(_open_index(root)) as conn:
        if fts_expr:
            sql = (
                "SELECT d.payload_json, "
                "bm25(docs_fts, 0.0, 5.0, 4.0, 3.0, 2.0, 1.5, 4.0) AS rank "
                "FROM docs_fts JOIN docs d ON docs_fts.id = d.id "
                f"WHERE docs_fts MATCH ? {'AND ' + ' AND '.join(clauses) if clauses else ''} "
                "ORDER BY rank ASC, d.source = 'arsenal' DESC, d.id ASC "
                "LIMIT 200"
            )
            rows = conn.execute(sql, [fts_expr, *params]).fetchall()
        else:
            sql = (
                f"SELECT d.payload_json, 0.0 AS rank FROM docs d {where_sql} "
                "ORDER BY d.source = 'arsenal' DESC, d.kind DESC, d.category ASC, d.id ASC "
                "LIMIT 200"
            )
            rows = conn.execute(sql, params).fetchall()

    scored = []
    for payload_json, bm25_rank in rows:
        doc = json.loads(payload_json)
        rec = doc["record"]
        if not _matches_where(rec, filters):
            continue
        blob = " ".join(_fts_fields(doc)).casefold()
        hit_count = sum(1 for tok in tokens if tok in blob) if tokens else 0
        # Lower score sorts first: prioritize full token coverage, arsenal items, and BM25.
        score = (
            -hit_count * 100.0
            - (15.0 if doc["source"] == "arsenal" else 0.0)
            - (5.0 if doc["verification"] in ("measured", "datasheet") else 0.0)
            + float(bm25_rank)
        )
        scored.append((score, doc["id"], decision_card(doc)))

    scored.sort(key=lambda entry: (entry[0], entry[1]))
    cards = [entry[2] for entry in scored[:limit]]
    return {
        "count": len(scored),
        "returned": len(cards),
        "items": cards,
    }


def get_item(root: Path, item_id: str) -> dict:
    """Return full record details plus cross-referenced patterns."""
    schema.check_text(item_id, "id", 96)
    with closing(_open_index(root)) as conn:
        row = conn.execute(
            "SELECT payload_json FROM docs WHERE id = ?", (item_id,)
        ).fetchone()
        schema.require(row is not None, f"Unknown arsenal or catalog ID {item_id!r}")
        doc = json.loads(row[0])
        pat_rows = conn.execute(
            "SELECT payload_json FROM docs WHERE kind = 'pattern' ORDER BY id ASC"
        ).fetchall()

    used_in = []
    if doc["kind"] == "hardware":
        for (pat_json,) in pat_rows:
            pat_doc = json.loads(pat_json)
            pat = pat_doc["record"]
            if item_id in pat.get("uses", []):
                used_in.append(
                    {
                        "id": pat["id"],
                        "name": pat["name"],
                        "solves": pat["solves"],
                    }
                )
    result = {
        "id": doc["id"],
        "kind": doc["kind"],
        "source": doc["source"],
        "category": doc["category"],
        "verification": doc["verification"],
        "record": doc["record"],
    }
    if doc["kind"] == "hardware":
        result["used_in_patterns"] = used_in
    return result
