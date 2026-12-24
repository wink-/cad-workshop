# Buy and lay out stock for a wood project

A single woodworking job can include lumber, sheet goods and hardware. Start from the editable `design.toml` in your project. For a wood project named `workbench`, run the following from the workshop root. On Windows, substitute `.\cad.cmd` for `./cad`.

```sh
./cad build workbench --json
./cad validate workbench --json
./cad cut workbench --json
./cad cut workbench --check --json
```

Open **cutting.html** in the returned `projects/workbench/out/cutting-…Z/` folder (or view it inside `cad view workbench`). The purchase table links each board or sheet number to its layout. Open **labels.html** to print one sticker per workpiece. Both pages work offline and include standalone **Units: Imperial (in)** / **Metric (mm)** switching synced via `localStorage` (`cad_workshop_units`) and `cad-units` messages, formatting cuts in `1/16"` tape-measure fractions (`in`, `ft`, `ft²`) while keeping underlying CSV schedules in exact millimetres.

## Follow the plan's stock lengths

Studio saves purchase restrictions in the explicit frame's `design.toml`. For example, an inch design with `board_lengths_in = [96]` only allows eight-foot lumber. A metric design uses `board_lengths_mm`. Section limits go in `[[board_rules]]` with `section_in = [1.5, 3.5]` and `lengths_in = [96]`, or their metric equivalents. Enter the actual cross section in either order. Each section's list must fit within the global list when both are set.

Plan limits take precedence over the sample sizes. If the local `src/cutting.toml` also lists available lengths, the planner uses only lengths common to both lists. If these conflict or a cut cannot fit with the selected trim, check the supply and allowances. The planner cannot silently substitute a longer board. Confirm each row in `stock.csv` and the quantities in `shopping.csv`. A screw joint whose count is unknown stays in the assembly guide and has no purchase quantity.

## Why the units stay separate

The planner reserves the full square-ended length of each board blank and the full rectangle of each panel. Holes, housings and other later operations do not reduce purchasing quantities. Lumber groups use material and actual section. Panel groups use material and thickness. A board-only or sheet-only design uses the same workflow.

| Example from a new inch workbench | Quantity purchased | Example USD |
| --- | --- | ---: |
| 38.1 × 88.9 mm SPF lumber | Five 10 ft and three 12 ft boards | 55.04 |
| 18 mm birch plywood | Seven sheets | 588.00 |
| 6 mm hardboard | One sheet | 25.00 |
| 12 mm maple plywood | One sheet | 70.00 |
| Hardware | 52 individual fittings and fasteners | 71.68 |
| **Total** | **60 wood pieces plus hardware** | **809.72** |

These are illustrative rates for a new inch workbench. Inch projects use a `1/8"` kerf, `1/4"` trim, and 8 ft, 10 ft and 12 ft boards. A millimetre project (such as `--units mm` or [examples/wood/workbench.toml](../examples/wood/workbench.toml)) keeps the [wood stock defaults](../examples/cutting/wood.toml) and uses three 10 ft and four 14 ft boards (seven boards total). The budget excludes delivery, tax, labour and supplies outside the schedules. It gives no credit for unused stock. For a small joinery test, check existing scraps before buying full sheets or lengths.

## Enter actual stock and prices

1. Copy [wood.toml](../examples/cutting/wood.toml) to `projects/NAME/src/cutting.toml` and edit that private file. Set available lengths, sheet size along and across the grain, and the per-edge or per-end trim. Metric designs default to `2438.4 × 1219.2 mm` (`4 × 8 ft`) sheets, boards of `8, 10, 12 or 14 ft`, `5 mm` trim, and `3.2 mm` kerf; wood designs with `units = "in"` automatically default to exact Imperial allowances (`1/8"` / `3.175 mm` kerf, `1/4"` / `6.35 mm` trim, `4 × 8 ft` sheets, and `8, 10, 12 ft` lumber) and accept native `kerf_in`, `trim_in`, `board_trim_in`, `sheet_trim_in`, `sheet_size_in`, `sheet_sizes_in`, and `board_lengths_in` keys (converted at `25.4 mm/in`; do not specify both `_in` and `_mm` for the same setting). Use `sheet_trim_in = 0.0` with `board_trim_in = 0.25` when keeping factory plywood edges while still budgeting square-up end trim on framing lumber. To reduce waste on small panels (such as backs or drawer boxes), optionally set `sheet_sizes_mm` (or `sheet_sizes_in`, for example `[[96, 48], [48, 48], [48, 24]]`); partial sheets are prorated by area relative to `sheet_size_mm` and itemized by size in `shopping.csv`. For a one-time allowance use `./cad cut NAME --kerf-mm 3 --trim-mm 8`.
2. Enter local stock prices using the exact group names shown in the JSON report. In `[prices]`, lumber rates are per **metre** and sheet rates are per **full sheet**. A local file replaces the whole example price table. Missing groups use `board_per_m3` or `sheet_each`. The purchase table flags fallback rates. Omitted top-level settings retain the example defaults.
3. Set hardware costs in the wood design. A hardware row represents one item at the unit price in the checked `hardware.csv` schedule. Fittings are grouped by kind and price. Match the stock currency to the design currency when hardware is present. The planner performs no currency conversion.
4. Rebuild and validate after changing a design or hardware rate. Repeat `cad cut` after any change to the build or stock settings. The `--check` command uses the latest checked build, current stock settings and the plan's recorded allowance overrides to reproduce every output. A changed purchase list, old source or mismatch fails the check.

## Use the shop packet

- **shopping.csv** lists the quantity, unit cost, extended cost, currency, rate source and IDs covered by each line. The unit cost of a purchased board includes its complete length. Board or sheet amounts round to cents individually. Hardware amounts round after multiplying the count by the unit price for each line.
- **Drawer slides** are counted per side. Generated slide rows use `x_mm` for purchase length, with a separate line per length and price. For example, [a 20, 20, 18 inch stack](furniture.md#mix-slide-lengths-in-one-drawer-stack) needs four 508 mm rails and two 457.2 mm rails. The example `[prices].slide` rate applies to every size. Check prices and pack sizes with the supplier. Catalog plans match each length and side clearance separately and flag missing exact matches.
- **shop.csv** lists each piece by stock number and slot. Read X from the original left edge and Y down from the original top edge, in millimetres. The listed offsets already include trim and kerf. Sheet grain runs along X. A blue panel turns 90° from its labelled dimensions. Turning a panel with grain along its height is mandatory. The `rotate` option controls ungrained panels.
- **stock.csv** reconciles each board in metres and each sheet in square metres. Gross purchase equals scheduled use plus trim, kerf and offcuts. Hatching shows remnants listed in **offcuts.csv**, including small scraps. Inspect them before reuse.
- **settings.json** records the effective stock settings. **checks.json** records source and output hashes, separate `boards` and `sheets` balances, `hardware_count`, `costs` by category and the combined `estimated_cost`. Each utilization percentage applies only to its own unit. A category with no stock has null utilization.
- **cutting.html & labels.html**: toggle between **Imperial (`1/16"` fractions, `ft`, `ft²`)** and **Metric (`mm`, `m`, `m²`)** directly inside standalone cut maps or part sticker sheets, and check off cut slots in `cutting.html` as you work (`localStorage` per revision, hidden on print). Note `90° · ` grain-rotation markers stay cleanly formatted when switching units.

The planner searches combinations of lumber cuts for manageable groups, preferring less purchased length, then fewer boards and a larger intact offcut. Large groups use a bounded best-fit search. Sheet layouts try several part orders, grain-compatible orientations and straight cuts across free rectangles. The result can depend on the available lengths and does not guarantee the lowest possible cost. Verify stock quality, actual dimensions, grain, blade, clamping, fittings, tolerances and assembly details before fabrication. These are reference layouts. They do not operate tools.

For cabinet-only or architectural building projects, see [stock planning](cutting.md).

## Combine multiple wood projects onto shared stock

When building a matched suite of wood projects (for example, a wall system plus mounted tool holders), pass `--with` to nest all checked revisions together onto shared sheets and boards instead of rounding each project up separately:

```sh
./cad cut wall --with holder-01 holder-02 --exclude-material osb-7-16 --json
```

- All listed projects must be checked `wood` revisions sharing the same currency; stock settings (`kerf`, `trim`, sheet/board sizes, prices) come from the first project's `src/cutting.toml`.
- Each design keeps its purchase limits. Identical material and section can share boards of a length allowed by both projects. If the lists do not overlap, the planner buys separate lengths. An explicit supplier list in the first project's settings still applies across the whole order. Excluded materials do not constrain purchases.
- Piece and hardware IDs are prefixed as `{project}/{id}` across `cutting.html`, `labels.html`, `shop.csv`, and `shopping.csv` so cut stickers never collide.
- Repeat `--exclude-material MATERIAL` (case-insensitive) to omit reference-only layers (such as existing wall sheathing) from purchasing totals; hardware bound exclusively to excluded pieces is omitted automatically.
- `checks.json` records `combined_projects` provenance, `excluded_materials`, `excluded_panels`, and `excluded_boards`. Pass `--output DIR` to choose a custom destination; otherwise output is written under the first project's `out/cutting-combined-…Z/`.
