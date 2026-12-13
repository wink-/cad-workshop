# Architectural drafting

CAD Workshop produces single-level, orthogonal floor plans. You can create the entire drawing from a text editor or an agent. Use LibreCAD or another DXF editor for independent review. The design source stays in the project, with a separate folder for every successful export.

## First sheet

Run these commands from the checkout. In Windows PowerShell, replace `./cad` with `.\cad.cmd`.

```bash
./cad example plan
./cad new plan studio
./cad build studio
./cad validate studio
```

The first command writes a standalone example under `out/`. The next three create and check an editable project under `projects/studio/`. The starter has a 24 × 18 ft footprint, three rooms, three swing doors and five windows. Open `plan.pdf` in the directory printed by the build. The example should have 432 ft² of footprint and 382.6 ft² of net room area.

For metric work, use `./cad new plan studio-mm --units mm`. This converts the example coordinates once and selects A4 at 1:50. The default inch template uses US Letter at 1:48. Changing the units field of an existing file reinterprets every number. Convert all lengths together if changing systems.

Existing v0.2 plan folders contain an empty brief and an old schema. Generate a new starter with a different name, copy the measured information into it and keep the original until the new plan is verified. Setup leaves existing designs untouched.

## Draw a project

Edit `projects/studio/design.toml`. The project name matches the folder. Use printable ASCII for titles, revisions, room names and IDs. The plotted sheet carries the supplied title and revision. Geometry is entered as decimal inches or millimeters. Model space uses millimeters internally. X points east and Y points north. The starter puts its origin at the southwest exterior corner.

### Walls

A wall has a directed centerline and a thickness. Use letter-led, unique IDs of up to 12 letters, digits, hyphens or underscores for walls and up to four for openings. Each endpoint must land on another centerline. T-junctions can land partway along a wall. Square wall ends extend by half the thickness, and overlapping wall areas are united.

```toml
walls = [
  { id = "south", start = [3, 3], end = [285, 3], thickness = 6 },
  { id = "north", start = [3, 213], end = [285, 213], thickness = 6 },
  { id = "west", start = [3, 3], end = [3, 213], thickness = 6 },
  { id = "east", start = [285, 3], end = [285, 213], thickness = 6 },
]
```

This four-wall example is one room. When removing the template partitions, remove their openings and update the room labels too. Use one connected wall network with at least one closed interior. Only horizontal and vertical runs are supported. Corners, stepped outlines and partitions can share nodes. Freestanding walls, curved runs and detached structures require a different model.

### Doors and windows

```toml
doors = [
  { id = "D1", wall = "south", offset = 21, width = 36, height = 80, hinge = "start", swing = "left" },
]
windows = [
  { id = "W1", wall = "south", offset = 93, width = 48, height = 48, sill = 36 },
]
```

- Walk along the wall from start to end. Measure `offset` to the first jamb. The other jamb is at offset plus width. For the south wall above, D1 begins 24 inches from the west exterior face because the wall starts at X = 3.
- Hinge `start` means the first jamb. Hinge `end` means the second. Swing `left` or `right` is relative to the directed wall, regardless of which jamb carries the hinge. On a west-to-east wall, left opens north. Reversing a wall requires reviewing offsets, hinges and swings.
- The width is the drawn opening and ideal leaf radius. Confirm actual rough opening, clear passage and product dimensions separately. Door sweeps are 90° sectors checked against walls and one another. The check omits furniture, hardware projections and accessibility requirements.
- Openings must be inside their host runs and clear of junctions and each other. Windows use three glazing lines. Heights and sills feed the schedule. They do not change the 2D cut. Verify vertical clearances separately.

### Rooms and dimensions

```toml
rooms = [{ name = "Studio", at = [144, 108] }]
dimensions = [{ axis = "x", start = [6, 33], end = [282, 33], at = 52 }]
```

Use one label point inside each named room. The walls define its geometry. Remaining enclosed areas get automatic names. A label may shift to avoid door swings. When space is tight, the drawing drops secondary room text and keeps the full CSV. Net area uses the inside wall faces before cutting openings. It excludes thresholds and wall thickness. Footprint uses the exterior outline. Neither figure is a regulatory area certification.

Overall exterior spans and eligible perimeter opening chains are generated automatically. Short chains that cannot accommodate their text are listed in `checks.json`. Their openings remain in the schedule. Explicit dimensions use projected witness points. For axis `x`, `at` is the Y coordinate of the dimension line. For axis `y`, it is the X coordinate. Explicit witness points are fixed coordinates. Review them when moving a wall. Imperial labels round to the nearest 1/16 inch. Metric labels round to 0.01 mm.

**Practice edit.** In the original three-room plan, move the spine 12 inches east. Change both spine X values from 180 to 192 and the divider's starting X to 192. Increase the revision, rebuild and compare the schedules. The studio gains 17 ft². The doors hosted on the spine follow it.

## Plotting

Choose a positive integer denominator in `scale`. The sheet and scale can also be overridden for a single build. The validation command checks the last completed build with its recorded settings.

```bash
./cad build studio --paper tabloid --scale 1:32
./cad build studio --paper a3 --scale 50
./cad validate studio --json
```

| Landscape paper | Physical sheet |
|---|---|
| letter | 11 × 8.5 in |
| tabloid | 17 × 11 in |
| arch-d | 36 × 24 in |
| a4 | 297 × 210 mm |
| a3 | 420 × 297 mm |
| a2 | 594 × 420 mm |

The PDF keeps the requested ratio. The build rejects a drawing that will not fit inside the frame. Choose a larger sheet or a larger denominator. Print at **100% or Actual size** with the matching paper and landscape orientation. Disable fit, shrink and borderless enlargement. Measure the printed bar with a ruler. On the default Letter example 4 feet must measure 1 inch and the 24-foot span must measure 6 inches. On the metric example 1 meter must measure 20 mm. Printer drivers can still rescale a verified PDF.

## Deliverables and checks

| File | Purpose |
|---|---|
| `plan.pdf` | Scaled vector sheet with north arrow, title block, schedules and scale bar |
| `plan.dxf` | Full-size millimeter model with closed wall outlines, glazing, door arcs, tags, room text and native dimension entities |
| `review.svg` | Browser preview. Use the PDF for scaled printing |
| `walls.csv` | Wall axes, thicknesses and centerline lengths in mm |
| `openings.csv` | Host wall, offset, width, height, sill, hinge and swing |
| `rooms.csv` | Net m², net ft² and plotted label anchors |
| `design.toml` | Exact input snapshot. Edit the copy in the project root |
| `checks.json` | Plot settings, totals, read-back checks, omitted chains and file hashes |

DXF layers are A-WALL, A-DOOR, A-GLAZ, A-DIMS, A-ROOM and A-TAGS. Dimension labels are formatted for the plan units, with full-size millimeter measurements stored in the geometry. Regenerate after changes so labels and schedules stay coordinated. Use `cad apps draft` to preview the optional LibreCAD installation.

The build reopens the DXF, checks the wall outlines against the openings, and measures door leaves, arcs, glazing and dimensions. It also reads PDF page boxes, text, vector positions and scale after transformations. File hashes and current project inputs are checked again on validation. Review the drawing visually, especially custom dimensions and crowded labels. The sheet is a design concept. Site survey, structure, code, egress, accessibility and permit review remain separate.
