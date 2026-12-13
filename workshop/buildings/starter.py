"""New projects and one-time copies of existing Phase 3 floor plans."""

import json
from ..plans.model import parse


def starter(name, units="in", source=None):
    if source is not None:
        parse(source)
        units = source["units"]

    def size(n):
        return n if units == "in" else round(n * 25.4, 6)

    def point(x, y):
        return [size(x), size(y)]

    def wall(id, a, b):
        return dict(id=id, start=point(*a), end=point(*b), thickness=size(3.5))

    def window(id, side, offset):
        return dict(
            id=id,
            wall=side,
            offset=size(offset),
            width=size(36),
            height=size(36),
            sill=size(42),
        )

    if source is None:
        source = dict(
            title="Workshop shed",
            revision="01",
            units=units,
            paper="tabloid" if units == "in" else "a3",
            scale=48 if units == "in" else 50,
            walls=[
                wall("south", (1.75, 1.75), (190.25, 1.75)),
                wall("north", (1.75, 142.25), (190.25, 142.25)),
                wall("west", (1.75, 1.75), (1.75, 142.25)),
                wall("east", (190.25, 1.75), (190.25, 142.25)),
            ],
            doors=[
                dict(
                    id="D1",
                    wall="south",
                    offset=size(22.25),
                    width=size(36),
                    height=size(80),
                    hinge="start",
                    swing="left",
                )
            ],
            windows=[
                window("W1", "south", 112.25),
                window("W2", "east", 52.25),
                window("W3", "north", 76.25),
            ],
            rooms=[dict(name="Workshop", at=point(96, 72))],
            dimensions=[],
        )
    result = f'name = "{name}"\nkind = "building"\n'
    for key in ("title", "revision", "units", "paper", "scale"):
        result += f"{key} = {json.dumps(source[key])}\n"
    result += "\n# Phase 3 centerlines and rough openings. Offsets start at the first wall point.\n"
    for key in ("walls", "doors", "windows", "rooms", "dimensions"):
        result += f"\n{key} = [\n"
        for row in source.get(key, []):
            result += (
                "  { "
                + ", ".join(f"{k} = {json.dumps(v)}" for k, v in row.items())
                + " },\n"
            )
        result += "]\n"
    result += "\n[building]\n# Concept dimensions. Verify actual stock, framing and loads locally.\n"
    for key, length in dict(
        wall_height=96,
        overhang=12,
        floor_deck=0.75,
        roof_deck=0.625,
        face=1.5,
        header_depth=7.25,
        joist_depth=7.25,
        rafter_depth=5.5,
        stud_spacing=16,
        joist_spacing=16,
        rafter_spacing=24,
    ).items():
        result += f"{key} = {size(length)}\n"
    result += """# Pitch is rise per 12 horizontal. Section locations are fractions from west and south.
pitch = 6
section_x = 0.22
section_y = 0.50
waste_percent = 10
"""
    return result
