# Furniture and workshop storage

Start with the [12 ft garage workbench](../examples/wood/workbench.toml). Run these commands from the workshop root, substituting `.\cad.cmd` for `./cad` on Windows.

```sh
./cad new wood garage-bench --family workbench
./cad build garage-bench --json
./cad validate garage-bench --json
./cad cut garage-bench --json
./cad cut garage-bench --check --json
```

Edit `projects/garage-bench/design.toml` and record measured dimensions and shop assumptions in `brief.md`. Build and validate again after an edit, then regenerate the cut plan. Leave the earlier revision in place for comparison.

All dimensions are in millimeters. The origin is the front left floor corner. X points right, Y toward the back and Z up. Width × depth × height describe the closed wood envelope. Include extra room for handles, open drawers, door swings, baseboards, clamps and installation access.

| `--family` | Example size | What you get |
| --- | --- | --- |
| [workbench](../examples/wood/workbench.toml) | 3657.6 × 762 × 914.4 | Replaceable split top, drawers, open knee space, adjustable shelving and a hinged cabinet |
| [bench](../examples/wood/bench.toml) | 1371.6 × 406.4 × 457.2 | Low open timber frame with sheet seat |
| [table](../examples/wood/table.toml) | 1524 × 762 × 762 | Four legs, front and rear rails, three transverse supports |
| [desk](../examples/wood/desk.toml) | 1650 × 720 × 760 | Left drawer stack and right knee space |
| [kitchen](../examples/wood/kitchen.toml) | 900 × 600 × 900 | Two doors and a recessed plinth. Add countertop clearance separately. |
| [garage](../examples/wood/garage.toml) | 1100 × 600 × 2100 | Tall cabinet with paired doors and four adjustable shelves |
| [workshop](../examples/wood/workshop.toml) | 800 × 620 × 850 | Four drawers with side-mounted slides |
| [shelves](../examples/wood/shelves.toml) | 800 × 320 × 1800 | Open-front bookcase with four adjustable shelves |

## Size the frame

The starter uses 18 mm birch plywood over measured 38.1 × 88.9 mm framing. Two 1828.8 × 762 mm panels meet on a support at the center. Each top section fastens independently to both longitudinal rails. The 3606.8 mm rails allow end trimming on 12 ft stock. Every sample panel fits individually on a 2438.4 × 1219.2 mm sheet with 5 mm trim per edge.

Set the top-level `material` and `thickness_mm` for the tops, cases, doors and drawer faces. Under `[frame]`, set the lumber material, narrow `thickness_mm`, wide `width_mm`, perimeter `inset_mm` and elevation of the bottom of each storage support in `lower_rail_z_mm`.

- List one to eight `bays` from left to right. Choose `"drawers"`, `"open"` for an empty span, `"shelves"` for an open-front case or `"doors"` for a hinged case. The storage settings below apply to each bay of its type.
- Use a `top_sections` count that divides the bay count evenly. Cross rails run under the seams, at both ends and at each bay midpoint. A case sits on front and rear lower rails with 2 mm clearance at each post and 4 mm above.
- To put the knee space on the left of a desk, change its frame to `bays = ["open", "drawers"]`. Recheck the drawer and knee clearance before cutting.

## Configure storage

For freestanding cases, set `[case].fronts` to `"doors"`, `"drawers"` or `"shelves"`. Use `plinth_mm = 0` to stand directly on the floor or specify a plinth height and front recess in `toe_mm`. All cases have full-height sides, a top and bottom between them and a full applied back. Choose the measured `back_mm` and `back_material`.

- **Shelves** — Set `shelves` from 0 to 10. An empty `shelf_bottoms_mm` list distributes them evenly. Otherwise supply one underside elevation per shelf from the **bottom of that case**, in ascending order. Leave room for alternative pin positions. Shelves clear each side by 1 mm. A hinged case sets them back 80 mm for fittings, an open-front case 5 mm.
- **Doors** — Set `doors` to 1 or 2. For a single leaf choose `single_hinge = "left"` or `"right"` as viewed from the front. The starter uses full overlay fronts and 2 mm reveals.
- **Drawers** — Set `drawers` from 1 to 8. Choose box stock via `drawer_material` and `drawer_mm`. Fronts divide the height remaining after reveals. Leave `drawer_ratios = []` for equal heights. For a deeper lower drawer use `drawers = 2` and `drawer_ratios = [2, 1]`. The example keeps at least 60 mm of box side above its floor.

## Check hardware before drilling

In `[hardware]`, set `reveal_mm`, `pull_centers_mm`, `hinge_inset_mm`, `slide_length_mm`, `slide_clearance_mm` per side and `pin_pitch_mm` to match the selected hardware. The following drill patterns are **generic examples**. Compare every hole, depth and reference face to the manufacturer's template on scrap.

| Fitting | Modeled operations |
| --- | --- |
| Shelf pin | Three 5 mm holes 10 mm deep at each support. The middle hole center is 3 mm below the shelf underside. The outer positions are one pitch above and below. Use four pins at the same level. |
| Concealed hinge | 35 mm cup, 12 mm deep, centered 22.5 mm from the hinged edge. Cup screw centers are 45 mm apart. Plate pilots are 32 mm apart on a line 37 mm behind the front of the side panel. The example uses two hinges per leaf below 1000 mm, three below 1700 mm and four at 1700 mm or more. |
| Slide | Two 2.5 mm pilots, 9 mm deep, on each mating surface. One slide per side. Check length, closed position, gap, extension and load rating. |
| Pull | Two 5 mm through holes at the selected spacing. Drawer fronts and their inner box fronts have matching holes. Door pulls run vertically. |
| Case and top screws | Through clearance of 4.5 mm on sides or 5 mm on tops, with matching 3 mm pilots 25 mm deep in the receiving piece. Select screw length and head treatment separately. |

For the default workbench expect **60 wood pieces, 136 drilling operations and 52 hardware items**. In the build folder, inspect `review.svg`, `assembly.pdf` and `model.html` with the named solids in `model.step`. Match part IDs in `cut-list.csv` and `panels.csv` to `machining.dxf`, `operations.csv` and `hardware.csv`. The operation schedule measures coordinates from the piece minimum on its two remaining world axes. For example, an X face uses Y and Z in that order. The printable templates show the selected face toward you, reversing the horizontal axis on X−, Y+ and Z−. Follow the datum marks when turning stock over.

The workbench's `[prices]` table sets example rates per hardware item, including mounting screws for each fitting. Enter local prices in the project's currency. The currency label performs no conversion. Review [woodworking exports](wood.md) and the [cutting guide](wood-cutting.md) for stock, allowances and material costs.

## Shop fixtures, grooves, casters and folding wings

Optional fixture sections extend any `wood` `design.toml` without changing existing designs (see the [rolling table saw stand](../examples/wood/saw-stand.toml) example):

- **Custom pieces & hardware** — Add `[[extra_boards]]`, `[[extra_panels]]`, and `[[extra_hardware]]` (`id`, `material`, `origin_mm`, `size_mm`, `grain`, `role`, plus `at_mm` and `unit_cost` for hardware). Custom pieces flow through `model.step`, clash detection, `model.html`, `review.svg`, `assembly.pdf`, `cut-list.csv`, `panels.csv`, `hardware.csv`, and `cad cut`.
- **Notches & grooves** — Add `[[notches]]` for corner/edge cutouts and `[[grooves]]` for linear dado/miter-slot channels (`id`, `piece`, `uv_mm`, `size_mm`, `depth_mm`, optional `face` and `kind`). Cuts subtract real geometry in `model.step` and emit pockets on `machining.dxf` and `operations.csv`. Fasteners or bores entering a grooved or notched panel with less than `3.0 mm` of remaining web are rejected during validation.
- **Locking casters & tipping screening** — Add `[casters]` (`count`, `mounted_height_mm`, `plate_mm`, `load_rating_kg`, optional `block_material`, `block_thickness_mm`, `payload_kg`, `payload_cg_z_mm`) to auto-generate flat face-grain corner backing blocks at `Z = 0`, record `finished_elevation_mm` (`Z_wood + mounted_height_mm`), and emit conservative analytical static tipping-moment screening metrics (`TIPPING_RISK` warning when marginal) in `cad review`.
- **Folding wings** — Add `[[wings]]` (`id`, `material`, `size_mm`, `hinge_edge`, `hinge_origin_mm`, optional `fold_deg`, `bracket_clearance_mm`, cleats, and bracket hardware). `cad validate` checks clashes in both `deployed` and `folded` states (solid-to-solid, floor/caster keepout, and drawer/door front access), and `model.html` includes a `Deployed` / `Folded` toggle alongside `panels.csv` and `cad cut` inclusion.

**Before construction** verify top support, rail and post connections, lower supports, racking resistance, wall restraints, loads and stability with drawers extended. The model leaves frame joinery, glue or fixings for backs, drawer boxes and plinths, countersinks and anchorage to the builder. The drawings show closed positions. Analytical tipping estimates and digital clash checks do not certify fit, load capacity, brake hold, safe seating or moving clearances.
