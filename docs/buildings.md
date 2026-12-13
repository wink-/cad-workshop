# Parametric sheds and small buildings

Work with a single editable floor plan and a set of vertical dimensions. Each successful build saves a full revision. The starter is a 16 × 12 ft detached workshop with 8 ft plates, a 6-in-12 gable, one door and three windows.

**Concept study only.** The geometry checks cannot establish structural capacity, code compliance or suitability for your site. Obtain local review of loads, spans, bearings, foundations, connections, bracing, setbacks, permits and egress. Confirm products, actual stock, joints and cut details before buying or cutting material.

## Build the example

Run from the checkout. In Windows PowerShell replace `./cad` with `.\cad.cmd`. The example builds in an isolated folder. The other commands create an editable project and its first revision.

```bash
./cad example building
./cad new building workshop
./cad build workshop
./cad validate workshop --json
```

Open `model.html` in a WebGL browser. Switch between Envelope and Framing, hide the roof and select a member to see its ID, section and long length in millimeters. Drag to orbit. Use the mouse wheel or + and - to zoom. Arrow keys also orbit with the canvas focused. All geometry lives inside the file. If local HTML or WebGL is disabled, open the STEP models in FreeCAD.

Open `drawings.pdf` to review the whole set. US projects start on landscape Tabloid at ¼ inch per foot. Use `./cad new building workshop-mm --units mm` for A3 at 1:50. Print at actual size with scaling disabled. The 4 ft bar must measure 1 inch on the starter and the 1 m bar must measure 20 mm on the metric version.

## Use an existing floor plan

```bash
./cad new plan studio
./cad new building studio-3d --from-plan studio
./cad build studio-3d --paper a2 --scale 1:50
./cad validate studio-3d
```

The copy preserves project units, walls, openings, dimensions, rooms and original sheet settings. It adds example framing and roof values. The source plan stays unchanged. Edit the building's own `projects/studio-3d/design.toml` for all future plan and model revisions. Copy any applicable brief or survey references separately. An existing v0.3 building brief has an empty dimensions table. Transfer its measured information to a newly named project and retain the original.

A building needs four continuous perimeter walls of equal thickness forming a rectangle. Interior partitions may terminate on continuous runs at T-junctions. Crossing walls, freestanding ends, split exterior runs, stepped envelopes, multiple floors and other roof shapes are outside this version. The [floor-plan guide](drafting.md) explains the wall format and the broader 2D capabilities.

## Specify the model

Use the top-level plan tables and the final `[building]` table in the generated file. Keep every length in the declared units. In the CAD exports, +X points east, +Y north and +Z up. Z = 0 is the top of the floor deck. STEP and DXF use millimeters at full size.

- **Wall runs.** Centerlines are directed. Opening offsets run from the first point to the first jamb. The south and north frames occupy the full width. The west and east frames fit between them. Terminating partitions stop at the receiving face. Wall thickness is the modeled framing depth. Check this carefully when copying a drawing whose walls included finishes.
- **Openings.** Width, height and sill define the modeled rough opening. Door swing and glazing are 2D symbols. The 3D solids contain voids. Check the manufacturer's rough opening, actual door leaf, clear path and sill separately.
- **Roof.** The ridge runs east to west. Pitch is always rise per 12 horizontal units, including on metric projects. Overhang is a horizontal distance applied to all four sides. Each roof half extends from eave to ridge with plumb ends. The underside meets the outside wall line at plate height. Deck thickness and rafter depth are measured normal to the slope.
- **Sections.** A-A looks west at a fraction of total width from the west face. B-B looks north at a fraction of depth from the south face. Choose values strictly between 0 and 1. Place cuts inside openings or through solid walls, away from exact jambs and faces. Gaps at doors and windows represent empty openings.

| Building field | Starter | Meaning |
|---|---:|---|
| `wall_height` | 96 in | Floor datum to top of double plate |
| `overhang` | 12 in | Horizontal eave and rake projection |
| `floor_deck`, `roof_deck` | 0.75, 0.625 in | Thicknesses used in the floor and roof envelopes |
| `face` | 1.5 in | Actual narrow face of standard framing members |
| `header_depth` | 7.25 in | Height of a single full-wall-depth header placeholder |
| `joist_depth`, `rafter_depth` | 7.25, 5.5 in | Actual modeled board depths |
| `stud_spacing`, `joist_spacing`, `rafter_spacing` | 16, 16, 24 in | Layout grids with fitted end bays |
| `pitch` | 6 | Rise per 12, from 0.1 through 24 |
| `section_x`, `section_y` | 0.22, 0.50 | Section locations as fractions |
| `waste_percent` | 10 | Extra allowance shown separately in the takeoff |

Grid positions begin at the low-coordinate end. Wall framing includes end studs, two top plates, a base plate interrupted at doors, paired kings and jacks, headers, window sills and grid cripples where they fit. Gable studs follow the roof slope. Joists run north-south between two rims. Rafters meet at the ridge. End rafters line up with the gables. Larger rake overhangs include fly rafters and lookouts. This is a layout rule, with no span sizing or engineered details. Ridge support, ties, birdsmouths, splices, corner backing, bracing, fastening and foundation design require additional work.

## Review a revision

Edit the root `design.toml`, update the revision and rebuild. Builds stage exports, reopen them and publish together under `out/building-…`. The previous revision remains intact on failure. Use `--paper` and `--scale` for a single build. Sheet count changes with space available. An oversize view fails at its requested scale. Choose larger paper or a larger denominator. The validation command uses the recorded settings.

| File | What to check |
|---|---|
| `drawings.pdf` | Floor plan, four elevations, two sections, floor and rafter layouts, framing views for each wall. Larger pages also show an unscaled illustration and totals on the first sheet. |
| `building.step` | Floor and roof zones, cut walls and gable ends as separate named solids |
| `framing.step` | Alternative timber-only assembly with named members. The envelope and frame occupy the same space. Inspect each separately. |
| `model.html` | Interactive envelope and framing review |
| `plan.pdf`, `review.svg`, `plan.dxf` | Standalone plan, browser preview and dimensioned CAD plan |
| `views.dxf` | Full-size projected outlines, grouped by view. Use the PDF for plotted dimensions. |
| `walls.csv`, `openings.csv`, `rooms.csv` | Directed centerlines, host IDs, dimensions and net room areas |
| `components.csv` | Assembly, member ID, host, role, opening, bounding coordinates and modeled volume. IDs refer to this revision. |
| `cut-list.csv` | One row per timber with modeled section, long and short edges and end angles off square. Rafter ends are parallel plumb cuts. Gable studs use the roof bevel. |
| `takeoff.csv` | Floor footprint, exposed exterior faces less openings, both gable triangles, both sides of partitions, sloped roof including overhangs and total long lengths by timber section. Net metric and US quantities and a separate metric allowance. |
| `design.toml`, `checks.json` | Frozen input, modeled quantities, CAD read-back checks and file hashes |

The takeoff is a geometry estimate. It omits sheet nesting, kerf, stock lengths, sheathing laps, ridge details, trim, finishes, fasteners and purchased assemblies. A continuous plate may exceed available stock. Verify a splice plan and actual lumber before converting these estimates to an order.

**Practice change.** In the inch starter, move D1 east by changing its offset from 22.25 to 50.25. Change pitch from 6 to 8. Rebuild. The door shifts by 28 inches and the A-A cut now passes through solid wall. The ridge, rafter lengths and roof area increase. The footprint and room area stay fixed. Check the header, host, cuts and opening coordinates against the previous revision.

## Optional second reader

The workshop validates STEP solids against expected vertices and volumes, checks every projected DXF outline, checks paper size and PDF vectors, and reconciles the timber schedule. For an independent check in FreeCAD, open its Python console, replace both paths and run the following.

```python
import runpy
runpy.run_path(r"/path/to/cad-workshop/examples/building/check_freecad.py", init_globals={"exchange": r"/path/to/output/revision"})
```

The script compares STEP solid counts, bounding boxes and volumes against the component schedule. It checks for solid interference within each assembly. The checks cover geometry. They cannot assess a load path or connection strength.
