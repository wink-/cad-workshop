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
    if key not in located:
        return variants.change(raw, key, value)
    require(
        len(value) <= 32
        and re.fullmatch(variants.NUMBER, value)
        and math.isfinite(float(value)),
        "Use finite decimal values.",
    )
    group, i, field, (start, end) = located[key]
    expected[group][i][field] = tomllib.loads("v=" + value)["v"]
    result = text[:start] + value + text[end:]
    require(
        tomllib.loads(result.removeprefix("\ufeff")) == expected,
        "Ambiguous component dimension.",
    )
    return result.encode("utf8")
