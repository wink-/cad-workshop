# Plan stock for a cabinet or building

Start with a built and validated design. Use the project name in place of `bookcase` below. On Windows, replace `./cad` with `.\cad.cmd`.

```sh
./cad new cabinet bookcase
./cad build bookcase --json
./cad validate bookcase --json
./cad cut bookcase --json
./cad cut bookcase --check --json
```

For an existing building use `./cad cut shed` after building and validating it. Each run publishes a fresh `projects/NAME/out/cutting-…Z/` folder. The CLI returns its location. Open **cutting.html** locally to see what to buy, how to identify each piece and where stock remains. Print **labels.html** and match each piece ID to its board or sheet number and slot.

**Example only.** The starter bookcase uses one 18 mm birch plywood sheet and one 6 mm hardboard sheet at the sample sizes and rates. Both sheets together cost an illustrative USD 109. The cost includes all stock purchased, including offcuts. Enter actual dimensions and quotes before making purchasing decisions.

## Set local allowances and prices

Copy [the example settings](../examples/cutting/cutting.toml) to `projects/NAME/src/cutting.toml`. Keep supplier costs private. All lengths use millimetres. A temporary `./cad cut bookcase --kerf-mm 3 --trim-mm 8` overrides those two settings for one plan.

| Setting | Meaning |
| --- | --- |
| `kerf_mm` | Material lost to each cut. The sample assumes 3.2 mm. |
| `trim_mm` | Total border removed on **each** edge or board end, including any blade loss there. The sample uses 5 mm per edge. |
| `board_lengths_mm` | Available purchase lengths, shared by all sections. The sample offers 8 to 20 ft in 2 ft increments. Remove unavailable lengths. |
| `sheet_size_mm` | Full sheet dimensions in the order grain direction, cross direction. The sample uses 2440 × 1220. |
| `rotate` | Allow a quarter turn for panels with no grain. A panel with grain along its height always turns to align with the sheet. |
| `currency` | Three uppercase letters for the displayed currency. No conversion takes place. |
| `board_per_m3`, `sheet_each` | Fallback costs per cubic metre of measured stock or per full sheet. |
| `[prices]` | Exact group names from `stock_groups` in the JSON report. Enter price per **metre** of board or per **sheet**. |

A local file replaces the example price table. Omitted top-level settings retain the example values. Each board or sheet cost rounds to two decimals before summation. Check every rate in **stock.csv**. The estimate excludes taxes, labour, delivery, hardware, adhesives and finishes.

## Read the map

- **shop.csv** lists one row per scheduled piece. Read X to the right from the original left edge and Y down from the top edge. Coordinates already include trim. Match the numbered slot in the map to the stock ID and slot in the CSV. A narrow piece may only show its number on hover.
- **Cabinets** use `panels.csv` grouped by material and thickness. Sheet grain runs left to right. Blue means the panel turns 90° from its original dimensions. The labels give original width and height, while `x_span_mm` and `y_span_mm` give placed dimensions. Consult the cabinet drilling drawing for face and hole orientation.
- **Buildings** use `cut-list.csv`, grouped by measured face and depth, and cross-check net linear quantities in `takeoff.csv`. The layout reserves square blanks of length `x_span_mm`. Rafters need an extra depth × pitch / 12 because the plumb ends offset the two edges. Keep `long_mm`, `short_mm` and end angles for the finished cuts. Sheet-like wall, roof and floor areas lack individual panel shapes and stay outside this plan.
- **stock.csv** accounts for each purchased board in metres or sheet in square metres. Gross equals scheduled quantity plus rafter allowance, trim, kerf and remaining offcuts. Utilization divides scheduled quantity by gross. The building takeoff's separate waste percentage is excluded. Hatching marks remnants recorded in **offcuts.csv**, including small scraps. Assess usability before keeping them.
- **settings.json** records the effective inputs. **checks.json** records the source revision, SHA-256 digests, totals and CLI overrides. `--check` regenerates the latest plan in memory using the recorded overrides and current settings. It checks the latest build, piece coverage, orientation, clearances, material balance and file contents. Rebuild after a design edit. Re-run `cad cut` after changing stock assumptions.

## Limits

The planner tries several board lengths and several orders for straight, edge-to-edge cuts on sheet remnants. It rejects oversize pieces instead of splicing them. Results are deterministic heuristics with no guarantee of minimum purchase cost. The layout assumes uniform, defect-free material and unlimited availability. It does not schedule machine operations, clamps, grain matching across panels or reuse of inventory. Review dimensions, joints, cuts, workholding and material quality in the shop. Structural loads, connections, foundations, local code and permits require separate review.
