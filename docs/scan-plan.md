# Trace a scanned floor plan

Use a clean, upright scan of one level with solid dark horizontal and vertical wall bands. Crop off adjacent drawings, borders, furniture and title blocks when possible. Keep the whole outer wall network and a light margin. Choose one known physical span. A printed scale label alone cannot establish the scale of a resized image.

From the workshop root, try one of these commands with new names and your measured dimensions. On Windows use `.\cad.cmd`.

```sh
./cad capture plan studio scan.png --width-mm 7200
./cad capture plan loft survey.pdf --page 2 --width-mm 8100 --wall-mm 120
./cad capture plan garage cropped.png --mm-per-px 8 --threshold 125
```

- `--width-mm` measures the reconstructed outside width from left to right. Blank margins are excluded. `--mm-per-px` instead uses a known uniform scale on the raster being traced. Use the actual rendered page resolution for a PDF.
- The default uses the observed stroke widths as wall thicknesses. `--wall-mm` replaces all thicknesses with one measured value. When combined with an outside width, the scale derives from the distance between the outer wall centerlines and the requested thickness. The overlay keeps the centerlines registered.
- The default threshold is automatic. Use `--threshold` from 0 to 255 to isolate dark walls or `--invert` for light strokes against a dark background. A single scale cannot correct perspective, a skewed scan or stretching along one axis.

## Check the trace before editing

Open `projects/studio/references/capture/index.html`. Toggle the reference and compare every teal centerline, junction, wall return and room. Amber spans mark possible openings. Confirm a second known dimension in the other direction and compare the scaled PDF with the survey.

The tracer joins supported runs at corners and T-junctions. It can discard thin annotations, disconnected strokes, small loops and unjoined wall tails. It keeps gaps **closed** in the model and records weak spans in the design comments and `references/capture/evidence.json` under `trace.gaps`. A gap can be a door, window, scanning defect or another detail. Its offset is measured along the directed wall from its first centerline point. Horizontal walls run east and vertical walls run north. Image coordinates use the upper-left pixel edge, increasing right and down. The plan origin is the lower-left of the reconstructed outside bounds.

Edit `projects/studio/design.toml`. Replace placeholder room names, adjust thicknesses and connected endpoints together, then enter confirmed doors and windows using the [drafting guide](drafting.md). Check widths, hinges, swings, heights and sills. Every room initially lacks a confirmed door route.

```sh
./cad capture-check studio
./cad build studio
./cad validate studio
./cad review studio --strict --json
```

Capture evidence preserves the original trace and distinguishes later edits. Run the build and review checks again after each change. Inspect `plan.pdf`, `plan.dxf`, `rooms.csv` and `openings.csv` in the latest plan revision.

## Limits

The method assumes an orthogonal, connected wall network. It can miss short stubs, thin partitions, large openings and symbols drawn at the same weight as walls. Double-line hollow walls, curves, diagonal runs and detached structures need manual review or redrawing. A partial loop can resemble an entire floor. If the importer reports incomplete or multiple outlines, straighten and recrop a copy and verify the measured outside span. A successful build validates the generated geometry and export scale. It cannot establish surveyed dimensions, safe access or code compliance.
