"""One public index over the design references and versioned TOML collections."""

import copy
import hashlib
import json
import math
import operator
import re
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

from .. import core
from ..parts.catalog import hardware, require

_ORIG_HARDWARE = hardware
_ORIG_ROOT = core.ROOT

CATEGORIES = (
    "bearing",
    "fastener",
    "washer",
    "extrusion",
    "lumber",
    "sheet",
    "plumbing",
    "electrical",
    "motor",
    "servo",
    "electronics",
    "cabinet",
    "material",
)
STOCK = ("lumber", "sheet")
OPS = {
    "<": operator.lt,
    "<=": operator.le,
    "=": operator.eq,
    ">=": operator.ge,
    ">": operator.gt,
}
SLUG = r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*"


def text(value, key, limit=500):
    require(
        isinstance(value, str)
        and value
        and len(value) <= limit
        and value.strip() == value
        and value.isprintable(),
        f"Expected printable {key} (1 to {limit} characters)",
    )
    return value


def slug(value, key):
    require(
        re.fullmatch(SLUG, text(value, key, 55)),
        f"Use lowercase letters, numbers and hyphens for {key}",
    )
    return value


def numeric(value, key, high=1e15):
    require(
        type(value) in (float, int) and 0 < value <= high and math.isfinite(value),
        f"Invalid {key}",
    )
    return value


def fields(data, required, optional=""):
    require(isinstance(data, dict), "Expected a record")
    required = set(required.split())
    invalid = (required - data.keys()) | (
        data.keys() - required - set(optional.split())
    )
    require(not invalid, "Missing or unknown fields: " + ", ".join(sorted(invalid)))


def validate(row, *, standard=False):
    fields(
        row,
        "id name category source notes",
        "tags properties dimensions supplier part_number grain",
    )
    item = {"tags": [], "dimensions": {}, "properties": {}, **row}
    if standard:
        text(item["id"], "id", 55)
    else:
        slug(item["id"], "item ID")
    for k in ("name", "source", "notes"):
        text(item[k], k)
    if "supplier" in item or "part_number" in item:
        for k in ("supplier", "part_number"):
            text(item.get(k), k, 120)
    tags = item["tags"]
    require(isinstance(tags, list) and len(tags) <= 40, "Expected up to 40 tags")
    for v in tags:
        text(v, "tag", 90)
    cat = item["category"]
    require(cat in CATEGORIES, f"Unknown category {cat!r}")
    if "grain" in item:
        require(
            cat == "sheet" and type(item["grain"]) is bool, "grain is a sheet boolean"
        )
    dims = item["dimensions"]
    for key in ("dimensions", "properties"):
        table = item[key]
        require(isinstance(table, dict) and len(table) <= 60, f"Invalid {key} table")
        for k, v in table.items():
            require(
                re.fullmatch(r"[a-z][a-z0-9_]{1,63}", k)
                and k.endswith("_mm") == (key == "dimensions"),
                f"Expected millimeter dimensions or unit-labeled properties, got {k}",
            )
            numeric(v, k)
    if cat == "material":
        require("density_kg_m3" in item["properties"], "Material needs density_kg_m3")
    else:
        require(dims, "Dimensioned item required")
    if cat in STOCK:
        require(
            {"length_mm", "width_mm", "thickness_mm"} <= dims.keys()
            and dims["length_mm"] >= dims["width_mm"],
            "Specify actual stock length, width and thickness in mm, length first",
        )
    return item


def insert(items, row, *, standard=False):
    item = validate(row, standard=standard)
    key = item["id"]
    require(all(k.casefold() != key.casefold() for k in items), f"Duplicate item {key}")
    if "supplier" in item:
        code = (item["supplier"].casefold(), item["part_number"].casefold())
        require(
            not any(
                (r.get("supplier", "").casefold(), r.get("part_number", "").casefold())
                == code
                for r in items.values()
            ),
            f"Duplicate supplier and part number on {key}",
        )
    items[key] = item


def collection(data):
    fields(data, "schema items")
    require(
        type(data["schema"]) is int
        and data["schema"] == 1
        and isinstance(data["items"], list)
        and 0 < len(data["items"]) <= 2000,
        "Expected schema 1 and 1 to 2000 items",
    )
    return data["items"]


def _insert_fast(items, seen_keys, seen_codes, row, *, standard=False):
    item = validate(row, standard=standard)
    key = item["id"]
    key_cf = key.casefold()
    require(key_cf not in seen_keys, f"Duplicate item {key}")
    code = None
    if "supplier" in item:
        code = (item["supplier"].casefold(), item["part_number"].casefold())
        require(
            code not in seen_codes,
            f"Duplicate supplier and part number on {key}",
        )
    seen_keys.add(key_cf)
    if code is not None:
        seen_codes.add(code)
    items[key] = item


def _catalog_signature(root):
    try:
        hw_stat = (root / "library/hardware.csv").stat()
        comp_stat = (root / "library/components.csv").stat()
        toml_stats = tuple(
            (path.name, st.st_mtime_ns, st.st_size)
            for path in sorted((root / "library/catalog").glob("*.toml"))
            for st in (path.stat(),)
        )
    except OSError:
        return None
    return (
        (hw_stat.st_mtime_ns, hw_stat.st_size),
        (comp_stat.st_mtime_ns, comp_stat.st_size),
        toml_stats,
    )


def _build_builtin(root):
    from ..review.assembly import catalog

    items = {}
    seen_keys: set[str] = set()
    seen_codes: set[tuple[str, str]] = set()
    for k, f in hardware().items():
        _insert_fast(
            items,
            seen_keys,
            seen_codes,
            {
                "id": k,
                "name": f"{k} socket head screw",
                "category": "fastener",
                "dimensions": {
                    n: v for n, v in asdict(f).items() if n != "id" and v is not None
                },
                "source": "library/hardware.csv · see library/README.md",
                "notes": "Thread family only. Confirm length, grade, material, drive access and engagement before selection.",
                "tags": [
                    "bolt",
                    "socket cap",
                    "clearance",
                    "metric" if k.startswith("M") else "UNC",
                ],
            },
            standard=True,
        )
    for k, r in catalog().items():
        if r["family"] == "screw":
            continue
        bearing = r["family"] == "bearing"
        _insert_fast(
            items,
            seen_keys,
            seen_codes,
            {
                "id": k,
                "name": k.split("-", 1)[1].upper()
                + (" deep groove bearing" if bearing else " plain washer"),
                "category": r["family"],
                "dimensions": {n: v for n, v in r.items() if n.endswith("_mm")},
                "source": "library/components.csv · " + r["reference"],
                "notes": "Nominal envelope only. Check the specific variant, tolerances and mating fit.",
                "tags": ["radial", "ball bearing"] if bearing else ["flat", "metric"],
            },
            standard=True,
        )
    for path in sorted((root / "library/catalog").glob("*.toml")):
        try:
            for row in collection(core.read_toml(path)):
                _insert_fast(items, seen_keys, seen_codes, row)
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
    missing = set(CATEGORIES) - {r["category"] for r in items.values()}
    require(not missing, "Missing catalog families: " + ", ".join(sorted(missing)))
    return items


@lru_cache(maxsize=4)
def _builtin_cached(root_str, sig):
    return _build_builtin(Path(root_str))


def builtin():
    if hardware is not _ORIG_HARDWARE or core.ROOT != _ORIG_ROOT:
        return _build_builtin(core.ROOT)
    sig = _catalog_signature(core.ROOT)
    if sig is None:
        return _build_builtin(core.ROOT)
    return copy.deepcopy(_builtin_cached(str(core.ROOT), sig))


def digest(data):
    return hashlib.sha256(
        json.dumps(
            data, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def get(items, key):
    if isinstance(key, str) and key in items:
        return items[key]
    message = f"Unknown item {key!r}. Run cad catalog search."
    if isinstance(key, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", key):
        try:
            is_project = (core.data_root() / "projects" / key).is_dir() or (
                core.ROOT / "projects" / key
            ).is_dir()
        except (OSError, ValueError):
            is_project = False
        if is_project:
            message += f" For a project demand plan, run: cad catalog plan {key}"
    raise ValueError(message)


INCH_MM = 25.4
FOOT_MM = 304.8
_FILTER_TOL = 1e-6


def parse_positive_number(raw: str, label: str = "number") -> float:
    """Parse a positive decimal, fraction (3/4), or mixed fraction (3-1/2)."""
    text_val = raw.strip()
    m = re.fullmatch(
        r"(?:(\d+)-(\d+)/(\d+)|(\d+)/(\d+)|(\d+(?:\.\d+)?|\.\d+))",
        text_val,
    )
    require(m is not None, f"Invalid {label}: {raw!r}")
    if m.group(1) is not None:
        whole, num, den = int(m.group(1)), int(m.group(2)), int(m.group(3))
        require(den > 0, f"Invalid {label}: {raw!r}")
        value = whole + num / den
    elif m.group(4) is not None:
        num, den = int(m.group(4)), int(m.group(5))
        require(den > 0, f"Invalid {label}: {raw!r}")
        value = num / den
    else:
        value = float(m.group(6))
    require(math.isfinite(value) and value >= 0, f"Invalid {label}: {raw!r}")
    return value


def search(items, query="", category=None, limits=()):
    require(category is None or category in CATEGORIES, "Unknown catalog category")
    require(isinstance(query, str) and len(query) <= 500, "Invalid search text")
    terms = query.casefold().split()
    filters = []
    for expression in limits:
        m = re.fullmatch(
            r"([a-z][a-z0-9_]*)\s*(>=|<=|=|<|>)\s*(\d+-\d+/\d+|\d+/\d+|\d+(?:\.\d+)?|\.\d+)",
            expression.strip(),
        )
        require(
            m is not None,
            "Use a numeric filter such as 'bore_mm>=8', 'width_in=3-1/2' or 'length_ft>=6'",
        )
        name, op_str, raw_value = m.groups()
        value = parse_positive_number(raw_value, "filter value")
        converted = False
        if name.endswith("_in"):
            name = name[:-3] + "_mm"
            value *= INCH_MM
            converted = True
        elif name.endswith("_ft"):
            name = name[:-3] + "_mm"
            value *= FOOT_MM
            converted = True
        filters.append((name, op_str, value, converted))

    def _compare(actual, op_str, target, converted):
        if not converted:
            return OPS[op_str](actual, target)
        if op_str == "=":
            return math.isclose(actual, target, abs_tol=_FILTER_TOL, rel_tol=0)
        if op_str == "<=":
            return actual <= target + _FILTER_TOL
        if op_str == ">=":
            return actual >= target - _FILTER_TOL
        if op_str == "<":
            return actual < target - _FILTER_TOL
        return actual > target + _FILTER_TOL

    def matches(item):
        if category and item["category"] != category:
            return False
        haystack = " ".join(
            [
                *(
                    item.get(k, "")
                    for k in (
                        "id",
                        "name",
                        "category",
                        "supplier",
                        "part_number",
                        "source",
                        "notes",
                    )
                ),
                *item["tags"],
            ]
        ).casefold()
        values = item["dimensions"] | item["properties"]
        return all(term in haystack for term in terms) and all(
            k in values and _compare(values[k], op_str, v, converted)
            for k, op_str, v, converted in filters
        )

    return sorted(
        filter(matches, items.values()),
        key=lambda i: (i["id"].casefold() != query.casefold(), i["category"], i["id"]),
    )
