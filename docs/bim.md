# IFC4 handoff for plans and buildings

Use `cad ifc` to share a checked local revision with an IFC reader such as [Bonsai](https://bonsaibim.org/). Keep editing `projects/NAME/design.toml`. Rebuild and export again after changes. The command runs offline with the workshop core.

## Try a building

Run from the workshop root. On Windows replace `./cad` with `.\cad.cmd`. Choose an unused project name when creating a sample.

```sh
./cad new building garden-bim
./cad build garden-bim
./cad validate garden-bim
./cad ifc garden-bim --json
```

For an existing project, use `./cad revisions garden-bim` and pass a build ID with `--revision` to select a historical snapshot. The default is the latest build. Export checks the build file hashes and refuses the latest build if its source differs from the editable design.

## Extrude a plan

```sh
./cad new plan plan-bim --units mm
./cad build plan-bim
./cad ifc plan-bim --height-mm 2700
```

**A standalone plan has no measured wall height.** Omitting the override assumes 2438.4 mm (8 ft). Export stops if an opening projects above that height. Buildings always use the specified wall height and reject the override. Each export records the value and its source.

## Inspect the export

The new directory `projects/NAME/out/ifc-…Z/` contains the following files.

| File | What to check |
| --- | --- |
| `model.ifc` | Site, building, ground storey, rooms, walls and hosted openings. A building includes the floor zone, gables and a two-slab roof. |
| `framing.ifc` | Building only. Inspect the individual members separately. The envelope occupies the same space as the timber. Adding their volumes would double count material. |
| `elements.csv` | IFC class, GlobalId, design ID, host, role, rough opening dimensions and world bounds. Volumes use m³ and room areas use m². |
| `checks.json` | Source revision and hashes, height assumption, element counts, file hashes and scope. |

- Geometry uses mm, +X east, +Y north, +Z up and the floor at Z = 0. Both models share this local datum. There is no surveyed position or true-north correction.
- Each wall carries its directed axis and dimensions in the `CADWorkshop` property set. Each opening cuts its host using `IfcRelVoidsElement`. The matching `IfcDoor` or `IfcWindow` fills the void via `IfcRelFillsElement`. Inspect the rough width, height, sill and offset. Doors retain the [plan hinge and swing convention](drafting.md). Panel and hardware geometry, clear passage and fabrication fits remain unspecified.
- Hide spaces when inspecting walls. Space solids extend to the wall height. Room area excludes wall footprints and thresholds. Plan wall joints belong to the first intersecting wall in input order. Building corners follow the [building runs](buildings.md). The export compares room totals, wall IDs and opening details against the build and also checks building component bounds and volumes.
- To match a building wall to `components.csv`, prepend `wall-` to its design ID. Other shell and timber IDs match directly. Space IDs follow `rooms.csv` order. An opening and its semantic fill share their source ID, so use the IFC class or GlobalId to distinguish them.
- GlobalIds use the project folder name, IFC filename, class and element key. Moving a named opening keeps its identity. Renaming the project or an element changes its identity. Space keys use the room name and occurrence. Member keys use role, group, opening and bounds so renumbering elsewhere preserves unchanged pieces. Give unrelated projects distinct names when combining models across machines.

## Optional independent check

The core reopens the serialized bytes and checks the mapping against build schedules. For schema and geometry validation with [IfcOpenShell](https://docs.ifcopenshell.org/), run this separate script on a locally generated export. Replace `EXPORT_DIRECTORY` with the folder printed by `cad ifc`.

```sh
uv run --no-project --python 3.12 examples/bim/check_ifc.py "EXPORT_DIRECTORY"
```

Use a machine with `uv` and compatible IfcOpenShell wheels. The first run downloads the script's dependencies into an isolated environment. Add `--offline` after `uv run` to reuse a prepared cache. The checker verifies export hashes, IFC4 schema and EXPRESS rules, millimetre units, element identities, opening links, bounds, net volumes and room areas. It leaves the core lock and environment unchanged.

Before handoff, inspect one known span, a door and a window in the receiving application. Verify the ridge and a rafter against the building drawings. Keep these conceptual models private until sharing is authorized. Stock, connections, loads, foundations, code and permits still require project-specific review.
