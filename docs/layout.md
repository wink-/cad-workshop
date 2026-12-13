# Furniture and workshop layouts

Use `cad layout` to place furniture, fixtures and equipment against the latest verified [plan](drafting.md) or [building](buildings.md). The layout keeps its own editable file. Building it leaves the floor plan, architectural drawings and 3D model unchanged.

## Try the garden studio

Run from the workshop root. On Windows replace `./cad` with `.\cad.cmd`.

```sh
./cad new plan studio
./cad build studio
./cad layout --catalog
./cad layout studio --init
```

Open the printed output directory and review `layout.pdf` or `review.svg`. Edit `projects/studio/src/layout.toml` and run `./cad layout studio --json` for a new review. Rebuild the underlying plan after changing `design.toml`. A new build also lets you choose the layout's paper and scale, for example `./cad build studio --paper a3 --scale 50`.

`--init` tries a workbench, desk, shelf, printer stand and tool cart along room edges, skipping examples that do not fit. It preserves an existing layout. For a different starting point, use [the five-item example](../examples/layout/studio.toml) as `src/layout.toml` in a fresh studio instead of using `--init`. In a tight room, enter measured sizes directly.

## Set positions and access

```toml
units = "in"
approach = 24
items = [
  { id = "B1", kind = "workbench", at = [75, 190], size = [72, 30], clearance = [36, 4, 2, 4] },
  { id = "P1", kind = "printer-stand", at = [25, 108], angle = 90 },
  { id = "C1", kind = "custom", at = [120, 24], size = [44, 22], angle = 180, clearance = [32, 0, 0, 0] },
]
```

| Field | Meaning |
| --- | --- |
| `units` | `mm` or `in` for all positions, sizes and distances in this file. One inch is exactly 25.4 mm. |
| `approach` | Optional clear depth opposite the door swing, measured from the wall face over the opening width and clipped to the adjoining room. Zero or omitted disables this strip. The starter's 24 in is illustrative. |
| `id` | A unique short label, case insensitive. Start with a letter and use up to eight letters, digits, underscores or hyphens. A layout holds 1–200 items. |
| `kind` | A name from `cad layout --catalog` or `custom`. Catalog sizes and access allowances are examples in mm. |
| `at` | Footprint **center** in the plan's coordinate system. Positive X points east and positive Y north. |
| `size` | Local width and depth before rotation. Required for `custom`, optional for catalog items. |
| `angle` | Counterclockwise degrees. At 0, 90, 180 or 270 the front faces south, east, north or west. Defaults to 0. |
| `clearance` | Four nonnegative margins around the footprint in front, right, back, left order. At 0° they extend south, east, north, west. They rotate with the item. Catalog defaults reserve front access only. Custom items default to zero on all sides. |

## Read the results

Each run writes a fresh `projects/NAME/out/layout-…Z/` directory. The drawing shows the front as a heavy edge, service areas in amber, door approaches in blue and conflicts in red. A placement conflict returns exit code 1 and keeps the results available for review. A stale or damaged source build, invalid input or failed export check prevents publication.

- **layout.pdf** and **review.svg** show sheet A-102. The plot uses the underlying build's paper and scale. Print the PDF at actual size, then measure the scale bar. Schedule dimensions use the plan's units and round to one decimal place.
- **layout.dxf** includes the plan's wall geometry, opening tags, door arcs and dimension entities in full-size mm. Toggle `A-FURN`, `A-FRONT`, `A-FURN-ID`, `A-CLEAR` and `A-APPR` for footprints, front edges, IDs, access envelopes and approaches. The exporter reopens the DXF and PDF to check geometry and scale.
- **items.csv** lists every item, including off-sheet items and labels that cannot fit, with room, center, angle, local sizes and clearances in mm.
- **layout.toml** captures the input for this run. **checks.json** ties it to the floor-plan revision and file hashes. Each finding gives affected IDs, a point in plan mm, an area and a suggested fix. The checks also list omitted labels, tight opening dimension chains and items clipped at the plan bounds.
- **Room totals** in `checks.json` give net floor, equipment footprints, service space beyond those footprints and remaining unallocated area in m². These are clipped unions, so shared space counts once. Unallocated area includes door movement and circulation space.

Each footprint and its service envelope must fit inside one room and clear every door sweep. Positive-area overlaps between two footprints or between a footprint and another item's service space are flagged. A footprint may not obstruct an enabled approach. Touching faces are allowed. Service areas can share space with one another and with door approaches.

These checks cover rectangular floor footprints in two dimensions. Inspect dense annotations and confirm actual clearances, moving parts, feed paths, heights, window access, utilities, mounting, accessibility, circulation and local code independently. A passing layout does not establish a continuous exit route or certify safe machine operation.
