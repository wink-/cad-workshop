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

`cad new wood` writes the starter in inches. Pass `--units mm` to keep the millimetre example values. All internal geometry and STEP/DXF exports stay in millimeters (`25.4 mm/in` at unit boundaries), and `design.toml` supports native `units = "in"` or `units = "mm"`. The origin is the front left floor corner. X points right, Y toward the back and Z up. Width × depth × height describe the closed wood envelope. Include extra room for handles, open drawers, door swings, baseboards, clamps and installation access.

## Parametric `[params]`, Imperial `units = "in"`, and `stock_preset`

- **Parametric `[params]` formulas**: define base measurements in `[params]` (such as `target_table_z = 35.0`, `saw_h = 13.0`, `caster_h = 3.5`) and reference `"=..."` expressions anywhere in `design.toml` (for example `height_in = "=target_table_z - caster_h - saw_h"`). Expressions use a safe AST evaluator supporting `+`, `-`, `*`, `/`, `//`, `%`, `min`, `max`, `abs`, and `round` with topological sorting and cycle detection (never Python `eval()`).
- **Native `units = "in"`**: any `*_in` key (scalar or nested coordinate list) converts automatically to `*_mm` at `25.4 mm/in` during normalization, while explicit `*_mm` entries (such as metric caster plates) remain untouched inside the same file. When `units = "in"` is active, default frame, caster-block, shelf, and drawer clearances switch to exact `1/16"` multiples (`1.5875 mm`, `3.175 mm`, `19.05 mm`). Do not define both `foo_in` and `foo_mm` in the same table.
- **Actual stock thickness presets (`stock_preset`)**: optionally set a top-level `stock_preset` to inject `preset_ply_t`, `preset_drawer_t`, `preset_back_t`, `preset_frame_t`, and `preset_frame_w` (in the project's input units) and supply default sheet/frame thicknesses where omitted:

| `stock_preset` | Label | Sheet / Drawer / Back | Frame |
| --- | --- | --- | --- |
| `us-ply-nominal` | US Nominal Plywood | `3/4` / `1/2` / `1/4 in.` | `2×4` (`38.1 × 88.9 mm`) |
| `us-ply-23-32` | US Big-Box Actual Plywood | `23/32` / `15/32` / `7/32 in.` | `2×4` (`38.1 × 88.9 mm`) |
| `baltic-birch-18` | Baltic Birch Metric Ply | `18` / `12` / `6 mm` | `2×4` (`38.1 × 88.9 mm`) |
| `metric-18` | Metric Sheet & CLS Frame | `18` / `12` / `6 mm` | `40 × 90 mm` |

Verify sheet stock with calipers before cutting; US `"3/4 in."` retail plywood commonly measures `23/32 in.` (`18.26 mm`), so `cad view` and `packet_params` flag nominal `0.75 in.` designs with a stock-preset advisory until calibrated.

The linked example files hold the `--units mm` metric starters. A new inch project uses clean shop-native dimensions with `stock_preset = "baltic-birch-18"` (switch to `"us-ply-23-32"` for retail `23/32"` plywood).

`cad new wood NAME` requires `--family`. Square lumber is allowed when the frame width equals the frame thickness, including dressed 4x4 stock.

| `--family` | New project size | What you get |
| --- | --- | --- |
| [workbench](../examples/wood/workbench.toml) | 144 × 30 × 36 in | Replaceable split top, drawers, open knee space, adjustable shelving and a hinged cabinet |
| [bench](../examples/wood/bench.toml) | 54 × 16 × 18 in | Low open timber frame with sheet seat |
| [table](../examples/wood/table.toml) | 60 × 30 × 30 in | Four legs, front and rear rails, three transverse supports |
| [desk](../examples/wood/desk.toml) | 66 × 28 × 30 in | Left drawer stack and right knee space |
| [kitchen](../examples/wood/kitchen.toml) | 36 × 24 × 36 in | Two doors and a recessed plinth. Add countertop clearance separately. |
| [garage](../examples/wood/garage.toml) | 44 × 24 × 84 in | Tall cabinet with paired doors and four adjustable shelves |
| [workshop](../examples/wood/workshop.toml) | 32 × 24 × 34 in | Four drawers with side-mounted slides |
| [shelves](../examples/wood/shelves.toml) | 32 × 12.5 × 72 in | Open-front bookcase with four adjustable shelves |

## Size the frame

For a workbench, table, bench or desk with a nonstandard frame, replace the entire
`[frame]` table with the top-level setting `frame = "explicit"`. An explicit frame
does not add the family's top screws; list those fasteners in the explicit hardware. Supply all the
stock in `[[extra_boards]]`, `[[extra_panels]]`, and optional `[[drawer_stacks]]`,
including the top. Use a common `role` per assembly group to group the illustrated
plates. Specify the wood envelope in the overall dimensions. No standard bays,
rails, pilot holes or caster blocks are added. Locate individual fittings with
`[[extra_hardware]]`. Optional `[casters]` works on `frame = "explicit"` when
matching `kind = "caster"` stations are supplied in `[[extra_hardware]]` (enabling
3D caster rendering, floor datum lines, folded-wing caster clearance checks, and
static tipping-moment screening).

Use `[[drawer_stacks]]` to declare graduated or equal custom drawer banks in a
single block (`id`, `origin_in`/`origin_mm`, `size_in`/`size_mm`, optional
`face = "y-" | "y+"`, `count`, `front_heights_in`/`drawer_ratios`, `side_inset_in`,
`slide_length_in`, `slide_clearance_in`, `reveal_in`, `box_clearance_top_in`,
`box_clearance_bottom_in`, `front_gap_in`, `slide_piece_left`, `slide_piece_right`,
`include_slides`, `include_handles`). Each stack expands into fronts (`role = "drawer-front"`),
5-panel boxes (`role = "drawer-box"`), slides, and pulls.

An explicit frame can include carts that swing about fixed vertical hinge pins.
Add a `lift-off-hinge` in `[[extra_hardware]]` on a stationary board. Its X and Y
coordinates give the pivot. Specify the caster dimensions for the display and
list the moving stock by ID. For example, with `units = "in"` and matching IDs
already defined in the design, a single cart can use this layout.

```toml
[cart_motion]
labels = ["Straight", "Corner", "Side"]
mounted_height_in = 4
wheel_diameter_in = 3
plate_in = [3, 2.5]

[[cart_motion.swings]]
hinge = "fixed-pin"
direction = -1
pieces = ["cart-top", "cart-rail", "cart-post"]
detached_in = [8, -6]
```

Each swing uses its own pin and stock. Positive direction is counterclockwise
seen from above. Use `1` or `-1` to coordinate multiple carts. Fittings follow
their host pieces. Detached translates the initial positions by the listed X and
Y offsets. This is an inspection view and does not simulate hinge removal.
Use separate designs for vertical cart pivots and folding `[[wings]]`.
The saved pose controls the STEP, checks and cut list. Check hardware clearance,
caster swivel, stops, stability and loads separately.

### Cart interference checks

For a draw latch on the positive X end face, use separate `[[extra_hardware]]`
stations with `kind = "released-toggle-latch"` and `kind = "toggle-latch-keeper"`.
Set each station on its own rail at the centre of the mounting face. In mm the
illustrative body occupies 20 × 32 × 42 and the keeper 14 × 24 × 18 along
X, Y and Z respectively. Both project toward positive X. The bail stays folded
on its own cart throughout the swing. Verify the actual reach, release travel
and fastener locations with the selected latch set.

The motion viewer compares parts on different rigid carts, including the fixed
cart. A shared hinge ID identifies the moving stock and its attached fittings.
The checks ignore joinery within one cart, visual explode offsets, props and
unmodelled hardware. Flush contact is allowed. The numerical threshold is
0.00001 mm and provides no physical allowance.

Stock and individual fitting components use oriented rectangular envelopes and
their vertical spans. The viewer splits the separate solids in a caster mount
or latch before testing, and treats vertical pins as round cylinders. Wheel
envelopes use the full tread width and diameter. Dashed circles show the
possible 360° wheel swing around a centred post. The radius defaults to the
distance to the furthest tread corner. Set an optional `swivel_radius_mm` in
`[cart_motion]` to account for caster trail and brakes. Use the maximum reach
from the swivel axis. The viewer always retains at least the tread envelope.
The swept cylinder extends to the underside of the fixed plate. Pairs of
swivels on the same cart are checked as well. Check fasteners and hinge leaves
separately. Cutouts and curved profiles can leave
empty space inside the rectangular bounds.

Each caster station locates its fixed mounting plate centre. If the swivel
axis sits off centre, add an entry like this to the motion table, replacing
the ID with the actual caster. The X and Y offsets use the saved pose axes.

```toml
[[cart_motion.swivel_offsets]]
caster = "rear-wheel"
offset_mm = [0, -6.35]
```

The collar must fit on the plate. A fixed offset moves the pivot, forks and
wheel together. Include the separate axle trail and brake reach in the
swivel radius. Verify the actual mounting pattern and stock support.

For `field-fit-spacer` hardware, specify `spacer_mm = [width, depth, height]`
or the corresponding `spacer_in` in `[cart_motion]`. Each station locates the
centre of its mounting face on the supporting board's front or rear Y face.
Depth projects outwards. These pads are illustrative fittings in the viewer
and leave the wood STEP and cut list unchanged. Without dimensions the viewer
flags the station as unmodelled.

The panel reports the largest sampled overlap for each pair and interval, using
the largest component result for a compound fitting. A swivel warning is shown
separately when the posed envelopes clear. For clear categories, the viewer
shows the smallest sampled plan gap within 25.4 mm among pairs overlapping in
height. In the two-cart case, run both sequential orders as well as the
synchronised motion. A travel bound triggers finer steps near contact, down
to 0.25° / 32. Intermediate interference and other independent timing remain
possible. Check actual hardware and travel before making parts.

### Standard frame and case settings

The starter uses 18 mm birch plywood over measured 38.1 × 88.9 mm framing. Two 1828.8 × 762 mm panels meet on a support at the center. Each top section fastens independently to both longitudinal rails. The 3606.8 mm rails allow end trimming on 12 ft stock. Every sample panel fits individually on a 2438.4 × 1219.2 mm sheet with 5 mm trim per edge.

Set the top-level `material` and `thickness_mm` for the tops, cases, doors and drawer faces. Under `[frame]`, set the lumber material, narrow `thickness_mm`, wide `width_mm`, perimeter `inset_mm` and elevation of the bottom of each storage support in `lower_rail_z_mm`.

- List one to eight `bays` from left to right. Choose `"drawers"`, `"open"` for an empty span, `"lower-shelf"` for a single board on the two support rails, `"shelves"` for an open-front case or `"doors"` for a hinged case. The storage settings below apply to each bay of its type.
- A `"lower-shelf"` bay leaves the sides and back open. Its shelf uses the top material and thickness. Confirm the span, load and attachment to the rails before cutting.
- Use a `top_sections` count that divides the bay count evenly. Cross rails run under the seams, at both ends and at each bay midpoint. A case sits on front and rear lower rails with 2 mm clearance at each post and 4 mm above.
- To put the knee space on the left of a desk, change its frame to `bays = ["open", "drawers"]`. Recheck the drawer and knee clearance before cutting.

## Configure storage

For freestanding cases, set `[case].fronts` to `"doors"`, `"drawers"` or `"shelves"`. Use `plinth_mm = 0` to stand directly on the floor or specify a plinth height and front recess in `toe_mm`. All cases have full-height sides, a top and bottom between them and a full applied back. Choose the measured `back_mm` and `back_material`.

- **Shelves** — Set `shelves` from 0 to 10. An empty `shelf_bottoms_mm` list distributes them evenly. Otherwise supply one underside elevation per shelf from the **bottom of that case**, in ascending order. Leave room for alternative pin positions. Shelves clear each side by 1 mm. A hinged case sets them back 80 mm for fittings, an open-front case 5 mm.
- **Doors** — Set `doors` to 1 or 2. For a single leaf choose `single_hinge = "left"` or `"right"` as viewed from the front. The starter uses full overlay fronts and 2 mm reveals.
- **Drawers** — Set `drawers` from 1 to 8. Choose box stock via `drawer_material` and `drawer_mm`. Fronts divide the height remaining after reveals. Leave `drawer_ratios = []` for equal heights. For a deeper lower drawer use `drawers = 2` and `drawer_ratios = [2, 1]`. The example keeps at least 60 mm of box side above its floor.

### Mix slide lengths in one drawer stack

Use a single `[hardware]` value such as `slide_length_mm = 500` for equal depths. For different depths, enter one length per drawer **from bottom to top**, in the same order as `drawer_ratios`. Each drawer bay repeats this sequence. For a project with `units = "in"`, the following settings give the upper drawer a box two inches shorter than the two below it.

```toml
[case]
fronts = "drawers"
drawers = 3
drawer_ratios = [2, 2, 1]

[hardware]
slide_length_in = [20, 20, 18]
```

The metric equivalent is `slide_length_mm = [508, 508, 457.2]`. Use only one unit key. Each length must be 150–1000 mm and leave at least 5 mm behind the slide on the case side. The box floor, sides, rear position, pilot holes, rail centers and closed 3D rails follow each length. The generic pilots are 37 mm from the front and 45 mm from the rear of the slide. The slide starts at the front edge of the case side. The overlay and reveal offset the drawer-side drilling datum.

Match each rail ID and `length_mm` in `hardware.csv` to the [shopping list](wood-cutting.md). The viewer shows the closed length. Width and height are illustrative. Check actual slide travel, manufacturer dimensions and load limits separately.

Older single-length projects still validate. Their saved previews can show rails capped at 380 mm. Run `cad build NAME`, `cad validate NAME`, `cad cut NAME` and `cad cut NAME --check` to generate and check the corrected revision. Recreate any static shop packet with `cad view NAME --write`. The new `hardware.csv` includes a trailing `length_mm` column when the project has generated drawer slides. A blank cell means the fitting has no specified length.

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
- **Folding wings & bracket backing** — Add `[[wings]]` (`id`, `material`, `size_mm`, `hinge_edge`, `hinge_origin_mm`, optional `fold_deg`, `bracket_clearance_mm`, cleats, bracket hardware, plus optional `bracket_positions_mm` / `bracket_positions_in` and `bracket_arm_height_mm` / `bracket_arm_height_in`). `cad validate` checks clashes in both `deployed` and `folded` states (solid-to-solid, floor/caster keepout, and drawer/door front access), probes 9 vertical points inward from the hinge plane via `BRepClass3d_SolidClassifier` when `bracket_arm_height_mm` is set to confirm continuous solid wood backing behind every bracket (`verified_wing_brackets`), and `model.html` includes a `Deployed` / `Folded` toggle alongside `panels.csv` and `cad cut` inclusion.
- **Tool keep-out envelopes (`[[keepouts]]`)** — Reserve space for mounted equipment, rip-fence travel, and dust-port bends with `[[keepouts]]` (`id`, `origin_mm`/`origin_in`, `size_mm`/`size_in` or `arsenal_ref`, optional `label`, and `mode = "both" | "deployed" | "folded"`). `cad validate` checks every deployed and folded wood solid against matching keep-outs (`keepout_clashes`); `model.html` renders them as translucent blended boxes (with recognizable saw tabletop/blade/fence silhouettes on saw keep-outs) under a **Keep-outs on/off** toggle; and `review.svg` / `assembly.html` overlay them as dashed amber outlines.
- **Horizontal flip-top sweeps (`[[flip_tops]]`)** — Define rotating tool platforms (`id`, `pieces`, optional `keepouts`, `axis = "x" | "y"`, `pivot_in`/`pivot_mm`, `sweep_deg = 180`). `cad validate` samples `15°` increments across the full sweep (always including exact `sweep_deg`) against all stationary wood solids and the floor (`flip_top_clashes = 0`), and `model.html` adds a **Flipped** pose tab.
- **Edge routing (`[[edge_profiles]]`)** — Apply real B-Rep `"roundover"` (fillet), `"chamfer"`, or `"rabbet"` profiles (`id`, `piece`, `kind`, `size_in`/`radius_in`, optional `face`, `edges = "all" | ["front", "left", ...]`, `depth_in`). `roundover`/`chamfer` fillet or chamfer the actual `model.step` edges; `rabbet` also emits rectangular cuts on `operations.csv` and `machining.dxf`.
- **Pocket-hole joinery (`[[pocket_holes]]`)** — Declare angled jig entry pockets (`id`, `piece`, `face`, `edge`, optional `offsets_in` or `count`, `setback_in`, `screw_kind`, `unit_cost`). Each pocket emits a real Ø `3/8"` (`9.525 mm`) B-Rep bore on `operations.csv`/`machining.dxf` and an auto-sized pocket screw (`pocket-screw-1`, `pocket-screw-1-1-4`, or `pocket-screw-2-1-2`) on `hardware.csv`/`shopping.csv`.
- **3D viewer hardware & gap ruler** — `model.html` renders `caster`, `folding-bracket`, `latch`, `handle`, `slide*` (including `slide-28in*`), `bearing`, `t-track`, `router-insert-plate`, `hinge`, `switch`, and `bolt` hardware primitives (`role = "hardware"`, toggleable with **Hardware on/off**, leaving `model.step` wood-only) alongside a click-two-parts **Measure** gap ruler reporting `ΔX`, `ΔY`, `ΔZ`, center-to-center distance, and Top `ΔZ`.

**Before construction** verify top support, rail and post connections, lower supports, racking resistance, wall restraints, loads and stability with drawers extended. The model leaves frame joinery, glue or fixings for backs, drawer boxes and plinths, countersinks and anchorage to the builder. The drawings show closed positions. Analytical tipping estimates and digital clash checks do not certify fit, load capacity, brake hold, safe seating or moving clearances.
