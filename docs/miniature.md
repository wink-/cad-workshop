# Print an architectural scale model

Run `cad miniature` on a built [plan](drafting.md) or [building](buildings.md). The floor, partitions and exterior walls form one piece. Doors and windows pass through their host walls at the specified heights. A building also gets gables and a separate lift-off roof. Each part has its own print orientation.

## First model

Use fresh names for the samples. Replace `./cad` with `.\cad.cmd` on Windows.

```sh
./cad new building model-shed
./cad build model-shed
./cad miniature model-shed --scale 1:50 --profile generic-pla
```

The example shed measures **97.54 × 73.15 × 71.12 mm** up to the gable ridge. The roof stands **109.73 mm** tall on its gable end for printing. The example printer profile is illustrative. Select the actual machine and material with `--profile NAME` or use the [configured default](fleet.md).

To try a concave floor plan, run `./cad new plan corner-studio --units mm`. Replace the newly generated `projects/corner-studio/design.toml` with [the corner studio example](../examples/miniature/corner-studio.toml). Then run

```sh
./cad build corner-studio
./cad miniature corner-studio --scale 1:40 --height-mm 2600 --floor-mm 120 --json
```

The model has a 150 × 112.5 mm footprint with the northeast corner recessed. Its height is 68 mm, including the 3 mm floor. Plan dimensions for `--height-mm` and `--floor-mm` are **full size in mm**, even on inch projects. The defaults are 2438.4 mm above a 100 mm floor. Building dimensions always come from the design, including the joist and deck depth. Use `--no-roof` to keep just the body and gables.

## Inspect and slice

1. Open the new `projects/NAME/out/miniature-…Z/review.svg` to check the outline, dimensions and opening locations. In `model.html` orbit, cut through the assembly or lift the roof with **Explode**. These are review views. The printable files use their own orientations.
2. Read `checks.json` for the source revision, printer limits, opening dimensions, longest bridge and per-file checks. Each exchange file is centered in XY with its base at Z = 0. The scale defaults to 1:50 independently of paper scale. A wall measuring 100 mm in the design becomes 2 mm at 1:50.
3. Import `body.3mf` and, if present, `roof.3mf` on **separate plates** at 100% in millimeters. The body sits floor down. The roof rests on its west gable end for printing and sits loose on the gables when assembled. STEP and binary STL are also supplied. Choose mm when importing STL.
4. Inspect the actual layer preview. Check first-layer adhesion, bridge spans above openings, supports and how to remove them. Check roof stability and brim clearance on the narrow end. Verify a known dimension on the cooled model. These geometry files contain no approved slicer settings or toolpaths. No job is sent to a machine.

## Checks and limits

The command reads a hash-checked revision. Rebuild after editing `design.toml`, or use `cad revisions NAME` and `--revision ID` to reproduce an older source. Outputs publish to a new directory only after the export checks pass. The source design and drawing revisions stay unchanged.

The printer checks cover each piece's build envelope with XY margins, wall line count, pier widths between openings, layers in the floor, sills and lintels, opening sizes and the roof thickness. A larger denominator reduces print size and wall thickness together. If the body exceeds bed size, increase the denominator. If walls are too thin, reduce it. No wall thickening, hole compensation, automatic tiling or scale changes are applied.

The command reopens each STEP, 3MF and STL, comparing bounds, volume and opening corners. STEP checks include a single valid solid and clear opening centers. Mesh checks include edge pairing, winding and the expected number of through-openings. The assembled roof must contact the body without overlapping it. Digital checks do not establish physical fit, adhesion, strength or bridge quality. Models omit framing, moving doors, glazing and fastening details.
