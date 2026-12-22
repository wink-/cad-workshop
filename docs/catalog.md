# Parts, materials and inventory

Run `cad workspace show` to identify the active [personal workspace](workspaces.md). Project, local printer and ledger paths refer to that workspace. Keep private data and paths out of the public repository, logs, messages and pull requests.

Use the workshop root as the working directory. Windows PowerShell users can substitute `.\cad.cmd` for `./cad`. The catalog works offline after setup. It uses the existing Python installation and SQLite.

## Explore before entering personal data

```sh
./cad example catalog
./cad catalog check --json
./cad catalog search --category bearing --where "bore_mm=8" --where "outside_mm<=22"
./cad catalog show bearing-608
./cad catalog search 71B3550
./cad catalog search --category material --where "density_kg_m3<1500"
```

Open the example's printed `index.html`. Switch display units, filter records and use **+ Compare** on up to four items. Stored catalog dimensions use canonical mm (`25.4 mm/in` exact conversion); CLI `--where` filters accept `*_mm`, `*_in` (including fractions such as `width_in=7-1/4` or `thickness_in=23/32`), and `*_ft` (`length_ft>=6`), while `receive` and `estimate` accept either `--length-mm`/`--width-mm` or `--length-in`/`--width-in`. Pass `--units in` or `--units mm` on `search`, `show`, `inventory`, `estimate`, and `plan` to override the station's `units.display_units` setting for text output. The price and inventory tabs show fictitious examples. The sample plan covers six bearing positions, two 680 mm rails and an 890 × 420 mm panel. It uses two bearings, a 720 mm rail offcut and a 920 × 440 mm panel offcut. The remaining four bearings and one board cost USD 18.85 at the example pack prices. This command never reads or writes the private ledger.

Use `./cad catalog report` for the station's real directory. It writes a new private HTML snapshot, four CSV tables and `catalog.json` in an ignored output directory. Open the HTML locally. Regenerate after a change. The display does not write to inventory. The JSON preserves original values and the CSV tables prefix formula-like text with an apostrophe.

## Find dimensions and suppliers

The built-in library spans 13 categories (including metric and US English-unit lumber and sheet stock). Each item has an ID, name, category, source, notes, tags and numeric specification tables. Some records include supplier and part number. Check the specific product revision, tolerances and measured fit. A family code alone seldom determines the exact hardware to buy.

- [Fasteners, bearings and washers](../library/README.md) use the existing generator and assembly CSVs. Keep the original casing and quote shell-sensitive IDs, for example `./cad catalog show "#6-32"`.
- [Extrusions, plumbing, electrical boxes, motors, servos and electronics](catalog-systems.md) describe nominal interfaces for layout.
- [Lumber, sheets and cabinet hardware](catalog-stock.md) distinguish trade names from dressed stock dimensions.
- [Material references and mass estimates](catalog-materials.md) apply density to the current checked nominal STEP volume.
- [Project takeoffs](catalog-project.md) and [offcut and price selection](catalog-planning.md) explain how a checked design becomes a list of needs.
- [MCP access](catalog-mcp.md) is opt-in and restricted to built-in references.

Text search is case-insensitive. All words and `--where` comparisons must match. Supported operators are `=`, `<`, `<=`, `>` and `>=`. Omitted properties remain unknown. Use `--available` for IDs with a positive balance. Check the dimensions of any offcuts separately. Every command supports `--json`.

## Enter a personal item

Copy and edit [the example TOML collection](../examples/catalog/local.toml) outside the shared library. Change the example ID, measurements, source and notes before running `./cad catalog add PATH`. The whole batch is validated before commit. Add a separate ID for a new revision or variant. Shared references cannot be overwritten.

Set `schema = 1`. Each `[[items]]` needs `id`, `name`, `category`, `source`, `notes` and a nonempty `dimensions` table with positive numbers and keys ending in `_mm`. A material instead requires `properties.density_kg_m3`. Use lowercase letters, digits and internal hyphens for IDs, starting with a letter. Up to 55 characters are allowed. Run `catalog check` for the category names. Optional fields include `tags`, numeric `properties` with units in the keys, and a paired `supplier` and `part_number`. Sheets and lumber require actual length, width and thickness. Use `grain = true` for a sheet whose grain runs along its length. The first tag is important for [project matching](catalog-project.md#match-a-private-record).

## Track stock and costs

The following examples **write to the current ledger**. Substitute real measurements, counts, storage locations and quotes. Use a new lot ID for every receipt. A receipt without dimensions represents full units. For an offcut measure usable length in the original stock direction, and width too for sheets. Record a consumed whole blank and any resulting offcuts separately.

```sh
./cad catalog receive bearing-608 bearings-a --quantity 3 --location "Drawer A4"
./cad catalog use bearings-a --quantity 1 --reason "Installed in bench fixture"
./cad catalog receive birch-ply-18-4x8 panel-a --location "Rack 2" --length-mm 920 --width-mm 440
./cad catalog inventory --all
./cad catalog quote bearing-608 --supplier "Example Supply" --part-number DEMO-608 --price 6.80 --pack 2 --currency USD --date 2026-08-07
./cad catalog history bearing-608
```

Prices are positive decimal amounts per whole pack with up to two decimal places. Keep the supplier name and code consistent across observations. One quote per supplier code, currency and calendar day is supported. A quote code is associated with only one catalog ID. Currency defaults to USD. There is no vendor feed or exchange-rate conversion.

```sh
./cad catalog estimate bearing-608 --quantity 6 --as-of 2026-09-01
./cad catalog estimate birch-ply-18-4x8 --length-mm 890 --width-mm 420 --grain
./cad catalog plan garage-bench --json
./cad catalog mass fixture aluminum-6061-t6 --json
```

Plans require a checked project. For wood, cabinet and building jobs run `cad cut NAME` first. The planner prices complete blanks from that layout. A separate offcut estimate uses one eligible blank per requested piece. Include kerf and trim in requested sizes. Confirm physical material quality, current availability, mounting hardware, grade and pack units. Planning never consumes stock or orders equipment.

## Compare retailers and refresh a project

Keep the same catalog ID when two retailers sell interchangeable stock. Check
actual dimensions, species, grade, finish and orientation before linking a SKU.
Use a separate ID for a different specification. An existing ID can keep its
original name even if it mentions the first retailer.

1. Run `./cad catalog backup` before upgrading. `./cad catalog listings --json`
   groups existing quotes by supplier and part number on read. It preserves all
   prices and IDs. Missing links stay blank and availability starts as `unknown`.
   Older versions cannot replay the new listing or bulk fields once written.
2. Run `./cad catalog plan NAME --json` to get the listings for shortages,
   including unavailable alternatives. Review each public HTTPS product link
   when purchasing. Check the retailer, SKU and pack size. Never save credentials,
   tracking parameters or session links. The catalog makes no network requests.
3. Append confirmed observations. These examples **write** synthetic records:

```sh
./cad catalog listing spf-2x4-8ft --supplier North --part-number A8 --url https://example.org/a8 --model KD8
./cad catalog quote spf-2x4-8ft --supplier North --part-number A8 --price 4.50 --bulk-min 20 --bulk-price 4.10 --availability available
./cad catalog quote spf-2x4-8ft --supplier South --part-number B8 --price 4.25 --url https://example.org/b8
./cad catalog listing spf-2x4-8ft --supplier South --part-number B8 --availability unavailable
./cad catalog history spf-2x4-8ft --json
./cad catalog listings spf-2x4-8ft --json
./cad catalog estimate spf-2x4-8ft --quantity 24 --supplier North
```

`listing` updates only the supplied fields. `quote` can save them in the same
transaction as a price. Use `--date YYYY-MM-DD` for earlier observations.
The latest date wins independently for URL, model and availability; the last
entry breaks same-day ties. A price alone never confirms availability.
`listings.csv` contains product details; join to `prices.csv` by supplier and
part number, ignoring case. The JSON includes all observation history.
Retailer checks have no effect on workshop inventory or `search --available`.

## Transfer or recover a station

Shared records travel with the release. The station's personal items, inventory movements, supplier associations and price history live only in `.cad/catalog.sqlite3`. The ledger is separate from project backups and Git. Protect the ledger and exported files as private data. No external memory service is connected.

1. On the source station run `./cad catalog backup --json`. Keep the printed SHA-256 separately from the snapshot. Use a private transfer method.
2. On a compatible station with an empty ledger, run `./cad catalog restore PATH --sha256 DIGEST`. This checks the digest, referenced dimensions and transaction history before committing. Restore accepts a workshop JSON snapshot up to 64 MB.
3. Compare the catalog and journal hashes from `./cad catalog check --json` on both machines. Check `catalog inventory --all` and relevant price histories. There is no automatic merge or live stock sync. Keep one authoritative copy per physical stockroom and avoid deducting the same stock from separate copies.

Ledger entries are append-only. An exhausted lot stays in the audit history. Correct a stock overcount with a documented use and an undercount with a new receipt. Before upgrades retain a private backup. If a referenced part's geometry changes, use the compatible release to review the ledger and reconcile the changed ID before continuing.
