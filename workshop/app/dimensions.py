"""Numeric source fields. Keep units, table order, comments and line endings intact."""

import math
import re
import tomllib

from .. import variants
from ..parts.catalog import require

# Only these collections have stable, unique component IDs in the supported masters.
GROUPS = ("walls", "doors", "windows", "levels", "openings")
HEADER = re.compile(r"(?m)^[ \t]*\[\[(\w+)\]\][ \t]*(?:#.*)?\r?$")
ASSIGNMENT = re.compile(
    rf"(?m)(?:^[ \t]*|,[ \t]*|\{{[ \t]*)(\w+)[ \t]*=[ \t]*({variants.NUMBER})(?=[ \t]*(?:[}},#]|\r?$))"
)
_NUMBER = rf"[ \t]*({variants.NUMBER})[ \t]*"
_VECTOR = re.compile(
    rf"(?m)^[ \t]*(size|origin)_(mm|in)[ \t]*=[ \t]*\[{_NUMBER},{_NUMBER},{_NUMBER},?\][ \t]*(?:#.*)?\r?$"
)


def stock_fields(raw, data):
    """Individually address literal XYZ components on named wood stock.

    Never expand a formula or reserialize a source table. Each replacement is
    checked against a full TOML parse in change(), including untouched fields.
    """
    if data.get("kind") != "wood":
        return {}
    text = raw.decode("utf8")
    headers = list(HEADER.finditer(text))
    result = {}
    for group in ("extra_boards", "extra_panels"):
        rows = data.get(group, [])
        locations = [m for m in headers if m[1] == group]
        if not isinstance(rows, list) or len(locations) != len(rows):
            continue
        for i, (header, row) in enumerate(zip(locations, rows)):
            pid = row.get("id") if isinstance(row, dict) else None
            if not isinstance(pid, str) or not re.fullmatch(r"[\w-]+", pid):
                continue
            tail = text[header.end():]
            stop = re.search(r"(?m)^[ \t]*\[", tail)
            end = header.end() + stop.start() if stop else len(text)
            for match in _VECTOR.finditer(text, header.end(), end):
                stem, unit = match[1], match[2]
                field = f"{stem}_{unit}"
                vector = row.get(field)
                if not isinstance(vector, list) or len(vector) != 3:
                    continue
                names = ("width", "depth", "height") if stem == "size" else ("origin_x", "origin_y", "origin_z")
                for axis, name in enumerate(names):
                    value = vector[axis]
                    if type(value) in (int, float) and math.isfinite(value) and float(match[axis+3]) == value:
                        key = f"{group}.{pid}.{name}_{unit}"
                        result[key] = (group, i, field, axis, match.span(axis+3))
    return result


def stock_values(raw, data):
    return {key: data[group][i][field][axis]
            for key, (group, i, field, axis, _) in stock_fields(raw, data).items()}


def components(text, data):
    """Locate plain numeric fields within flat [[tables]] or one-line inline rows."""
    ranges = []
    for m in HEADER.finditer(text):
        section = text[m.end() :]
        end = re.search(r"(?m)^[ \t]*\[", section)
        ranges.append((m[1], m.end(), m.end() + (end.start() if end else len(section))))
    for group in GROUPS:
        rows = data.get(group)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            continue
        places = [(start, stop) for g, start, stop in ranges if g == group]
        if not places and (
            start := re.search(rf"(?m)^\s*{group}\s*=\s*\[[ \t]*\r?$", text)
        ):
            section = text[start.end() :]
            end = re.search(r"(?m)^[ \t]*\]", section)
            if end:
                places = [
                    (start.end() + m.start(), start.end() + m.end())
                    for m in re.finditer(
                        r"(?m)^[ \t]*\{[^{}\n]+\}", section[: end.start()]
                    )
                ]
        if len(places) != len(rows):
            continue
        for i, (row, (start, stop)) in enumerate(zip(rows, places)):
            key = row.get("id")
            if not isinstance(key, str) or not re.fullmatch(r"[\w-]+", key):
                continue
            for assignment in ASSIGNMENT.finditer(text, start, stop):
                field = assignment[1]
                if type(row.get(field)) in (float, int) and row[field] == float(
                    assignment[2]
                ):
                    yield (
                        f"{group}.{key}.{field}",
                        (group, i, field, assignment.span(2)),
                    )


def scalars(data, prefix=""):
    for key, value in data.items():
        path = prefix + key
        if type(value) in (float, int) and math.isfinite(value) and key != "schema":
            yield path, value
        elif isinstance(value, dict):
            yield from scalars(value, path + ".")


def editable(raw, data):
    values = {}
    for key, value in scalars(data):
        try:
            variants.change(raw, key, str(value))
        except ValueError:
            continue
        values[key] = value
    for key, (group, i, field, _) in components(raw.decode("utf8"), data):
        values[key] = data[group][i][field]
    return values


def change(raw, key, value):
    text = raw.decode("utf8")
    expected = tomllib.loads(text.removeprefix("\ufeff"))
    located = dict(components(text, expected))
    stock = stock_fields(raw, expected) if key.startswith(("extra_boards.", "extra_panels.")) else {}
    if key not in located and key not in stock:
        return variants.change(raw, key, value)
    require(
        len(value) <= 32
        and re.fullmatch(variants.NUMBER, value)
        and math.isfinite(float(value)),
        "Use finite decimal values.",
    )
    number = tomllib.loads("v=" + value)["v"]
    if key in stock:
        group, i, field, axis, (start, end) = stock[key]
        expected[group][i][field][axis] = number
    else:
        group, i, field, (start, end) = located[key]
        expected[group][i][field] = number
    result = text[:start] + value + text[end:]
    require(
        tomllib.loads(result.removeprefix("\ufeff")) == expected,
        "Ambiguous component dimension.",
    )
    return result.encode("utf8")
