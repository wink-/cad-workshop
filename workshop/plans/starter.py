"""Editable example with a 24 by 18 foot outside footprint."""

from json import dumps


def starter(name, units="in"):
    # All reference positions are in inches. Metric projects contain literal mm.
    us = units == "in"

    def length(x):
        return x if us else round(x * 25.4, 4)

    def pt(x, y):
        return [length(x), length(y)]

    def wall(id, start, end, t=6):
        return dict(id=id, start=pt(*start), end=pt(*end), thickness=length(t))

    def door(id, wall, offset, width, hinge, swing):
        return dict(
            id=id,
            wall=wall,
            offset=length(offset),
            width=length(width),
            height=length(80),
            hinge=hinge,
            swing=swing,
        )

    def window(id, wall, offset, width):
        return dict(
            id=id,
            wall=wall,
            offset=length(offset),
            width=length(width),
            height=length(48),
            sill=length(36),
        )

    settings = dict(
        name=name,
        kind="plan",
        title="Garden studio",
        revision="01",
        units=units,
        paper="letter" if us else "a4",
        scale=48 if us else 50,
    )
    tables = {
        "walls": [
            wall("south", (3, 3), (285, 3)),
            wall("north", (3, 213), (285, 213)),
            wall("west", (3, 3), (3, 213)),
            wall("east", (285, 3), (285, 213)),
            wall("spine", (180, 3), (180, 213), 4),
            wall("divider", (180, 96), (285, 96), 4),
        ],
        "doors": [
            door("D1", "south", 21, 36, "start", "left"),
            door("D2", "spine", 21, 32, "start", "right"),
            door("D3", "spine", 123, 32, "end", "right"),
        ],
        "windows": [
            window("W1", "south", 93, 48),
            window("W2", "west", 75, 60),
            window("W3", "north", 57, 60),
            window("W4", "north", 201, 54),
            window("W5", "east", 27, 36),
        ],
        "rooms": [
            dict(name="Studio", at=pt(90, 117)),
            dict(name="Office", at=pt(238, 145)),
            dict(name="Storage", at=pt(238, 57)),
        ],
    }
    result = "".join(f"{key} = {dumps(value)}\n" for key, value in settings.items())
    result += "\n# Wall centerlines. +X east, +Y north. Offsets start at the first wall point.\n"
    for key, items in tables.items():
        result += f"\n{key} = [\n"
        for item in items:
            result += (
                "  { "
                + ", ".join(f"{k} = {dumps(v)}" for k, v in item.items())
                + " },\n"
            )
        result += "]\n"
    return (
        result
        + "\n# Optional witness points and dimension baseline, in the same units.\ndimensions = []\n"
    )
