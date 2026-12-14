"""Vertical through holes, flat base on Z=0, XY origin at the blank center."""

from build123d import Circle, Polygon, Pos, RectangleRounded, extrude


def solid(layout):
    if layout.polygon:
        face = Polygon(*layout.polygon, align=None)
    elif layout.part == "plate":
        face = RectangleRounded(layout.width, layout.depth, layout.dims["corner_mm"])
    else:
        face = Circle(layout.width / 2)
    for hole in layout.holes:
        face -= Pos(hole.x, hole.y) * Circle(hole.diameter / 2)
    shape = extrude(face, amount=layout.height)
    if not shape.is_valid or len(shape.solids()) != 1:
        raise ValueError("Expected one valid solid")
    return shape.solids()[0]


def export(folder, nominal, printable):
    from build123d import export_step

    from ..exchange import write_3mf_and_stl
    from .catalog import require

    shape = solid(nominal)
    require(
        export_step(shape, folder / "model.step", write_pcurves=False),
        "STEP export failed",
    )
    if printable != nominal:
        shape = solid(printable)
    write_3mf_and_stl(shape, folder / "print.3mf", folder / "print.stl")
