"""One public index over the design references and versioned TOML collections."""

import hashlib
import json
import math
import operator
import re
from dataclasses import asdict

from .. import core
from ..parts.catalog import hardware, require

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


def builtin():
    from ..review.assembly import catalog

    items = {}
    for k, f in hardware().items():
        insert(
            items,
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
        insert(
            items,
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
    for path in sorted((core.ROOT / "library/catalog").glob("*.toml")):
        try:
            for row in collection(core.read_toml(path)):
                insert(items, row)
        except ValueError as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
    missing = set(CATEGORIES) - {r["category"] for r in items.values()}
    require(not missing, "Missing catalog families: " + ", ".join(sorted(missing)))
    return items


def digest(data):
    return hashlib.sha256(
        json.dumps(
            data, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def get(items, key):
    require(
        isinstance(key, str) and key in items,
        f"Unknown item {key!r}. Run cad catalog search.",
    )
    return items[key]


def search(items, query="", category=None, limits=()):
    require(category is None or category in CATEGORIES, "Unknown catalog category")
    require(isinstance(query, str) and len(query) <= 500, "Invalid search text")
    terms = query.casefold().split()
    filters = []
    for expression in limits:
        m = re.fullmatch(
            r"([a-z][a-z0-9_]*)\s*(>=|<=|=|<|>)\s*(\d+(?:\.\d+)?|\.\d+)",
            expression.strip(),
        )
        require(m is not None, "Use a numeric filter such as 'bore_mm>=8'")
        name, op, value = m.groups()
        require(math.isfinite(float(value)), "Filter must be finite")
        filters.append((name, OPS[op], float(value)))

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
            k in values and op(values[k], v) for k, op, v in filters
        )

    return sorted(
        filter(matches, items.values()),
        key=lambda i: (i["id"].casefold() != query.casefold(), i["category"], i["id"]),
    )
