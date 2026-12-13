# Shared design library

Keep reviewed components and reusable drawing symbols here. Record units, source, license, reference origin, interface dimensions and a validation example. Keep customer or site-specific geometry with the design.

## Catalog lookup

Use `./cad catalog search` to search the existing CSV records and the versioned [TOML collections](catalog). Use `./cad catalog check` to check record shape, provenance fields and uniqueness. Read the [catalog guide](../docs/catalog.md) for interfaces, units and validation examples. The workshop records summarize dimensions and references for design use. Verify product-specific data with the supplier. Keep licensed source files and personal inventory outside this directory. Import personal records with `cad catalog add`.

## Hardware references

[hardware.csv](hardware.csv) carries design references in millimeters. The CLI reads this file at runtime. Use `./cad hardware` for a summary or `./cad hardware "1/4-20" --json` for a row. Quote IDs starting with a number sign in the shell.

- The nine metric rows use coarse threads, ISO 273 clearance series, ISO 4762 socket-head envelope and drive references, ISO 4032 regular nut dimensions and ISO 7089 washer outside diameters. Nut AF means distance across flats. Head envelopes allow for the larger head diameter in the reference table.
- The seven UNC rows use inch socket-cap screw references converted at 25.4 mm/in. Pitch is 25.4 divided by threads per inch. The clearance columns are selected drill sizes for this workshop. Imperial nut and washer fields are intentionally empty.
- Dimensional cross-checks used the [bd_warehouse 0.4.0 reference tables](https://pypi.org/project/bd-warehouse/0.4.0/) for clearance holes, socket heads, hex nuts and washers. The CSV is a compact lookup aid. Check the actual supplier drawing, hardware lot and intended application before releasing a part.
- The generators use the shank and clearance values for through holes and the head envelope to check seating. Pitch, drive, nut and washer dimensions are references. No threads, nut traps or counterbores are modeled. The table makes no strength, material or purchasing assumptions.

Add a complete, unique row and verify all chosen fits and starter sizes. Update the catalog coverage test and source notes with any extension.

## Component envelopes

[components.csv](components.csv) adds eight common metric deep-groove bearing boundary sizes and six nominal plain washers. Use `cad components` to include screw envelopes generated from hardware.csv. Bearing names use the familiar bearing series and bore code. The reference dimensions follow common metric series and ISO 7089 normal-series washers. These are generic design assumptions. A bearing is a solid ring representing the occupied envelope. A screw uses a smooth under-head cylinder and full head diameter. No vendor model, thread, internal race, chamfer, tolerance grade or certified fit is implied.

For actual hardware, confirm the part number, supplier drawing revision, as-built dimensions, tolerances and mating requirements in the private brief. Keep permitted local supplier STEP files under the project's src folder. See [assembly review](../docs/review.md) for placement, tool access and thread assumptions.
