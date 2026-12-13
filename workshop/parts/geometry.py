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
    from build123d import Mesher, export_step, export_stl

    from ..exchange import write_3mf
    from .catalog import require

    shape = solid(nominal)
    require(export_step(shape, folder / "model.step"), "STEP export failed")
    if printable != nominal:
        shape = solid(printable)
    mesher = Mesher()
    mesher.add_shape(shape, linear_deflection=0.002, angular_deflection=0.08)
    write_3mf(mesher, folder / "print.3mf")
    require(
        export_stl(
            shape, folder / "print.stl", tolerance=0.002, angular_tolerance=0.08
        ),
        "STL export failed",
    )
