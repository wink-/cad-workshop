# Catalog plans from checked projects

Use `./cad catalog plan NAME` to see which catalog quantities can be traced to a checked design. On Windows, use `.\cad.cmd`. Planning reads the latest local revision. It leaves the project, cut maps and inventory unchanged. It cannot place an order.

## Start with a workbench

```sh
./cad new wood garage-bench --family workbench
./cad build garage-bench
./cad validate garage-bench
./cad cut garage-bench
./cad cut garage-bench --check
./cad catalog plan garage-bench --json
```

Use a new name for a new project. For an existing build start with validation. Confirm measured sizes in `design.toml` and the available stock, blade width and trim in `src/cutting.toml`. Rebuild after design edits. Run `cad cut` again after a new build or a change to the stock settings.

The [example workbench](wood.md) has 60 wood pieces. Its checked layout uses seven boards and nine sheets. The 52 fittings include four individual slide sides. Compare each line with the reasons and the project schedules before using any estimate. See [wood stock and cabinet fittings](catalog-stock.md) for all example quantities.

Use `--currency USD` to select a quote currency and `--as-of YYYY-MM-DD` to exclude later quotes. The date applies only to prices. Inventory balances remain current. For example, four slide sides minus one side already on hand leaves three to source. At a sample price of USD 17.50 for two sides, the estimate requires two packs for USD 35.00 with one spare side. Check the supplier’s actual selling unit.

## Understand the counts

| Project kind | What contributes to demand | Items to check separately |
| --- | --- | --- |
| `wood` | Full boards and sheets from the cut plan, individual fittings from `hardware.csv` | Stock condition, hardware patterns, screw sizes, assembly supplies and anchors |
| `cabinet` | Full sheets and matched individual case screws and shelf pins | Wall restraint, adhesive quantity, fastener length and load rating |
| `building` | Framing boards by measured section and gross length, including rafter blank allowances | Species, grade, sheathing, waste contingency, foundations, structural loads and connections |
| `part` | One suggested mating fastener per verified fastener bore | Populated positions, thread, grip, length, hardware stack, material and actual fit |

**Review the warnings even when the command succeeds.** Unknown or ambiguous matches are left out. An empty result can mean that nothing matched. A subtotal covers only priced shortages within the matched scope. It can omit required purchases.

The planner verifies the current CAD revision, including the project source and recorded export hashes. For the three stock workflows it also rechecks the latest cut plan using the original overrides. It links every piece in `shop.csv` to the source `panels.csv` or `cut-list.csv`, then counts the full blanks listed in `stock.csv`. A missing, edited or stale cut plan stops the calculation.

The [cut layout](cutting.md) already accounts for kerf and trim. A stock match requires the full planned dimensions. Do not add the allowances again. A small offcut might fit a single piece yet fail to cover the planned blank. The catalog plan does not rearrange pieces around available remnants. The layout can leave usable material and may require more stock than another arrangement.

### Match a private record

Use a unique catalog item with the appropriate category and millimeter dimensions. For `sheet` or `lumber`, set the first tag to the design material ID, such as `birch-ply`. Provide the full length, width and thickness. For boards, width is the wider section dimension. For directional panels the sheet must have `grain = true` along its length. Building frames use the `timber` tag and measured dimensions because the design does not specify a species. A matching SPF entry is only a candidate.

For `cabinet` fittings the first tag is the scheduled kind, such as `slide`. The reason lists the interface measurements used to select a candidate. A slide match checks length and side clearance. A hinge match checks cup diameter and depth. Confirm the remaining dimensions on the supplier drawing. Multiple matching references produce an ambiguity warning.

For [mixed drawer slides](furniture.md#mix-slide-lengths-in-one-drawer-stack), each length is matched separately. Two drawers with 500 mm slides and one with 450 mm slides require four 500 mm rails and two 450 mm rails. An unmatched length stays on the woodworking shopping list. The catalog plan warns about that size and excludes it from the estimate while keeping other exact matches.

## Check a mating fastener suggestion

```sh
./cad new part flange-demo --type flange --hardware M4
./cad build flange-demo --profile generic-pla
./cad validate flange-demo
./cad catalog plan flange-demo --json
```

The example flange has six fastener bores and one center opening. The suggestion is six M4 fasteners. The count uses the checked STEP bore count and cross-checks the nominal positions, diameters and roles in `bores.csv`. Center openings and calibration gauges contribute zero. Verify the [mechanical interface](mechanical.md) and measure the actual fit before choosing a specific fastener.
