# Estimate stock and purchases

Check available material before placing an order. A catalog estimate reads
the current station inventory and dated quotes. It leaves every lot
unchanged. Two separate estimates can each show the same stock as available.

## Check one item

Run these commands from the workshop root. On Windows use `.\\cad.cmd`
instead of `./cad`.

```sh
./cad catalog estimate spf-2x4-8ft --quantity 2 --length-mm 850
./cad catalog estimate birch-ply-18-4x8 --quantity 2 --length-mm 760 --width-mm 390 --grain
./cad catalog estimate M4 --quantity 11 --currency USD --as-of 2026-01-31
```

The first line asks for two blanks of at least 850 mm from that exact
board ID. One sound 900 mm offcut plus one fresh board covers the
request. A single 1800 mm offcut counts as one blank, even when a more
detailed cutting plan might recover both pieces from it.

The second line requests two 760 × 390 mm blanks with the 760 mm edge
along the sheet length. A 400 × 800 mm offcut could only fit by turning
the part. Grain direction rules that out. When neither the catalog item
nor the request fixes a direction, the planner allows a 90° rotation.
An omitted stock dimension defaults to the full catalog dimension.
Oversize requests fail. Choose a larger item ID or revise the design.

The third line checks one screw family. Verify the actual length, grade,
drive, finish and fit when choosing a supplier part. The date applies to
prices and retailer observations. Inventory always reflects current balances.

## Plan a project

For an existing wood project named `workbench`, use the saved design and
its verified stock layout.

```sh
./cad build workbench
./cad validate workbench
./cad cut workbench
./cad cut workbench --check
./cad catalog plan workbench
```

The project demand comes from checked schedules. A cutting layout already
accounts for kerf and trim and calls for its original full purchase blanks.
The planner preserves those sizes. It does not recut the job around smaller
scraps. To explore different layouts see [wood stock planning](wood-cutting.md)
and [cabinet and building stock](cutting.md). For a direct estimate, include
the allowances in the dimensions you enter. Confirm actual thickness,
defects and usable grain direction at the rack.

## Read the result

- Each request keeps its ID, reason and quantity. `allocations` lists the
  lot IDs and counts assigned to it. `available` counts only the allocated
  units. Adding `shortage` gives the requested quantity.
- Only the exact item ID is eligible. The planner tries the shortest
  fitting lumber offcuts or smallest fitting sheet areas before opening
  full stock. Equal sizes use lot ID order. If a second request fits
  only one of the available rectangles, the planner can move an earlier
  allocation to cover both requests. A unit cannot serve two requests
  within the same plan.
- `purchases` combines shortages by item before rounding up to whole
  packs. Each row records supplier, part number, quote date, price per
  pack, pack count, purchased quantity, surplus and extended cost.
- `unpriced` lists shortages with no eligible quote. `subtotal` sums
  priced rows only. A zero subtotal with unpriced items still means
  costs are missing. Review project warnings for omitted or ambiguous
  matches as well.

## How prices are selected

For each supplier and part number, the latest quote in the requested
currency on or before the cutoff supplies both price and pack size.
Supplier and part number comparisons ignore letter case. The default
cutoff is today's local date. Currency defaults to USD. There is no
exchange-rate conversion.

Suppose 11 hinges are short. Supplier A sells packs of 10 for USD 14.25.
Two packs cost USD 28.50 and leave nine extra. Supplier B sells packs of
four for USD 7.00. Three packs cost USD 21.00 and leave one extra.
The planner selects B even though A has the lower price per hinge.

The comparison uses one supplier part per item, with each extended
amount rounded to cents using decimal half-up rounding. Equal costs favor
fewer surplus units, then the more recent quote, then supplier and part
number. The comparison excludes mixed packs, freight, taxes, labor and
live stock queries. Verify current offers and stock before buying.

`plan` and `estimate` skip products last recorded as `unavailable` by the
cutoff. Unknown availability remains eligible, including older quotes.
The JSON `listings` array includes alternatives for each shortage so an agent
can [recheck the links](catalog.md#compare-retailers-and-refresh-a-project).
Use `--supplier NAME` to compare one retailer against the mixed estimate.
Compare subtotals only after checking `unpriced` and project exclusions.

An optional `--bulk-price` replaces the regular pack price if the required
pack count reaches `--bulk-min`. The planner buys no extra packs to reach
a discount. Each new quote must include any applicable tier.
