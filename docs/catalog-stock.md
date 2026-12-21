# Wood stock and cabinet fittings

Use [stock.toml](../library/catalog/stock.toml) to identify board sections, sheet formats and hardware interfaces when planning a woodworking job. Dimensions are in millimeters. Every row has a stable ID, a source and a note about the assumptions to check. The stock entries are planning sizes. Confirm the material on hand, usable dimensions and supplier availability before relying on a match.

From the workshop root, try these lookups to compare both 18 mm birch sheet formats, find dressed 2x4 stock at least 10 ft long and locate a hinge by part number. On Windows use `.\cad.cmd` in place of `./cad`.

```sh
./cad catalog search birch-ply --category sheet --where "thickness_mm=18"
./cad catalog search spf --category lumber --where "width_mm=88.9" --where "length_mm>=3048"
./cad catalog search 71B3550
```

## Read the stock IDs

| Example ID | Length × width × thickness | Use |
| --- | --- | --- |
| `spf-2x4-10ft` | 3048 × 88.9 × 38.1 | Spruce, pine or fir framing stock |
| `spf-2x6-14ft` | 4267.2 × 139.7 × 38.1 | Example rafter section |
| `spf-2x8-16ft` | 4876.8 × 184.15 × 38.1 | Example header or joist section |
| `maple-60x20-8ft` | 2438.4 × 60 × 20 | Milled blank for the metric dowel sample |
| `maple-2p5x0p75-8ft` | 2438.4 × 63.5 × 19.05 | Milled blank for the inch dowel starter |
| `maple-2p25x1-8ft` | 2438.4 × 57.15 × 25.4 | Milled blank for the inch mortise-tenon starter |
| `birch-ply-18-4x8` | 2438.4 × 1219.2 × 18 | Directional cabinet or workbench panel |
| `birch-ply-18-2440` | 2440 × 1220 × 18 | Metric bookcase panel |
| `maple-ply-12-4x8` | 2438.4 × 1219.2 × 12 | Directional drawer material |
| `hardboard-6-2440` | 2440 × 1220 × 6 | Plain backing sheet |

The SPF series uses nominal trade names and dressed cross sections. A 2x4 has a modeled section of 1½ × 3½ inches. Lengths run from 8 to 20 ft in 2 ft increments, using exactly 25.4 mm per inch. The building examples use the `timber` tag to find these sections. Confirm species, grade, moisture, straightness, span, connections and local requirements separately. A stud sold for an 8 ft wall may be shorter than an 8 ft board.

The [woodworking settings](../examples/cutting/wood.toml) use 4 × 8 ft sheets. The [cabinet settings](../examples/cutting/cutting.toml) use 2440 × 1220 mm sheets. The metric format adds 1.6 mm of length and 0.8 mm of width. Compare the entire sheet size and the measured thickness. A matching name alone cannot establish that a panel layout will fit.

For a sheet with `grain = true`, face grain runs along `length_mm`. Plain hardboard and MDF assume no directional pattern. Check grain, face quality, coating direction and allowed rotation before laying out a panel. Use the raw stock dimensions in the catalog and enter trim and kerf separately in the cutting settings.

## Reconcile a project

1. Build and validate the design. Run `./cad cut NAME`, `./cad cut NAME --check` and `./cad catalog plan NAME` with the actual project name.
2. Compare the stock IDs and quantities against `stock.csv`. Wood projects match material tags, exact stock dimensions and required grain direction. For a new inch workbench, the cutting defaults use five `spf-2x4-10ft` and three `spf-2x4-12ft` boards (versus three `spf-2x4-10ft` and four `spf-2x4-14ft` boards for the metric reference [examples/wood/workbench.toml](../examples/wood/workbench.toml)), plus seven `birch-ply-18-4x8`, one `hardboard-6-4x8` and one `maple-ply-12-4x8` sheet.
3. Compare fittings against `hardware.csv` and check each attachment in `operations.csv` or the cabinet drilling schedule. The workbench lists 24 case screws, eight top screws, eight shelf pins, four handles, four hinges and four individual slide sides. Convert counts to the supplier's sale units separately.
4. Resolve unmatched or ambiguous entries with measurements. Keep case restraints, adhesives, installation anchors and supplies outside the example schedules on a separate checklist. See [wood stock planning](wood-cutting.md) for prices and [cabinet and building stock planning](cutting.md) for framing allowances.

## Check hardware interfaces

| Generic ID | Modeled interface | Verify on the selected fitting |
| --- | --- | --- |
| `hinge` | 35 mm cup, 12 mm deep, 45 mm screw centers | Cup depth and setback, mounting plate, overlay and door swing |
| `slide`, `slide-450`, `slide-250` | 500, 450 or 250 mm rail with 12.7 mm clearance per side | Length, travel, gap tolerance, pilot pattern, load and pair count |
| `handle` | 96 mm centers, 5 mm through clearance | Bolt length through the assembled front and pull projection |
| `shelf-pin` | 5 mm bore, 10 mm deep, 3 mm seat offset | Pin length, seat geometry and rated load |
| `case-screw`, `top-screw` | 4.5 or 5 mm clearance, 3 mm pilot in the wood examples | Thread, actual length, head seat and engagement |
| `dowel-8x40-mm` | 8 × 40 mm pin, sample bores 8.1 mm diameter and 21 mm deep | Dry fit, glue space and actual drilled depth |
| `dowel-5-16x1p5-in` | 5/16 × 1-1/2 in pin (`7.9375 × 38.1 mm`), sample bores 8.0645 mm diameter and 20.6375 mm deep | Dry fit, glue space and actual drilled depth |
| `folding-bracket-16`, `-20`, `-24` | 406.4, 508, or 609.6 mm locking folding arm, nominal bracket width and folded projection | Verify actual manufacturer hole patterns, fastener type, wall backing, and load rating before drilling |
| `caster-swivel-lock-3in`, `-4in` | 76.2 / 101.6 mm polyurethane wheel, 101.6 / 127 mm mounted height, 95 × 67 mm nominal plate | Mount on flat face-grain backing blocks; verify actual manufacturer hole patterns and swivel clearance before drilling |

The generic records describe the [furniture](furniture.md) and [joinery](joinery.md) examples. A match may check only a subset of the interface, such as cup diameter and depth. Never transfer the sample drilling pattern to a branded fitting without the current planning sheet and a test in scrap.

## Look up a supplier reference

Use the manufacturer references to find the current technical drawings. The Blum links identify product families. The Kreg table lists the individual SKU. This collection includes no supplier CAD or installation drawings. Availability, revisions, handedness, pack sizes and physical fit remain unverified.

| Supplier | Manufacturer reference | Scope of the record |
| --- | --- | --- |
| [Blum](https://www.blum.com/us/en/products/hingesystems/clip-top-blumotion/programme/) | `71B3550` | CLIP top BLUMOTION full overlay hinge, cup diameter and screw centers |
| [Blum](https://www.blum.com/us/en/products/hingesystems/clip-top/programme/) | `71T3550` | CLIP top full overlay hinge, cup diameter and screw centers |
| Accuride | `DZ3832-0050` | 500 mm slide profile dimensions. Installation clearance needs a separate check. |
| [Kreg](https://www.kregtool.com/shop/pocket-hole-joinery/pocket-hole-screws-plugs/zinc-pocket-hole-screws/SMLZINCSCREWS.html) | `SML-C125-100` | 1¼ inch pocket screws, 31.75 mm each, 100 per listed pack |

These references carry brand tags and stay separate from the generic schedule tags. Record the exact supplier drawing revision, measured sample dimensions, packaging and local quote in the private project before ordering.
