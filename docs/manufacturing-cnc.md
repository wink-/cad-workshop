# CNC milling setup review

Use this process to decide whether a nominal flat part, a cutting tool and a proposed fixture fit together geometrically. The output shows the stock remaining after the proposed features. The outer groove **leaves a continuous bottom skin**. Final separation and finishing need a separate workholding plan.

## Run the example

From the workshop root, run `./cad example manufacturing --process cnc`. On Windows, substitute `.\cad.cmd` for `./cad`. Open the reported HTML file. The example uses an 80 × 40 × 4 mm chamfered profile with three vertical bores. Its settings are illustrative. Confirm actual stock, tools, holders, clearances and fixtures independently.

To start a private project, use the following commands.

```sh
./cad new profile pattern
./cad build pattern
./cad validate pattern
./cad manufacture pattern --process cnc --init
```

Review `projects/pattern/design.toml` and the copied [CNC settings](../examples/manufacturing/cnc.toml) in `projects/pattern/src/manufacturing/cnc.toml`. Rebuild after changing the design. Run the preparation again after any settings change.

```sh
./cad manufacture pattern --process cnc --pack
./cad manufacture pattern --process cnc --check --pack
```

Omit `--pack` on both lines for a local review without a ZIP. To check a transferred package, use `./cad verify-manufacturing PATH --sha256 SHA256` with the actual archive path and the independently received digest. The package includes the source design. Keep it private.

## Supported shapes

- A `profile` with a convex polygon and optional through bores. A sharp re-entrant corner has zero internal radius and a round cutter cannot reproduce it. The process rejects such corners without changing the design.
- A [catalog part](mechanical.md) such as a rounded plate, flange, spacer, hexagonal standoff or coupon. A convex exterior radius can be smaller than the tool radius. The stock, cutter and reach checks still apply.

For a second example, start with `./cad new part motor-mount --type plate --hardware M4` and use `motor-mount` in place of `pattern` in the remaining commands. That plate has four Ø4.5 mm nominal bores. The preparation uses the checked STEP, excluding any diameter correction in a printing mesh. Check the required flute length and stickout especially on tall parts. The default example tool is too short for the standard 18 mm standoff.

## Read the setup coordinates

The work origin is the **front-left corner of the stock top**. Looking down at the top, X increases to the right, Y toward the back and Z toward the viewer. All dimensions are in millimetres. Depth is positive into stock, so the corresponding bottom Z is negative.

The part's XY bounding box is centered in the stock. The stock thickness equals the finished thickness. The process assumes flat, parallel faces at that size. It includes no facing allowance. Add the vector in `results.json` under `cad_to_setup_translation_mm` to every nominal CAD point to place it in setup coordinates. For the example, the vector is (24, 12, −4) mm.

| Quantity | Pattern example |
|---|---|
| Stock and backing | 128 × 64 × 4 mm on a 152 × 64 × 12 mm backing |
| H01 and H02 | Ø5 mm centered at (36, 27) and (92, 27) |
| H03 | Ø12 mm centered at (64, 34) |
| Bore bottoms | Z −4.25 mm, including 0.25 mm in sacrificial backing |
| P01 outside groove | 3 mm wide to Z −3.5 mm, leaving 0.5 mm of stock |
| Clamp contact | Two opposing 8 × 18 mm patches on top of waste stock |
| Clamp tops and review plane | Z +9 mm and Z +14 mm |

The example removes approximately 3.081 cm³ from the stock. This excludes the material removed from the backing and all subsequent separation and finishing.

## Review the files

| File | Contents |
|---|---|
| `preview.svg` | Top view, stock dimensions, datum, tool envelope, schematic depth sections and first four bore locations |
| `operations.csv` | Every bore in design order and the perimeter feature. A blank tolerance means the design supplies no physical tolerance for that feature |
| `setup.step` | Four solids in the work frame. The stock includes the perimeter groove and bores. The backing includes the bore breakthroughs. Two rectangular blocks represent occupied clamp envelopes |
| `setup.dxf` | Top projection at 1:1 in mm. Isolate the STOCK, BACKING, CLAMP, PROFILE, BORES and GROOVE_LIMIT layers. GROOVE_LIMIT marks the outside edge of removed material |
| `cad/model.step` and `cad/nominal.dxf` | Nominal design in its original coordinates |
| `results.json` | Clearance margins, stock removal, translation, checks, warnings and limitations |

To inspect in [FreeCAD](freecad.md), open a working copy of `setup.step`. Hide the clamps and use a section view to check the bottom skin and backing penetration. Overlay the nominal STEP using the reported translation to confirm the finished part location. Several projected DXF boundaries overlap on different layers. Treat them as reference geometry. No layer or CSV row defines a toolpath.

## What the checks establish

- `margin_x_mm` and `margin_y_mm` apply on each side of the target bounding box. A single flat end mill with diameter `tool_diameter_mm` removes a groove one diameter wide outside the nominal contour. The setup keeps `clearance_mm` of material between that groove and both the clamp footprints and the front and back edges.
- Each clamp is centered along a left or right stock edge. It projects inward by `clamp_overlap_mm` and outward by `clamp_overhang_mm`. Its contact length along Y must fit. The top is at `clamp_height_mm`. The proposed `clearance_plane_mm` must clear both clamps.
- The deepest feature must fit the flute length. At that depth, the holder face must still clear the stock. The check bounds all cutter centers conservatively by the part envelope plus tool radius. The cylindrical holder must clear the clamps along X or Z by at least the specified clearance. A negative gap along one axis indicates overlap of projections. Inspect the gap along the other axis.
- Half the difference between nominal bore diameter and cutter diameter must meet `minimum_bore_gap_mm`. The web check measures remaining material to the boundary and other bores. It uses upper diameter limits on catalog fastener holes. The backing below any breakthrough must retain at least the specified clearance.
- The process reopens the STEP to check four valid solids, placement, bore rims, groove floor and volumes. For a convex outline of perimeter P and a round offset of one tool diameter D, the expected groove area is P × D + πD². The DXF readback checks millimetres, layer membership and the geometry of each line, arc and circle. A 0.001 mm coordinate comparison threshold concerns CAD exchange only.

These checks do not establish holding force, stiffness, stock flatness, skin strength, tool runout, cutter deflection, machine travel or collision-free motion. Verify the actual material, clamps, fasteners, machine and tool assembly separately. The workshop produces no machine program, cutting parameters or machine connection.
