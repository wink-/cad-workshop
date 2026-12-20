# Custom printable parts

Use a custom project for one solid that needs several ordered cuts and additions. The [enclosure example](../examples/custom/enclosure.toml) makes an open tray with a centered cable port, four raised posts and four vertical holes. Use a [catalog part](mechanical.md) when you want a standard fastener fit and calibrated diameter correction.

## Try an enclosure

Run these commands from the repository root. On Windows use `.\cad.cmd` in place of `./cad`.

```sh
./cad new custom sensor-box
./cad custom sensor-box --set width=108 --set depth=64 --json
./cad build sensor-box
./cad validate sensor-box --json
./cad print sensor-box
```

The preview tries a 108 × 64 mm footprint. Its rear right post center moves to (98, 54), keeping both 10 mm offsets. The preview writes nothing. The build uses the **saved** dimensions of 92 × 62 × 27 mm. Edit `projects/sensor-box/design.toml` to keep a change, then rebuild. To compare drawings and costs side by side from a built revision, try `./cad variants sensor-box parameters.width 92 100 108`.

To add a 6 mm side port, append this feature to the starter and run build and validate again. The cutter starts 1 mm outside the left wall and extends 1 mm into the cavity.

```toml
[[features]]
id = "side-port"
shape = "cylinder"
op = "cut"
axis = "x"
at = [-1, "depth/2", 15]
diameter = 6
height = "wall+2"
```

## Design rules

Use `kind = "custom"`, `units = "mm"` (or `units = "in"`, converted at exact `25.4 mm/in` while keeping STEP/STL/3MF exports in mm) and a `name` matching the folder. The starter uses positive X to the right, Y toward the rear and Z up. Its origin is the bottom front left corner. The model must sit at minimum Z = 0. Choose the printer by setting `profile` in the design. The supplied `generic-pla` profile and all cost inputs are examples.

Keep up to 64 numeric values in `[parameters]`. Use simple identifiers such as `post_height`. Each dimension or coordinate can be a number or a quoted expression with numbers, parameter names, parentheses, unary signs and `+ - * /`. Formulas have a 160-character limit. The parser rejects calls, attribute access, imports, indexing, nonfinite numbers and unrecognized fields. No project code runs.

Use one to 96 `[[features]]` entries. Give each a distinct lowercase `id`, an `op` and a `shape`. Start with `add`. Every operation must change the volume and leave one connected, valid solid. Preserve IDs across edits for useful comparisons.

| Shape | Operation | Dimensions and origin |
| --- | --- | --- |
| `box` | add or cut | `at = [x, y, z]` at minimum corner and `size = [width, depth, height]` |
| `tray` | add | Same as box, plus uniform side `wall` and bottom `floor`. Open at the top. |
| `cylinder` | add or cut | `at` at base center, `diameter`, `height` along optional positive `axis` of `"x"`, `"y"` or `"z"` (default) |
| `prism` | add or cut | `at` origin, `points = [[u, v], ...]` (3–64 simple polygon vertices), `height` along optional `axis` of `"x"`, `"y"` or `"z"` (default) — ideal for `45°` French cleat hooks and gussets |
| `through` | cut | `xy = [x, y]` and `diameter`. Cuts the current body vertically and requires complete circular rims and an open path after all operations. |

For a mounting post, add a cylinder at the tray floor, then cut a concentric through hole. For a blind recess or an edge notch use a cylinder or box cutter with explicit depth. When the active printer profile has a nonzero `hole_correction_mm`, `print.3mf`/`print.stl` apply that compensation to vertical `through` bores while `model.step` stays nominal (and `mfg-fdm` keeps bores vertical). Custom builds also report a `shell_infill_20_filament_g` shell+infill estimate alongside the bulk `[estimate]` figure.

## Review and print

Each successful build creates a fresh `projects/sensor-box/out/custom-…Z/` directory. Review the dimensioned projections in `review.svg` and rotate or section the solid in the offline `model.html` viewer. The drawing fits each view independently. Use the dimensions and CAD geometry for measurements.

- `design.toml` captures the source. `features.csv` lists the resolved dimensions in mm and signed volume change per operation.
- `model.step` preserves the solid. `print.3mf` and `print.stl` hold geometry for the slicer. Import STL in mm.
- `checks.json` records the profile, usable build envelope, parameters, bore rims, estimate inputs, export checks and SHA-256 hashes. Validation checks the current source and profile, recalculates geometry and estimates, verifies the hashes and reopens the exports.
- `print.md` is the handoff checklist. `./cad print sensor-box` revalidates and shows the checklist and 3MF path. Add `--open` only to launch the configured local slicer. The workshop sends no print job.

The bed check compares the extents in the modeled orientation against the profile, allowing translation and reserving the XY margin on each side. It checks minimum print height, initial tray floor and walls, and concentric wall widths at matching through-hole rims. It also flags through bores too close to each other or to the XY bounding rectangle. A nearby pocket or notch may leave thinner material. Reopened STEP must preserve the solid, bounds, material and bore rims. Mesh checks include placement, signed volume, paired edges, topology agreement and bore sampling. Numerical bounds tolerances of 0.001 mm for STEP and 0.01 mm for meshes describe file exchange accuracy.

Inspect the actual bed position, support access, bridge spans, contact area, thin regions after cuts and clearances in your slicer. Print a fit test and measure it after cooling. The checks cannot guarantee physical tolerances, strength or successful printing.

## Reading the estimate

Use the `[estimate]` table to record real shop assumptions. The starter estimates 33.019 g of part mass, 35.660 g of filament, 113.51 minutes and USD 1.35 for one enclosure.

1. Solid mass is volume in cm³ times `density_g_cm3`. Multiply by `deposited_fraction` to estimate finished mass. This fraction represents the whole part including perimeters and skins. Use a measured ratio from a similar sliced part when available.
2. Multiply by `1 + extra_percent/100` to allow for supports, brim and purge. The resulting mass in kg times `price_per_kg` gives material cost.
3. Divide the corresponding deposited volume including extras in mm³ by `flow_mm3_s`, convert seconds to minutes and add `setup_min`. Use an effective rate accounting for travel and slow moves.
4. Add machine hours times `machine_per_hour` to material cost in the selected three-letter `currency`. Totals use unrounded values.

Check actual slicer time and filament before quoting. Labor, failed prints, taxes and finishing require separate allowances.
