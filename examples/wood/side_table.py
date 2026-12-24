"""Run with the workshop Python as -m examples.wood.side_table for a JSON program."""

import json

from workshop.wood.program import WoodProgram


def side_table(width=480, depth=400, height=600):
    """Model a single drawer with side supports and an open lower shelf, in mm."""
    p = WoodProgram(units="mm", material="ash", params={
        "width": width, "depth": depth, "height": height, "leg": 40, "top": 20,
        "side": 18, "opening": 145, "sill": "=height-top-opening",
    })
    p.stock("square", "=leg", "=leg")
    for name, y in (("front", 0), ("rear", "=depth-leg")):
        p.board(name, (0, y, 0), stock="square", length="=height-top", axes="zxy",
                role="leg", count=2, end=("=width-leg", y, 0))
    p.board("top", (0, 0, "=height-top"), ("=width", "=depth/4", "=top"),
            role="top", count=4, step=(0, "=depth/4", 0))
    left = p.face("front-01.x+")
    p.panel("shelf", (left, 0, 130), (p.between("front-01.x+", "front-02.x-"), "=depth", 18),
            role="shelf")
    p.board("slide-side", (left, 0, "=sill"), ("=side", "=depth", "=opening"),
            role="side", count=2, end=("=width-leg-side", 0, "=sill"))
    inside = p.between("slide-side-01.x+", "slide-side-02.x-")
    start = p.face("slide-side-01.x+")
    p.board("back", (start, "=depth-side", "=sill"), (inside, "=side", "=opening"),
            role="back")
    p.drawer("upper", (start, 0, "=sill"), (inside, p.face("back.y-"), "=opening"),
             slide_length=350)
    return p


if __name__ == "__main__":
    program = side_table()
    report = program.check()
    if not report["ok"]:
        raise SystemExit("\n".join(report["issues"]))
    print(json.dumps(program.data, indent=2))
