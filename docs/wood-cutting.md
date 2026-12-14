# Buy and lay out stock for a wood project

A single woodworking job can include lumber, sheet goods and hardware. Start from the editable `design.toml` in your project. For a wood project named `workbench`, run the following from the workshop root. On Windows, substitute `.\cad.cmd` for `./cad`.

```sh
./cad build workbench --json
./cad validate workbench --json
./cad cut workbench --json
./cad cut workbench --check --json
```

Open **cutting.html** in the returned `projects/workbench/out/cutting-…Z/` folder. The purchase table links each board or sheet number to its layout. Open **labels.html** to print one label per workpiece. Both pages work offline.

## Why the units stay separate

The planner reserves the full square-ended length of each board blank and the full rectangle of each panel. Holes, housings and other later operations do not reduce purchasing quantities. Lumber groups use material and actual section. Panel groups use material and thickness. A board-only or sheet-only design uses the same workflow.

| Example from the [workbench](../examples/wood/workbench.toml) | Quantity purchased | Example USD |
| --- | --- | ---: |
| 38.1 × 88.9 mm SPF lumber | Three 10 ft and four 14 ft boards | 55.04 |
| 18 mm birch plywood | Seven sheets | 588.00 |
| 6 mm hardboard | One sheet | 25.00 |
| 12 mm maple plywood | One sheet | 70.00 |
| Hardware | 52 individual fittings and fasteners | 71.68 |
| **Total** | **60 wood pieces plus hardware** | **809.72** |

These are illustrative rates for the bundled design and [wood stock defaults](../examples/cutting/wood.toml). The budget excludes delivery, tax, labour and supplies outside the schedules. It gives no credit for unused stock. For a small joinery test, check existing scraps before buying full sheets or lengths.

## Enter actual stock and prices

1. Copy [wood.toml](../examples/cutting/wood.toml) to `projects/NAME/src/cutting.toml` and edit that private file. Set available lengths, sheet size along and across the grain, and the per-edge or per-end trim. The defaults assume exact 4 × 8 ft sheets (2438.4 × 1219.2 mm), boards of 8, 10, 12 or 14 ft, 5 mm trim and 3.2 mm kerf. To reduce waste on small panels (such as 6 mm backs or 12 mm drawer boxes), optionally set `sheet_sizes_mm` (for example `[[2438.4, 1219.2], [1219.2, 1219.2], [1219.2, 609.6]]` for 4 × 8, 4 × 4 and 2 × 4 ft project panels); partial sheets are prorated by area relative to `sheet_size_mm` and itemized by size in `shopping.csv`. For a one-time allowance use `./cad cut NAME --kerf-mm 3 --trim-mm 8`.
2. Enter local stock prices using the exact group names shown in the JSON report. In `[prices]`, lumber rates are per **metre** and sheet rates are per **full sheet**. A local file replaces the whole example price table. Missing groups use `board_per_m3` or `sheet_each`. The purchase table flags fallback rates. Omitted top-level settings retain the example defaults.
3. Set hardware costs in the wood design. A hardware row represents one item at the unit price in the checked `hardware.csv` schedule. Fittings are grouped by kind and price. Match the stock currency to the design currency when hardware is present. The planner performs no currency conversion.
4. Rebuild and validate after changing a design or hardware rate. Repeat `cad cut` after any change to the build or stock settings. The `--check` command uses the latest checked build, current stock settings and the plan's recorded allowance overrides to reproduce every output. A changed purchase list, old source or mismatch fails the check.

## Use the shop packet

- **shopping.csv** lists the quantity, unit cost, extended cost, currency, rate source and IDs covered by each line. The unit cost of a purchased board includes its complete length. Board or sheet amounts round to cents individually. Hardware amounts round after multiplying the count by the unit price for each line.
- **shop.csv** lists each piece by stock number and slot. Read X from the original left edge and Y down from the original top edge, in millimetres. The listed offsets already include trim and kerf. Sheet grain runs along X. A blue panel turns 90° from its labelled dimensions. Turning a panel with grain along its height is mandatory. The `rotate` option controls ungrained panels.
- **stock.csv** reconciles each board in metres and each sheet in square metres. Gross purchase equals scheduled use plus trim, kerf and offcuts. Hatching shows remnants listed in **offcuts.csv**, including small scraps. Inspect them before reuse.
- **settings.json** records the effective stock settings. **checks.json** records source and output hashes, separate `boards` and `sheets` balances, `hardware_count`, `costs` by category and the combined `estimated_cost`. Each utilization percentage applies only to its own unit. A category with no stock has null utilization.

The planner searches combinations of lumber cuts for manageable groups, preferring less purchased length, then fewer boards and a larger intact offcut. Large groups use a bounded best-fit search. Sheet layouts try several part orders, grain-compatible orientations and straight cuts across free rectangles. The result can depend on the available lengths and does not guarantee the lowest possible cost. Verify stock quality, actual dimensions, grain, blade, clamping, fittings, tolerances and assembly details before fabrication. These are reference layouts. They do not operate tools.

For cabinet-only or architectural building projects, see [stock planning](cutting.md).
