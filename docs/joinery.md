# Two-piece joinery samples

Use one of these small assemblies to check a fit in scrap before committing a larger piece of furniture. Each family starts a separate wood project. Choose an unused name. On Windows use `.\cad.cmd` in place of `./cad`.

```sh
./cad new wood fit-test --family dado
./cad build fit-test --json
./cad validate fit-test --json
./cad review fit-test --json
./cad templates fit-test --paper a4
```

`cad new wood` writes the starter in inches (`8 × 4.5 × 6 in` dado/rabbet in `3/4"` stock, `8 × 5 × 3/4 in` dowel with `5/16" × 1-1/2"` pins, and `8 × 1 × 6 in` mortise-and-tenon). Pass `--units mm` to keep the millimetre example values listed in the table below. Edit `projects/fit-test/design.toml` and rebuild after each change. Record measured stock, the datum face and the trial fit in the project brief. Run `./cad cut fit-test --json` for a stock estimate. Check actual prices, available widths, grain, trim and kerf against the [cutting guide](wood-cutting.md).

| Family and starter | What mates | Key dimensions to verify in the starter |
| --- | --- | --- |
| [dado](../examples/joinery/dado.toml) | Shelf seated in the face of a side | 18.2 mm high slot, 6 mm deep, lower shoulder 70 mm above the bottom |
| [rabbet](../examples/joinery/rabbet.toml) | Cap seated at the upper edge of a side | 18 mm high rebate, 6 mm deep, top faces flush at 160 mm |
| [dowel](../examples/joinery/dowel.toml) | Two planks edge to edge | Three 8 × 40 mm pins, six 8.1 mm diameter blind bores, each 21 mm deep |
| [mortise-tenon](../examples/joinery/mortise-tenon.toml) | Rail with an integral tenon entering a stile | 8 × 32 × 24 mm tenon, 8.2 × 32.2 mm mortise opening, 25 mm deep |

## Read the dimensions

The origin is the lower front left of the **assembled** envelope. On an inch project, X runs right along `width_in`, Y runs back along `depth_in`, and Z runs up along `height_in`. A millimetre project uses the matching `*_mm` keys. A face name identifies its outward normal. For instance, `x+` is the right face. Operations on that face use Y and Z from the minimum corner of that piece. A bore coordinate locates its center. A rectangular cut starts at its low corner. Depth goes into the stock. The table above lists the millimetre example files.

### Dado and rabbet

Use `side_thickness_mm` for the vertical panel and `mate_thickness_mm` for the shelf or cap. Both panels run the full depth from front to back. The recess goes into the right face of the side. **Engagement equals housing depth minus end clearance.** With a 6 mm housing and 0.3 mm clearance, 5.7 mm of the horizontal panel enters the side. At 200 mm assembled width and 18 mm side thickness the blank is 187.7 mm long.

- The dado starts at `shelf_z_mm`. The shelf sits on its lower shoulder. `slot_allowance_mm` adds space above the measured shelf thickness.
- The rabbet is open at the top. Changing the cap thickness moves the shoulder and keeps the top flush.

For either family, `clearance_mm` leaves a gap between the buried end and the root. To test a thinner shelf, change `mate_thickness_mm` to 17.6. With the starter allowance, the dado becomes 17.8 mm high. The buried end stays fixed.

### Dowels

Both planks run along X. The front plank ends at `seam_y_mm`. Thickness is `height_mm`. Use the same physical left end and bottom reference on both pieces. The first and last centers are `edge_offset_mm` from their ends. Intermediate centers divide that span evenly. For the starter, match X = 30, 100 and 170 mm at Z = 10 mm across both faces.

`clearance_mm` adds to the **diameter** once. Each seat depth is half `dowel_length_mm` plus `end_gap_mm`. The hardware schedule places one pin center at the seam for each pair of bores. Check the actual dowel diameter, length, swelling and adhesive requirements. Replace the example `dowel_unit_cost` and use the same currency as the stock plan.

### Mortise and tenon

The stile runs up Z on the left. The rail starts at elevation `rail_z_mm` and extends to the right. The two boards share thickness `depth_mm`. The rail blank includes the tenon. Its length is the assembled width minus `stile_width_mm` plus `tenon_length_mm`.

The cheek cuts span the full rail height. The upper and lower shoulder cuts cover only the strip between them. The resulting tenon is centered in both dimensions. `clearance_mm` increases the mortise width and height once each, so 0.2 mm provides 0.1 mm per side. `end_gap_mm` adds depth beyond the tenon tip. The model assumes square internal corners. Account for cutter radius and actual shoulder seating during the trial.

## Before fabrication

Check the piece ID, face, edge references and a known printed length before transferring any [full-size template](templates.md). Confirm the housing or bore depth against the operation schedule. The geometry checks include 1 mm minimum remaining material at blind bottoms and prescribed edges. These are modeling limits. A nominally collision-free fit still needs a dry assembly in the intended stock. Verify movement, glue conditions, joint strength and loads for the finished work.
