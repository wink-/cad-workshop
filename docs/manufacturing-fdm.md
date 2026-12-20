# Choose a print orientation

The FDM workflow compares the six principal directions of a validated [catalog part](mechanical.md), [custom solid](custom.md) or [profile extrusion](capture.md). It uses the build's actual `print.3mf` and recorded printer profile. A catalog bore correction already present in the mesh stays in the exported geometry. The editable master and original CAD exports stay unchanged.

## Try the enclosure

Run `./cad example manufacturing --process fdm` for a temporary reference project and a local review packet. For an editable project, choose an unused name and run these commands from the workshop root. Use `.\cad.cmd` in PowerShell.

```sh
./cad new custom housing
./cad build housing
./cad validate housing
./cad manufacture housing --process fdm --init
```

Review `projects/housing/src/manufacturing/fdm.toml` before continuing. The [starter values](../examples/manufacturing/fdm.toml) and `generic-pla` printer are illustrative. Choose the actual build profile first, check that its rectangular bed and margins fit the machine, then rebuild and validate when the profile changes.

```sh
./cad manufacture housing --process fdm --pack
./cad manufacture housing --process fdm --check --pack
```

Open the reported `index.html` under `projects/housing/out/mfg-fdm-…Z/`. The starter recommends **Z-up** with the tray open at the top. The 18 mm wide cable port passes through 2.4 mm of wall. Its roof sits 10 mm above the lower lip. The model estimates 18 × 2.4 × 10 = 432 mm³ of support space there. At 15% fill that is about 0.08 g of PLA. The inverted tray would need about 21.86 g of support by the same estimate. Check whether the port can bridge and whether support material would be removable.

- `preview.svg` shows the footprint, front projection, bed placement and six scores. Teal marks contact, orange marks projected overhangs and the dark dot marks the projected mass center. Views have independent scales. The front projection uses two depth shades. An arrow beside a direction indicates a 90° bed rotation.
- `orientations.csv` records dimensions, layer count, bed contact, static balance, projected overhang, estimated material, score and all exclusion reasons. `results.json` includes the transform, recommendation and assumptions.
- `oriented.3mf` contains one geometry-only object in mm positioned for the selected direction. `cad/print.3mf` preserves the original mesh and `cad/model.step` preserves the nominal solid. Import only `oriented.3mf` for this comparison.
- `package.zip` is optional. Verify a transferred copy with `./cad verify-manufacturing PATH --sha256 SHA256` using the original digest from a trusted channel.

## Settings and selection

All six keys are required. Numeric limits include the endpoints.

| Setting | Starter | Meaning |
|---|---|---|
| `orientation` | `"auto"` | Lowest eligible score, or specify `z-up`, `z-down`, `x-up`, `x-down`, `y-up` or `y-down` as a quoted string |
| `overhang_deg` | 45 | Downward surfaces steeper than this angle from a vertical wall count toward support, 1–89° |
| `infill_percent` | 20 | Fill of the core after shells and skins, 0–100% |
| `support_percent` | 15 | Fill of estimated support space, 1–100% |
| `filament_diameter_mm` | 1.75 | Feedstock diameter, 1–4 mm |
| `density_g_cm3` | 1.24 | Material density, 0.1–10 g/cm³ |

`x-down` points the positive CAD X axis toward the bed. Each trial uses a rigid rotation, places the lowest point at Z = 0 and centers XY in the rectangular bed with its origin at the lower left. A trial also rotates 90° about the vertical if that makes it fit. The file check reopens the exported 3MF with lib3mf, verifies the manifold and winding, applies the inverse transform to every facet and checks volume, placement and margins. The mesh limit is 250,000 triangles.

A candidate needs an actual planar STEP face at the base. This prevents a single flat facet on a curved print mesh from making a round spacer look stable on its side. A trial is also excluded for insufficient usable XY space, too few layers or excessive rounded-up build height, contact area below one line width squared, or a mass center outside or on the boundary of the convex hull of the contact patches. Catalog parts with a nonzero diameter correction must keep bores vertical. The manual setting cannot bypass these tests. If no trial qualifies, revisit the model or the printer selection.

The **balance margin** is the signed distance from the uniform solid's projected center of mass to the hull boundary. Larger positive values give more static margin. The score is a preference for low support needs, short height and a broad, stable base. Lower wins. Equal scores use the order in the settings table.

```text
100 × support space / (solid volume + support space)
 + 10 × height / printer Z capacity
 + 10 × (1 − contact area / XY bounding rectangle area)
 + 10 × mass center height / (mass center height + balance margin)
```

## Reading the estimates

Three vertical rays per overhang triangle sample the gap to the nearest upward-facing surface below it or to the bed. The sum of projected areas times average gaps estimates support space. Overhangs at different heights can share part of their projected area. Small obstacles can fall between samples. The estimate includes enclosed gaps and bridgeable spans.

The shell estimate sums each facet's lateral projection times perimeter thickness and its horizontal projection times skin thickness. The perimeter uses the profile's wall count and line width. Each skin assumes the profile's minimum layer count at the recorded layer height. The sum is capped at solid volume. Overlapping shells can overstate material on thin features. Infill applies to the remaining core. Support fill applies to support space. Combined deposited volume times density gives filament mass, and volume divided by filament cross-section gives length. The example housing yields about **39.79 g and 13.34 m**. The separate custom design cost estimate uses whole-part and waste allowances. Do not add the two estimates.

Before printing, inspect the first layer, material, nozzle, layer direction, clearance and support access in the slicer at 100% scale. Confirm the slicer preserves orientation and places the object on the actual bed. Review bridge strategy, support interfaces, brim, raft and purge separately. The score cannot establish adhesion, strength, finish, bore accuracy or printability. No printer settings, toolpaths or machine commands are embedded.

## Multi-part bed platter & small horizontal bores

Pack multiple checked printable projects (`part`, `profile`, `custom`) onto one bed-checked multi-object `platter.3mf` using `--with`:

```sh
./cad manufacture hook-01 --process fdm --with cradle-02 pin-03 --spacing-mm 6 --pack --json
```

Each part uses its best eligible orientation (preserving vertical bores when `hole_correction_mm` is nonzero), is shelf-packed inside the usable bed with zero XY overlap, and is verified by strict `lib3mf` read-back. When a single part has low estimated support mass (`≤ 1 g`) from horizontal cylindrical holes `≤ 6 mm`, `mfg-fdm` flags them as likely self-bridging so you can review disabling internal hole supports in the slicer.
