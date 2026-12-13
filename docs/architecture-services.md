# Electrical and plumbing layouts, insulation and finishes

A project of kind `architecture` can carry electrical and plumbing points, routed centerlines and a finish takeoff. These are conceptual layouts. Have qualified local professionals check electrical loads and protection, pipe sizing, drainage slope and venting, clearances, firestopping, thermal and moisture performance, local code and permits before construction.

Use the editable `projects/NAME/design.toml`. For an existing project called `garage`, run `./cad build garage --json` and `./cad validate garage --json`. On Windows use `.\cad.cmd`. Review the service plans and schedules in the new revision. The [garage example](../examples/architecture/garage.toml) includes both trades.

## Place fixtures and route between them

Add top-level `[[fixtures]]` and `[[routes]]` tables. IDs start with a letter or digit, allow letters, digits, hyphens, underscores and dots, and have a maximum of 40 characters. Each point is `[x, y, height]` in millimetres. X increases east, Y north. A fixture's height is relative to its level's finished floor. A bend's height is relative to the **source** fixture's floor, including on a route between levels.

```toml
[[fixtures]]
id = "P1"
level = "ground"
kind = "panel"
at_mm = [320, 1300, 1500]

[[fixtures]]
id = "E1"
level = "ground"
kind = "outlet"
at_mm = [320, 3400, 450]

[[routes]]
id = "branch"
system = "power"
from = "P1"
to = "E1"
via_mm = [[320, 1300, 450]]

[[fixtures]]
id = "H1"
level = "ground"
kind = "manifold"
at_mm = [650, 10300, 750]

[[fixtures]]
id = "B1"
level = "ground"
kind = "sink"
at_mm = [1950, 10300, 750]

[[routes]]
id = "water"
system = "cold"
from = "H1"
to = "B1"
```

| System | Eligible fixture kinds |
| --- | --- |
| `power`, `lighting` | `panel`, `junction`, `outlet`, `switch`, `light` |
| `cold` | `manifold`, `sink`, `toilet`, `shower`, `water-heater` |
| `hot` | `manifold`, `sink`, `shower`, `water-heater` |
| `drain` | `sink`, `toilet`, `shower`, `cleanout` |

**Geometry conventions**

- Omit `via_mm` for a straight run. Each leg changes exactly one coordinate. Use one point per bend. A diagonal, reversal, repeated point or redundant bend fails validation. Endpoints track their fixture IDs. Bend coordinates remain fixed when fixtures move.
- Markers are 80 mm cubes centered on fixtures. Line symbols have a 20 mm square cross section. These sizes are drawing conventions. Treat their volumes in the general takeoff as marker geometry only. Keep the full symbols inside the clear room volume, away from partition footprints and other service symbols. A plan crossing can pass when the elevations separate the symbols.
- A straight run needs more than 80 mm between marker centers. Allow more than 50 mm from a fixture center to a bend and more than 20 mm between bends. The incoming segment owns the corner. Use a shared fixture such as a junction for a branch and depart along a different face.
- Draw each riser vertically. Bends must be in a clear storey. Riser lengths include the floor assembly. The visible envelopes stop at the slab faces. Each leg must have a visible portion outside the slabs. The model flags the crossing and leaves the slab intact for penetration review. An unconnected marker also produces a warning.
- Walls, including door and window zones, remain outside the routing space. The layout omits in-wall runs, circuit design, pipe fittings, slopes and installation allowances. No centerline check can establish regulatory clearances or actual product fit.

**Read the schedules**

`fixtures.csv` gives world coordinates, including absolute Z. `routes.csv` contains one row per leg, with world start and end coordinates, start level, parent route and fixture IDs. `service-lengths.csv` totals centerline metres, route counts and segment counts per trade and system. The branch above measures 1.05 m vertically and 2.10 m horizontally, for 3.15 m total. The cold-water example measures 1.30 m. These lengths exclude slack, joint and termination allowances, and cable counts.

## Measure surface quantities

Each named layer is optional. Include both insulation fields together. Thickness must be positive and fit the exterior wall depth on every level. Material names can include spaces. Waste is a separate percentage between 0 and 100 and defaults to zero.

```toml
[finishes]
floor = "sealed surface"
ceiling = "gypsum"
interior = "gypsum"
exterior = "siding"
insulation = "mineral-wool"
insulation_mm = 100
waste_percent = 10
```

`finishes.csv` separates gross area, deductions, net area, waste and area with allowance for each level and layer. Insulation rows also give net and adjusted cubic metres. These quantities add no extra solids or finish thickness to the model.

| Layer | Measurement |
| --- | --- |
| Floor | Plan footprint less wall and partition footprints and that level's stair opening. Matches the net area in `levels.csv`. |
| Ceiling | Clear plan area less the stair opening in the floor directly above. Assumes a flat ceiling. |
| Interior | Exposed inside perimeter times clear height. The perimeter includes both exposed partition faces. Deduct each exterior opening once and each partition opening twice. |
| Exterior | Outer perimeter times clear height, less exterior openings. |
| Insulation | Exterior wall footprint divided by wall depth gives a length that accounts for corners. Multiply by clear height and deduct exterior openings once. Multiply the net square metres by insulation thickness in metres to obtain volume. |

For example, 47.8 m² of net wall insulation at 80 mm thickness gives 3.824 m³, or 4.2064 m³ with a 10% allowance. This estimate covers straight storey walls. Check gable infill, roof insulation, floor zones between levels, framing displacement, joints, trim, opening returns, finish specifications and package rounding separately.
