# Mechanical parts and print preparation

Run the commands from the workshop root. Use `.\cad.cmd` in PowerShell in place of `./cad`. Existing checkouts can use `git pull --ff-only` on main and repeat [setup](../README.md). The Python CAD dependencies are unchanged from v0.1.0. Doctor now checks the shed and an M4 spacer.

## First build

```bash
./cad hardware M4
./cad new part motor-mount --type plate --hardware M4
./cad build motor-mount
./cad validate motor-mount
./cad print motor-mount
```

This creates a rounded 80 × 50 × 5 mm plate with a centered 60 × 30 mm hole pattern. Open `projects/motor-mount/design.toml` and change `pitch_x_mm` from 60 to 54. Build again. The X coordinates in the new bore table should change from ±30 to ±27 mm. Each revision has its own timestamped directory under the project's `out/`. The project root retains your editable inputs.

## Select a generator

Use `./cad parts` or choose a type below. Every part rests on Z = 0, with the blank centered in XY. All bores run along Z. Input dimensions are in millimeters. Heights are positive.

| Type | Main parameters | Geometry |
|---|---|---|
| `spacer` | `outside_mm`, `height_mm` | Annular spacer with a centered clearance bore |
| `standoff` | `across_flats_mm`, `height_mm` | Hexagonal column with horizontal flats and an unthreaded bore |
| `plate` | `width_mm`, `depth_mm`, `height_mm`, `corner_mm`, `pitch_x_mm`, `pitch_y_mm` | Rounded rectangle and four symmetric holes, ordered from bottom left across each row |
| `flange` | `outside_mm`, `height_mm`, `center_bore_mm`, `bolt_circle_mm`, `bolt_count` | Center bore plus 2–48 fastener holes, starting at +X and counting counterclockwise |
| `coupon` | `pitch_mm`, `height_mm`, `step_mm` | Five gauge diameters around the selected clearance, smallest nearest the clipped corner |

The part defaults to `spacer`, the hardware to `M4`, and the fit to `normal`. The starter sizes account for the selected head envelope. Changing a hardware ID later preserves the other dimensions. A rejected arrangement may need more room.

```bash
./cad new part riser --type standoff --hardware M3
./cad new part hub --type flange --hardware "1/4-20"
./cad hardware "#8-32" --json
```

The [hardware catalog](../library/README.md) stores 16 coarse-thread references in millimeters. Choose `close`, `normal` or `loose` for clearance. Measure your actual hardware before relying on the nominal values.

## Understand the dimensions

For M4 with a normal clearance hole, the example settings give the following values.

| Quantity | Example | Meaning |
|---|---|---|
| Shank | 4.00 mm | Nominal hardware diameter |
| Target | 4.50 mm | Finished hole diameter in the STEP file |
| Acceptance | 4.40–4.60 mm | Target ± `bore_tolerance_mm`, inclusive |
| Print mesh | 4.65 mm with a +0.15 mm correction | Compensated diameter for the selected printer process |
| Minimum design wall | 1.35 mm | Three lines at 0.45 mm in the example profile |

The correction is a **diameter** adjustment. It affects the 3MF and STL fastener and gauge holes only. The flange center bore and the outside envelope stay nominal. The physical tolerance applies to fastener holes only. No inference about actual printer accuracy is made.

## Read the build

| File | Use |
|---|---|
| `model.step` | Nominal solid for FreeCAD or CAD exchange |
| `print.3mf` | Geometry for a slicer with units and printer-specific bore correction |
| `print.stl` | Binary fallback, import in millimeters |
| `review.svg` | Dimensioned top view and print summary |
| `bores.csv` | Coordinates, type, nominal and mesh diameters, and physical limits when applicable |
| `checks.json` | Selected hardware and profile, envelope, wall, validation results and file hashes |
| `design.toml` | Snapshot of the project parameters at build time |
| `print.md` | Slicing and physical inspection checklist |

Build checks the schema, catalog data, head spacing and edge clearance, minimum wall at the upper bore limit and corrected diameter, minimum layer count and usable bed. It reopens the STEP solid and checks analytic volume, bounds and circular rims. It checks both meshes for placement, size, nondegenerate triangles, consistent paired edges, expected topology, signed volume and bore rims. Exchange checks use 0.001 mm for CAD coordinates, 0.01 mm for mesh bounds and chord diameter error, and 0.2% relative mesh volume error. These limits apply to these generated through-hole parts. They do not establish load capacity, material performance or service safety.

A failed build leaves previous revisions intact. `cad validate NAME` checks the newest completed revision, compares the current inputs and hashes and repeats the geometry tests. Rebuild if it reports stale files. Validation and build accept `--json`. Failures return a nonzero exit code.

## Calibrate on a real printer

1. Create `profiles/local/` and copy [generic-pla.toml](../profiles/print/generic-pla.toml) to `profiles/local/bench-pla.toml`. Set the actual printer, material, nozzle, line width, layer height and conservative rectangular working volume. Set the XY margin on each side. Use a rectangle entirely inside any circular bed or excluded regions. Start with zero diameter correction. Keep slicer settings constant.
2. Generate a coupon for the same fastener and fit as your project.

```bash
./cad new part gauge --type coupon --hardware M4
./cad build gauge --profile bench-pla
./cad print gauge --open
```

3. `--open` launches PrusaSlicer or the executable specified by `CAD_SLICER`. Without it the command shows the checklist and file path. Install PrusaSlicer with `./cad apps print --install` if needed. You can also import `print.3mf` manually into your preferred slicer. Choose the actual printer profile, nozzle, material and process there. Review layers, supports, placement, first-layer clearance and toolpaths at 100% scale. The workshop does not create G-code or send print jobs.
4. After printing and cooling, measure all five holes from the clipped end. For the default M4 coupon, the targets are 4.30, 4.40, 4.50, 4.60 and 4.70 mm. Use suitable gauges and record actual diameters. The following numbers are **simulated** and demonstrate the command.

```bash
./cad calibrate gauge --measured 4.15 4.25 4.35 4.45 4.55
```

5. The result is the median of mesh diameter minus measured diameter. This is the **total** correction, including any correction already in the coupon mesh. The example gives +0.15 mm. Use your own readings and append `--save bench-pla-v2` to create a new local profile. The command refuses to overwrite another profile. It rejects unordered readings, error spreads above 0.20 mm and corrections outside ±0.50 mm. Recheck inconsistent results for measurement error, scaling, extrusion, orientation and first-layer expansion.
6. Rebuild the coupon with the saved profile, print it and verify the result before using the correction on production parts. Repeat for materially different diameters, printers, filaments or process settings. Avoid double correction in the slicer.

```bash
./cad build gauge --profile bench-pla-v2
./cad build motor-mount --profile bench-pla-v2
./cad print motor-mount --open
```

## Check the cooled part

Pass one physical diameter for each fastener in `bores.csv` order, skipping the flange center bore. For example, four simulated measurements can be checked with the following command.

```bash
./cad measure motor-mount --measured 4.45 4.52 4.48 4.55 --json
```

The result gives errors against nominal targets. Any out-of-band hole returns exit code 1. Use a matching physical part and the latest validated build. Check the center bore, mating surfaces, fastener engagement and fit separately.
