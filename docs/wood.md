# Woodworking and cabinetry

For a custom arrangement of boards, start with [wood code mode](wood-program.md). The [display stand walkthrough](wood-program.md#preview-and-save-one-project-without-studio) covers checking a layout, previewing the actual stock plan and saving a reviewed project from the command line.

### Straight screw joints

Use a separate `[[screw_joints]]` table for each pair of touching pieces. The following example assumes a 19 mm cap sitting flush on a rail. Both points must land within the receiving rail.

```toml
[[screw_joints]]
id = "cap-to-rail"
piece = "cap"
receiver = "rail"
face = "z+"
diameter_mm = 5
gauge = 8
length_mm = 35
points_mm = [[30, 12], [180, 12]]
pilot_mm = [3, 15]
```

The entry face belongs to the first piece. Measure point coordinates from its minimum corner along the two remaining axes in XYZ order. The clearance hole passes through this piece. The optional pilot pair specifies diameter and depth in the receiver, starting at the contact face. Use the corresponding `_in` fields for an inch master. Add a `unit_cost` for pricing. Omitted prices contribute zero to the estimate.

Workshop checks stock contact, nominal penetration, point placement and intersections with scheduled cuts and other straight screw paths. For generated pocket screws, review uses the declared edge and a mid-thickness exit assumption. Manually placed pocket hardware without a matching pattern still uses an estimated exit. Confirm jig angles, head recesses, actual screw engagement, pilot sizes, grain movement and load requirements separately. The drawing and the motion guide cannot establish joint strength.

Add `counterbore_mm = [12, 4]` to the example joint for a 12 mm diameter recess 4 mm deep at each existing point. Both diameters share the same entry face and zero. The clearance depth still spans the whole piece. Screw reach starts at the seat, so this example leaves 15 mm of the cap under the head and gives 20 mm of nominal penetration. Confirm the actual head and tip geometry and the receiver thickness. The STEP check probes the ring around the clearance hole and the floor below it.

### Pulls and slide patterns

These examples refer to existing hardware and stock IDs. The pull center must lie on the front Y− face and the backing must touch the opposite face. Use `axis = "x"` for horizontal or `"z"` for vertical. Spacing is center to center. Use the matching `_in` keys on inch projects.

```toml
[[pull_mounts]]
handle = "bar"
backing = "inner"
axis = "x"
spacing_mm = 96
diameter_mm = 5
length_mm = 44

[[pending_slides]]
slide = "runner"
support = "side"
```

A pull mount adds two through holes to each layer and two unpriced bolts to the backing. Check the hardware template and thread engagement separately. Only the post centers in the viewer come from the specified spacing. The bar shape is illustrative.

Each pending slide links its moving piece and fixed support for review. Cleat attachment holes are separate from slide mounting holes. Obtain the hole locations for both members, pilot diameters and depths before drilling. The pending entry creates no machining or screws.

### Rough cuts before final sizing

Wood projects can reserve extra length on specific square-ended boards. Set the full rough length in millimeters in the project's `src/cutting.toml`, using the exact board ID.

```toml
[rough_lengths_mm]
cap = 933.45
```

The planner marks the longer blank on the stock. The CAD solid and the finished length in `shop.csv` stay unchanged. Example use cases include glue-ups and end trimming. The rough length must cover the finished board. Kerf and stock-end trim are separate. A Codex wood packet can pick up a printed “rough cut” next to a matching finished length. Check each allowance before using the layout.

Run `./cad example wood` to generate a portable portfolio with 12 projects. On Windows use `.\cad.cmd` in place of `./cad`. Open the printed index locally. Each card links to editable inputs, a 3D model, illustrated assembly instructions, purchase quantities, cut maps and labels. The workbench and four joint examples include full-size paper patterns. Generating the portfolio leaves your projects untouched.

| Start here | What you can change |
| --- | --- |
| [Furniture and storage](furniture.md) | Kitchen, garage and workshop cabinets, shelving, tables, a desk, a bench and the garage workbench. Set measured stock, dimensions, bay contents and fittings. |
| [Wood code mode](wood-program.md) | Compose individual boards, panels and moving drawers in Python or JSON. Compare counts to a cut list before drafting. |
| [Joinery](joinery.md) | Adjust the clearances and mating dimensions in a two-piece dado, rabbet, dowel or mortise-and-tenon sample. |
| [Stock and budget](wood-cutting.md) | Enter sheet sizes, available board lengths, prices, trim and kerf. Review quantities, offcuts and costs. |
| [Paper templates](templates.md) | Select a stock piece and face, paper size and tile layout. Check scale and alignment before transfer. |

## Make a 12 ft garage workbench

Choose a new project name. These commands use the [starter](../examples/wood/workbench.toml) with two drawers, open knee space, adjustable shelves, a two-door cabinet and two removable plywood top panels. Edit `projects/garage-bench/design.toml` before building to use your actual measurements. Record the design assumptions in `brief.md`.

```bash
./cad new wood garage-bench --family workbench
./cad build garage-bench
./cad validate garage-bench
./cad review garage-bench
./cad cut garage-bench
./cad cut garage-bench --check
./cad view garage-bench
./cad templates garage-bench --piece bay-01-left --paper letter
./cad dashboard garage-bench --portable
```

The `./cad view` command launches a loopback HTML shop packet (`--port`, `--no-open`, or `--write` for a static directory) for live browser inspection. The last command prints a local index that includes the selected project and its checked exports. Keep it private unless you intend to share that design. After a design edit, repeat from the build step (or use the live **Measurements** drawer in `cad view`). Use `cad compare garage-bench` to inspect two revisions. The older [cabinet](cabinet.md) workflow remains available for existing projects.

## Viewable HTML shop packet (`cad view`)

Run `./cad view NAME` (or `.\cad.cmd view NAME` on Windows) to inspect a checked wood build in any desktop or in-app browser without hunting through dated `out/` folders:

- **Workspace and auto-reload**. Wood packets include **Overview**, **Build Along**, **3D Model**, **Assembly Guide**, **Cut Plan & Shopping**, and **Schedules & Exports** when a cut plan exists. The live viewer polls `GET /api/revision` for changes to the build, cut plan or brief.
- **Imperial / Metric toggle (default Imperial)**: formats lengths in `1/16"` tape-measure fractions (`in`, `ft`, `ft²`, `lbf`) or millimetres (`mm`, `m`, `m²`, `kgf`) consistently across inline `review.svg`, `model.html`, `assembly.html`, `cutting.html`, `labels.html`, and CSV schedule tables.
- **Measurements → Save & Rebuild** lets you edit scalar `[params]` values (including `13-3/16` or `23/32`) or switch `stock_preset` in the live view of the latest revision. The server checks `Host`, `Origin` and a per-session CSRF token. It stages the build, checks the applicable cut plan and verifies design requirements before replacing `design.toml`. A failed check leaves the saved design and published revisions intact.
- **Unified Print Shop Packet (`/shop-packet.html`)**: opens a single consolidated print view combining Overview metrics, `brief.md`, inline `review.svg`, Shopping List, Cut Plan maps, and Assembly Plates with `@media print` page breaks (also emitted alongside static files by `cad view NAME --write`).
- **Shop-floor checklists**: Shopping List, Schedule tables, `assembly.html`, and `cutting.html` include interactive checkboxes persisted in `localStorage` for shop tablet/browser tracking (hidden automatically when printing).
- **Web Studio Shop Packet tab**: The same `review.svg`, sortable/filterable Cut List, Panels, Hardware & Bores, Keep-outs, Imperial/Metric toggle, checklists, print view, and allowlisted HTML downloads are also integrated directly into Web Studio's **Shop Packet** tab (`./cad start` or `.\cad.cmd start`).

### Build Along

Open **3D workbench** in desktop Studio or the offline packet. Drag to orbit, scroll to zoom, and select a piece on the gridded mat. The selected piece turns teal and opens its own dimensions, operations, template and questions. The mat shows the finished CAD pieces laid out for identification. Use **Board layouts** for the actual stock allocation.

**Play build** follows the guide from the selected operation, including recorded cuts, round face operations and dry fitting. Use **Stop build** to pause the tour. Select **1×**, **2×** or **4×** to change playback speed. **Play steps** keeps the shorter overview available. Playback never confirms a checklist item.

Cuts and hole locations open as measured diagrams by default. The tour steps through each pass and location without running a 3D tool scene. Dry fitting still uses the assembly view. Turn on **Animate cuts & drilling** for tool playback. The browser remembers this choice for the current guide revision. During animation, **Diagram** shows the measured view and **3D view** returns to the same point.

The workbench uses the browser's WebGL 2 renderer and a local copy of Three.js. The linear and sheet layouts supply the stock splits, and the face schedule supplies bore locations and depths. The bench, representative tools, wood grain, chips, motion timing and camera are illustrations. The scene does not calculate feeds, clamping, blade clearance, bit angles or machine safety. Pocket holes show a locator only. The live `cad view` server and browsers without WebGL 2 retain the measured diagrams and technical viewer.

Select a piece in Studio or the offline packet. **Cut blank**, **Drill** (or **Locate jig**) and **Fit piece** follow that piece. Choose a pass or location from the menu. For animated steps, use the motion slider to review one pass or let playback advance through the remaining passes for the piece. With reduced motion enabled, press **Play motion** to start. **Show drawing** pauses the motion. Switching units preserves its position.

- **Cut blank** follows the verified planner's splits for the selected stock slot. The upper diagram shows the whole board or sheet. The lower strip enlarges one pass and shows its start and end along the labeled axis. A strip at the stock boundary can be narrower than the configured kerf. The blade symbol and speed are illustrative. A blank with no recorded kerf strip has no cut animation. Verify trim, support and tool setup separately.
- **Drill** pairs the outside face with a section through a straight bore. The bit advances to the scheduled depth and retracts. **Locate jig** only shows the pocket-hole reference. The schedule omits the jig angle. Grooves, notches and edge profiles remain references.
- **Fit piece** moves the selected mesh and its fittings into their assembled coordinates. The guide checks the swept blank extents against earlier blanks in six axis directions. If every direction overlaps, it shows the final placement and flags a manual check. The screen omits joint relief, hardware interference, tool access and physical fit.

Under **Face operations**, choose a numbered row or a mark on the outside-face drawing. The viewer isolates the part, turns to the named face and highlights the matching position. **Play locations** steps through the recorded operations. The order follows the schedule and does not establish a machining sequence. The amber marker identifies a reference point or the center of a rectangular feature. Rectangular coordinates in the list locate its minimum corner. Pocket-hole marks are jig references. Check the actual jig, cutter, angle, depth and clearances before machining.

Under **Tools**, **Full-size template** downloads a [1:1 paper template for the selected piece](templates.md#print-one-piece-from-studio). Open **How to print and transfer** to see which pages belong to each machined face and where to place the zero corner. Print at 100%, measure both 100 mm bars and join only matching tiles. The combined PDF has its own page numbers. Individual files are included when the combined set fits the packet and the separate templates total at most 64 pages. Larger sets show a local command for the selected piece.

Select a piece and choose **Mark stock** to return to its Make step. This view needs a checked cut plan. Choose a blank edge or **Play marks** to follow the tape and pencil on the stock. Drag to rotate the view. Select another slot to follow that piece. **Animate tools** starts off when your system requests reduced motion. **Show drawing** pauses playback and shows the same edge from above. **Hide drawing** returns to the same position. Use **Resume marks** to continue.

Read the edge distances from the original stock datum. The plan already includes spacing for kerf and trim, and sheet dimensions follow the placed rotation. The pencil traces the blank boundary. These marks do not specify blade paths, cutting order, machining or safe tool setup. Playback leaves the checkboxes for you to confirm.

**Show drawing** switches the current operation to its checked stock allocation. Sheet coordinates start at the untrimmed top left, with X right and Y down. Boards start at the untrimmed left end. Check the slot, rotation, trim, kerf and material before transferring marks. The arrows identify coordinate directions only. **Hide drawing** restores the 3D view. Use the stage selector to jump between grouped operations.

Hover or focus a grouped cut-list row in **Board layouts** to highlight the corresponding blanks. **3D blanks** shows scheduled sizes before machining, with space between stock rows. **Buy** links tools, hardware and purchased stock to the pieces using them. The STEP download in Studio uses the checked assembly.

Open **Shop Packet** in Studio, or choose **Build Along** in `cad view NAME` or the offline index. Select a part in the 3D scene, on a board strip, or under **Pieces**. Each piece has a **Make** step with stock, tool and face details, and an **Assemble** step with fitting counts, reference stations and dry-fit checks. The coordinates use the assembly axes in the overview. Machining coordinates start at the piece minimum. **Fitting locations** marks stations in amber. Verify hole patterns with the actual fittings.

Use **Play steps**, **Pause steps**, **Previous**, **Next** or the timeline to review the suggested sequence. **By step** isolates each blank during preparation and shows the pieces already placed during assembly. The motion illustrates placement and does not verify a collision-free path. The guide defers drawer sizing until the surrounding frame can be measured. Check the actual sequence, support, joint access and clamping before assembly.

- In **Buy**, choose the build count and enter the number of individual units in each hardware pack. **Copy shopping list** and **Save shopping list** include rounded pack counts, supplies and tools. Costs use scheduled unit rates before pack rounding. Repeating a build repeats its checked stock allocations. It does not optimize across copies. The original cost tables and stock maps remain per build.
- **Board layouts** shows each board in slot order with cut lengths, kerf, end trim and offcut. Select a segment or the label beneath it for the specific piece. **Print build guide** includes purchases, a grouped cut list, board layouts and the individual assembly checks. Use the full shop packet for detailed maps, coordinates and assembly plates.
- **Working on** selects the copy whose progress you are marking. The current step, checks and pack choices stay in this browser for the selected project, build and cut job. Chat is in memory, with a separate thread per part. Offline questions cover size, cuts, tools, machining, assembly and fittings. In Studio, choose a provider and review the request to discuss the selected piece. Selecting a piece never sends a request.
- The **Templates** download contains [checked compact patterns](templates.md) when the job has scheduled machining and fits within 24 pages. For larger sets, use the individual part command or run `cad templates NAME --compact --all` after checking the page count.

### When a packet is blocked

Wood packets check the selected build against `intent.json` when present. A build can be viewed before its first cut plan. Once a plan exists, the newest job must match the build, current stock settings and saved command-line overrides. A damaged or stale job blocks the packet even if an older job still looks valid.

The live viewer rechecks each request and checks again when you use its print buttons. Open tabs poll every two seconds. A failed check hides the packet and blocks new static exports. Correct the design against the approved requirements, rebuild and validate if needed, then rerun `cad cut NAME` and `cad cut NAME --check`. Reissue any offline copies with `cad view NAME --write`. An earlier offline copy cannot detect later edits.

## Read the job

A new workbench is **144 × 30 × 36 in** in the closed position. Editable lengths in `design.toml` use inches. Use `./cad new wood NAME --units mm` to keep millimetres. Internal geometry and STEP/DXF exports stay in millimetres. The origin is the lower front left, with X increasing to the right, Y to the back and Z upward. Keep the same part ID from the stock label through assembly.

1. Open **review.svg** (or view it inline in `cad view`) to check overall spans, optional `FLOOR` datum lines, core-frame sub-dimensions on winged designs, and **KEY CLEARANCES**. Rotate **model.html**, toggle **Hardware on/off** (3D casters, L-shaped brackets, latches, pulls, `slide*` rails, flange bearings, T-tracks, router insert plates, butt hinges, switches, bolts), **Keep-outs on/off** (translucent clearance envelopes plus saw silhouettes), or **Deployed / Folded / Flipped** pose tabs on winged and `[[flip_tops]]` designs, and use **Measure** to click any two parts for live part-to-part clearances alongside explode and cutaway controls. Read **assembly.html** (interactive vector plates with **Identical cuts** chips, **Fasteners & Joinery** callouts including pocket holes and edge routing, and step/part checklists) or **assembly.pdf** (which renders native Imperial `1/16"` and exact `1/32"` fractions when `units = "in"`, viewport-clipped exploded views, and dedicated 5-part `drawer-XX box` plates). Small holes are enlarged for visibility. Use the operation schedule for machining.
2. Check **model.step** against **panels.csv** and **cut-list.csv**. The starter has 33 sheet parts and 27 pieces of lumber. Each STEP solid includes its planned material removals, including real `[[edge_profiles]]` (`roundover` fillets, `chamfer`, and `rabbet`) and `[[pocket_holes]]` Ø `3/8"` entry bores. On `frame = "explicit"` builds (supported on `workbench`, `bench`, `desk`, `table`, `workshop`, and `garage` families, with envelopes down to `25 mm` / `~1"` for compact shop fixtures and single-edge `45°` bevel chamfers up to `0.96 × thickness` for French cleats), the build reopens STEP and checks names, placement, volume, cut centers, keep-out intersections (`keepout_clashes`), 180° `[[flip_tops]]` kinematic sweeps (`flip_top_clashes`), and solid wood backing along explicit wing bracket arms. Custom `frame = "explicit"` builds also support declarative `[[drawer_stacks]]` and `[casters]` mobility/tipping screening (paired with `kind = "caster"` hardware stations). **hardware.csv** locates 52 individual fittings and fasteners in assembly coordinates (plus auto-sized pocket screws when `[[pocket_holes]]` are used). The parts shown in STEP are wood; 3D hardware primitives in `model.html` are viewer-only. Check moving clearances and supplier drilling patterns separately.
3. Cross-check **operations.csv** with **machining.dxf**. The starter has 136 operations across 74 stock views, including plain faces. DXF layers separate stock, bores, pockets, labels and schedules. Coordinates U and V increase from the stock minimum on the two axes remaining after dropping the face normal. For an X face this means Y and Z. Use the center for bores and the low corner for pockets. Depth always goes into the piece.
4. Use **templates.pdf** with the printed side toward you. Paper patterns reverse U on X−, Y+ and Z− faces so they can be placed directly on the designated surface. Check the datum, print a test tile at 100%, measure both 100 mm bars and align the 12 mm overlaps before transferring marks.
5. Start with **cutting.html** and **shopping.csv**. At the example rates, nine 4 × 8 ft sheets cost USD 683.00, eight boards cost USD 55.04 and hardware costs USD 71.68. The USD 809.72 total excludes labor, tax, delivery and unscheduled supplies. An inch project uses a `1/8"` kerf, `1/4"` trim, and 8 ft, 10 ft and 12 ft board lengths. Confirm stock, supplier prices and currency before budgeting. The planner searches practical layouts and makes no guarantee of global optimality.
6. Read **checks.json** inside each dated output folder. Validation compares current inputs, output hashes, regenerated schedules and reopened CAD or paper files. Use `cad cut NAME --check` for the separate cut plan. Regenerate the guides for a new revision.

## Before fabrication

Use scrap to check actual material thickness, joinery, pilot holes and hardware fit. The four joint families are adjustable test assemblies. A furniture preset still needs suitable connections for its frame, backs, drawer boxes and supports. Confirm fasteners, anchorage, bracing, load limits, stability, drawer travel and door swing for the installation. The drawings and cut maps have no machine instructions.

## Finishes (`[appearance]`) and 3D tote props

For mixed materials, set an individual finish by exact species name or expanded part ID. Each more specific field overrides the corresponding general value. The material schedule remains the source of the wood species.

```toml
[appearance.materials.ash]
color = "#282c2f"
finish = "stained"
sheen = "matte"

[appearance.materials.oak]
color = "#d6b576"
finish = "clear-coat"
sheen = "satin"

[appearance.parts.front-01]
sheen = "matte"
```

The assembly guide, review drawing, local model, STEP and 3D previews use the resolved part colors. The GLB export converts display colors to linear factors and maps sheen to roughness. Colors are illustrative. Check the real finish on an offcut.

Wood designs accept an optional `[appearance]` table in `design.toml` (`frame_color`, `panel_color`, `accent_color`, `finish`, `sheen`) using named presets (`natural-birch`, `warm-oak`, `walnut`, `pine`, `white`, `off-white`, `light-gray`, `charcoal`, `matte-black`, `blue`, `slate-blue`, `navy`, `cobalt-blue`, `teal`, `sage-green`, `forest-green`, `terracotta`, `red`, `yellow`) or `#RRGGBB` hex colors, with `finish` in `natural`, `painted-matte`, `painted-satin`, `stained`, or `clear-coat`. Keep-outs whose ID or label references `tote`, `bin`, or `crate` (including `27-gal`, `17-gal`, and `12-gal` storage totes) render inside their `[[keepouts]]` bounds as solid-shaded black-body / yellow-lid props in the 3D Studio viewer while remaining toggleable via **Keep-outs** / **Props**.

## Woodshop DFM checks

`cad review` and `cad cut` (plus the `cad view` Overview findings banner) emit advisory manufacturability warnings alongside geometric checks:

- `NARROW_POCKET_HOLE_PAIR` (`cad review`): flags two or more pocket holes on a `<= 2"` (`51 mm`) face, `< 22 mm` hole spacing, or `< 11 mm` edge margin (use one centered screw per end on `1×2` stock).
- `UNFASTENED_WOOD_PART` (`cad review`): flags `frame = "explicit"` parts with no modeled pocket holes, bores, or structural fasteners (accounting for mating pocket screws, capture joinery in grooves/dados/rabbets/mortises, and same-role edge-/face-glued sub-assemblies).
- `DOUBLE_FRONT_HANDLE_BOLT` (`cad review`): flags a drawer pull/knob mounted through a false front backed by a drawer-box sub-front (`>= 30 mm` combined thickness) when no longer machine bolt (`#8-32 × 1-3/4"` / `45 mm`) is scheduled.
- `SCREW_ON_GLUE_SEAM` (`cad review`): flags pocket screws (projected to mid-thickness exit plane on stock `<= 51 mm` thick) landing within `3.0 mm` of a glue seam between adjacent same-role solid pieces (`top`, `shelf`, `leg`, `panel`, `door`, `case-side`, `case-back`, `divider`); switch to solid stock or shift pocket holes at least `6 mm` (`1/4"`) off the seam.
- `POCKET_SCREW_TIP_COLLISION` (`cad review`): flags orthogonal pocket-screw pairs from different owners entering a shared receiving piece whose exact 3D segment distance is `<= 6.0 mm` (`1/4"`) assuming `19.05 mm` (`~3/4"`) penetration from the mid-thickness exit plane; stagger screw heights by at least `13 mm` (`1/2"`).
- `TRAPPED_CROSS_GRAIN_PANEL` (`cad review`): flags solid-wood `shelf`/`top` boards (single or glued-up groups) with `>= 200 mm` cross-grain span notched around rigid corner `leg` pieces on both cross-grain sides with `< 1.5 mm` (`1/16"`) total expansion slack (accounting for any intentional positive inter-board gap); widen corner notches to `1.5–3.0 mm` (`1/16–1/8"`) total clearance or leave seams unglued.
- `LOW_YIELD_ORPHAN_STOCK` (`cad cut`): flags a unique board width bought as one blank feeding `<= 2` pieces at `< 55%` yield so you can consolidate onto shared board widths.
- `TIGHT_BOARD_END_MARGIN` (`cad cut`): flags linear boards with `< 1"` (`25.4 mm`) total end slack (`trim + offcut`); raise `trim_in = 0.5` in `src/cutting.toml` or step up a length to allow for end-checks and short retail boards.

When planning linear lumber, `cad cut` automatically runs same-SKU board slack balancing (`_balance_board_slack` in `packing.boards()`): across groups with two or more boards, it iteratively moves single pieces between boards of the same stock group whenever doing so lifts the pair's minimum offcut margin by at least `3.175 mm` (`1/8"`) without increasing any board's purchased length or total board count.
