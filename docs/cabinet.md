# Cabinets and bookcases

Start an open-front cabinet with removable shelves. Run these commands from the workshop root. On Windows use `.\cad.cmd` in place of `./cad`.

```sh
./cad new cabinet bookcase
./cad build bookcase
./cad validate bookcase --json
./cad review bookcase --json
```

Edit `projects/bookcase/design.toml` and record measured stock, constraints and hardware choices in `brief.md`. The [starter](../examples/cabinet/bookcase.toml) makes a case 800 mm wide, 320 mm deep and 1200 mm high. It has eight panels, four openings each 764 × 277.5 mm clear, eight screw clearance holes and twelve shelf-pin holes.

## Fit the design to the room

Use millimeters. The origin is the front left corner at floor level. X points right, Y toward the rear and Z up. Overall dimensions include the applied back. Check any additional clearance for baseboards, finishes, protruding hardware and installation separately.

| Design inputs | Effect |
| --- | --- |
| `width_mm`, `depth_mm`, `height_mm` | Outside panel envelope, each 100 to 10,000 mm |
| `material`, `thickness_mm`, `density_kg_m3` | Case stock including shelves. Use actual thickness between 6 and 80 mm. Material IDs use lowercase letters, digits, underscores and hyphens. |
| `back_mm`, `back_material`, `back_density_kg_m3` | Full applied back, 1 to 80 mm. Set thickness to 0 to omit the panel. The case depth then extends to the full outside depth. |
| `directional_grain`, `back_grain` | With `true`, grain runs vertically on sides and across the span on top, bottom and shelves. Use `false` for nondirectional case stock. Back grain can be `"width"`, `"height"` or `"none"`. |
| `shelves`, `shelf_bottoms_mm` | Choose 0 to 32 shelves. Leave `[]` for equal openings. For custom spacing set one **underside** elevation per shelf in ascending order. Provide at least 20 mm clear in every opening. |
| `side_gap_mm`, `shelf_setback_mm` | Gap at each shelf end and setback from each front and rear case edge. For the starter, shelf width is 800 − 2 × 18 − 2 × 1 = 762 mm. Shelf depth is 320 − 6 − 2 × 5 = 304 mm. |

To make room for tall books at the bottom, keep three shelves and change `shelf_bottoms_mm` to `[370, 650, 910]`. Rebuild and validate. Clear heights from the floor up should be 352, 262, 242 and 254 mm. Run `./cad compare bookcase` to check what moved.

## Read the shop drawings

Each successful build writes a separate `projects/bookcase/out/cabinet-…Z/` revision. Start with `review.svg` and open `model.html` locally to orbit, explode, inspect a section or select a panel. The STEP assembly in `model.step` uses the same panel IDs as the schedules. The model includes the holes. Hardware is scheduled separately.

- **panels.csv** gives each rectangular blank's flat width, height, measured stock thickness and grain direction. The last six columns locate the assembled panel in XYZ and give its three spans. Dimensions are net, before kerf or waste.
- **panels.dxf** lays panels side by side in 1:1 millimeter model space. `CUT` has closed outlines. `THROUGH` and `PINS` mark holes. `NOTES` labels each panel. This is a reference drawing. Keep a matching copy of **drilling.csv** for depths and face orientation.
- **drilling.csv** lists holes on both side panels **inside face up**, with V measured up from the bottom. U starts at the left edge as drawn. The front is at U = 0 for the left panel and at the opposite edge for the right panel. Use `from_front_mm` for a jig referenced from the physical front edge on either side.
- **hardware.csv** counts screws, pins and a restraint set. With a back, it also estimates the glue line around the center of the rear case edges in mm. Estimated mass in **checks.json** uses net drilled panel volumes and supplied material densities. Hardware, finish and contents add weight.

In `[drilling]`, `edge_offset_mm` measures each row from the corresponding **side-panel** edge. Top and bottom butt between full-height sides. The two `screw_clearance_mm` through holes at each end of each side aim at the mating edge center. Each shelf has four blind seats with `pin_diameter_mm` and `pin_depth_mm`. The hole center is `pin_drop_mm` below the specified shelf underside. Verify the pin's actual seat height, projection and fit in scrap. Keep at least 1 mm of material behind every blind hole.

## Plan stock and verify

```sh
./cad cut bookcase --json
./cad cut bookcase --check --json
```

Enter actual sheet dimensions, grain orientation, kerf, edge trim and prices following the [cutting guide](cutting.md). The cutting plan has its own output directory. Check each panel ID and grain direction before transferring the drilling layout to cut stock.

Build and validation reopen the named STEP solids and DXF, check dimensions, placement, volume, bore positions, diameters and depths against the design, and compare schedules. The 0.001 mm geometric comparison threshold describes the digital checks only. Validate again after transferring a revision. Rebuild when inputs change.

**Before fabrication**, check the shelf span, deflection, racking resistance, support, wall restraint, fastener type, screw length, mating pilots, countersinks and adhesive compatibility. An open back may need independent bracing. The drawings omit pilots, edge banding, doors, toe kicks, toolpaths and attachment details. The example hardware and densities are assumptions.
