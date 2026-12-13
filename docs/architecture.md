# Phase 10 · Architectural projects

Choose an **architecture** project for coordinated storeys, site layout, walls, roofs, fixtures and architectural drawings. The existing [building workflow](buildings.md) remains available for shed framing details, lumber schedules and miniature exports. The example projects use assumed dimensions. They require qualified design review before construction.

## Try the workshop

Run `./cad example architecture` or `.\cad.cmd example architecture` on Windows. Open the printed index in a browser. The command creates two checked studies without modifying your projects.

| Study | What to inspect |
| --- | --- |
| [Garage and workshop](../examples/architecture/garage.toml) | A 24 × 36 ft footprint with a full upper loft, gambrel roof, 18 stair rises, east porch, strip footing and a rear utility space. See the 14 sheets, model cutaways, site clearance, service runs and finish schedules. |
| [Courtyard studio](../examples/architecture/courtyard.toml) | Follow the junctions of two gables over an L-shaped shell, check the valley lengths and inspect the terrace in plan and section. |

To create your own copy, choose a new name and run the following commands. Edit `projects/my-garage/design.toml` before building. Record measured dimensions, survey references and assumptions in the project brief.

```sh
./cad new architecture my-garage
./cad build my-garage --json
./cad validate my-garage --json
./cad review my-garage --json
./cad inspect my-garage
./cad ifc my-garage
./cad dashboard my-garage --portable
```

Each build publishes a dated folder under the project's `out` directory after reopening the STEP, IFC, DXF, GeoJSON and PDF files. Validation compares the current source, export hashes, coordinates, solid intersections, schedules and page geometry to that revision. A later edit requires a new build. Run `./cad compare my-garage --lock opening.D01` after a second build to check the overhead door record, quantities and projected front edges. The storey coordinates, element IDs and quantities also appear in the [read-only agent tools](review.md).

**Privacy** · The IFC carries all of `design.toml`, including comments, names and site coordinates. Keep designs and exports local until you have reviewed them for sharing. A portable dashboard copies checked exports and the source.

## Set up the geometry

Use millimetres throughout. +X is east, +Y north and +Z up. Define up to 20 levels from lowest to highest. The example datum is the finished ground floor at Z = 0. Each `[[levels]]` entry has an `id`, finished floor `z_mm`, clear `height_mm`, floor zone thickness `slab_mm`, exterior wall thickness `wall_mm` and `outline`. Supply the outside corners once in counterclockwise order. Use horizontal and vertical edges with a turn at each corner. The wall thickness extends inward. Concave corners are supported.

The next floor datum equals the current datum plus clear height plus the **next** slab thickness. For example, 2,848 mm clear plus a 200 mm floor zone places the loft at 3,048 mm. Keep the upper outline within its supporting floor. Check any exposed terraces and drainage manually. The upper slab represents a whole floor assembly. Its thickness does not specify members or load capacity.

- The first directed exterior edge of level `ground` is `ground-w1`. Keep the outline start and direction stable to preserve host IDs. Each `[[partitions]]` row specifies `id`, `level`, orthogonal centerline `start` and `end` points, and `thickness_mm`. Stop at the adjoining wall face. Solid partition intersections are rejected.
- For `[[openings]]`, choose a unique `id`, a `wall` ID and `kind` of `door`, `overhead-door` or `window`. Measure `offset_mm` from that wall's start to the first rough jamb, then specify `width_mm`, `height_mm` and optional window `sill_mm`. Doors use `hinge = "start"` or `"end"` and `swing = "left"` or `"right"` as seen along the wall. Left is inward on the perimeter. Check actual clear widths and swings. The closed-position proxies do not simulate travel.
- For `[foundation]`, select `type = "slab"` for the ground slab alone. A `"strip"` adds a continuous perimeter footing centered on the exterior wall centerline, with `width_mm` and `depth_mm`. A `"raft"` adds the specified `depth_mm` beneath the full ground slab. Confirm frost depth, soil bearing, drainage, reinforcement, anchors and load paths separately.

## Use the outputs

| Output | Purpose |
| --- | --- |
| `drawings.pdf`, `review.svg` | Scaled drawing issue and a quick overview of the first four levels. Verify the scale bars. |
| `plans.dxf` | Full-size model-space plan layers at the same XY datum. Each storey has its own prefix. Initially only the lowest plan is visible. Enable other levels, roof edges, utilities, site and limits in your layer manager. Z datums are in the labels and schedules. |
| `model.html` | Offline 3D review. Choose a level to remove upper works, isolate utilities or display site and terrain. Use the section slider, roof toggle and component picker. |
| `model.step`, `model.ifc`, `site.geojson` | Named solids, IFC4 model with spatial hierarchy and metric GIS features for QGIS. Terrain is a survey surface, separate from the building solids. |
| `levels.csv`, `spaces.csv`, `walls.csv`, `openings.csv` | Gross and net areas, clear floor regions and host geometry. Net area excludes exterior walls, partitions and stair openings at that floor. |
| `elements.csv`, `takeoff.csv` | Component bounds, roles and volumes. Grouped takeoff excludes schematic service envelopes. Assembly volumes include cavities within nominal wall and floor zones. These are concept volumes, unsuitable for direct purchasing. |
| Roof, stair, service, site and finish CSVs | Inspect slopes, joint edges, voids, clearances, route lengths, setbacks and surface quantities. Waste allowances apply only where specified. |
| `checks.json` | Source and export hashes, model totals, warnings, fit checks and measured PDF bar lengths. |

## Workflows and limits

- [Convert an existing plan or building](architecture-from-plan.md) with `./cad new architecture new-copy --from-plan original`. Review generated IDs and assumptions.
- [Roof geometry](roofs.md) covers gable, hip, gambrel, lean-to and intersecting L/T gables on the highest level. [Exterior access](architecture-access.md) covers decks, covered porches, straight flights and guards.
- [Electrical, plumbing and finishes](architecture-services.md) covers schematic centerlines and material surfaces. [Site checks](architecture-site.md) explains the local coordinate system, setbacks, triangular terrain and QGIS.
- [Drawing sets](architecture-drawings.md) explains paper choices, sections and how to read the bar on each view. Site scale can differ from building scale.
- [IFC import and export](architecture-ifc.md) covers Bonsai, FreeCAD, checked source recovery and external models. [Deployment](fleet.md) covers installation and rollback.

Review clearances, supports, spans, service penetrations, accessibility, fire separation, site conditions, setbacks and permits with the appropriate professionals. No structural sizing, building-code approval or boundary certification is performed.
