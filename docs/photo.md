# From a photo or sketch to a printable profile

Use this workflow for a **flat part of constant thickness**. It traces one outside contour and fits circular through holes. You supply a scale and the thickness. A single view cannot establish hidden features, slopes, threads or blind recesses. For a more complex part, use the result as a dimensional reference for a [custom solid](custom.md).

## Try it

Run `./cad example capture` to create a local gallery with a synthetic bracket in both photo and sketch form. Open the printed gallery path and compare each input against its overlay and 3D model. Both bracket images span 800 pixels across the part. At 80 mm overall width the inferred depth is 50 mm. The example photo also demonstrates replacing two optical hole estimates with measured 6.5 mm diameters.

For your own photo, choose a new project name and substitute your actual file and measurements. Run commands from the workshop root. On Windows use `.\cad.cmd` in place of `./cad`.

```sh
./cad capture photo bracket bracket.png --width-mm 80 --thickness-mm 5
./cad capture-check bracket
./cad validate bracket --json
./cad print bracket
```

Capture creates and builds the project. Open `projects/bracket/references/capture/index.html`. Toggle the reference image and compare the contour and hole positions. Check which dimensions were measured and which were inferred. `capture-check` verifies the original evidence and reports whether the active design still matches the initial import.

To trace a closed line drawing at a known scanner resolution, supply its pixel pitch. For 254 dpi the pitch is 25.4 / 254 = 0.1 mm per pixel.

```sh
./cad capture sketch spacer-plate outline.png --mm-per-px 0.1 --thickness-mm 3
```

### Prepare a good reference

- Photograph the part straight on, near the center of the frame. Use an evenly lit, contrasting background visible through every hole. Include clear space around every edge. Avoid shadows, reflections and wide-angle distortion.
- For a sketch, draw one continuous dark outline on plain white paper. Mark each hole with a closed ring or filled circle. Remove leaders, dimensions, hatching and stray strokes. The tracer estimates the centerline between the edges of a stroke.
- Use a still PNG, JPEG, BMP or WebP image, at least 16 pixels along each axis and at most 24 megapixels. Raw file orientation is used. Save the desired rotation into the pixels. A clean, isolated PDF view can also be supplied with `--page 1`.
- Use `--invert` for a light part on a dark background. The automatic threshold separates foreground from background by grayscale intensity. Try `--threshold 120` on the 0–255 scale for a manual split.
- `--simplify-px` is the polygon approximation tolerance in pixels, default 1.5. Reduce it to keep more curve detail, or raise it to reduce noisy corners. At 0.1 mm per pixel, 1.5 pixels spans 0.15 mm. This is only the simplification setting. The full measurement error can be larger.

The tracer rejects clipped outlines, multiple substantial objects, open sketches and large non-circular cutouts. Tiny specks may be ignored. Inspect every mark, especially features below 12 pixels. Optical contours can miss notches or mistake markings for holes. The recorded radial fitting residual describes how closely pixels follow a circle. It cannot establish manufacturing accuracy.

## Calibrate and supply measurements

Choose **one** calibration method. Use `--width-mm` for a measured horizontal span of the complete traced object, `--mm-per-px` for known image scale, or a four-corner reference in a measurements file. A measured width in the file can also supply the initial calibration. The object's leftmost and lowest traced bounds are the XY datum. X increases to the right and Y increases upward. At the pixel level, X is `(column - left) × pitch` and Y is `(bottom - row) × pitch`.

A single calibration assumes equal scale in both directions. Measure the actual depth, thickness and critical bore positions independently. To refine the example bracket, save the following as `measurements.toml`. Use the numbered holes from the overlay. The tracer orders them by rows from bottom to top, then left to right.

```toml
[measured]
width_mm = 80
depth_mm = 50
thickness_mm = 5
hole_1_x_mm = 12
hole_1_y_mm = 12
hole_1_diameter_mm = 6.5
hole_2_diameter_mm = 6.5
```

```sh
./cad capture photo measured-bracket bracket.png --measurements measurements.toml
```

Measured spans adjust the polygon and inferred hole centers along each axis. Supply measured diameters explicitly for important fits. For an angled photo, the optional table below defines a rectangle in the **same plane** as the part. Use known corners with background margin around the part. List the pixel coordinates clockwise from the top left, measured from the upper left of the source image. Replace the example numbers with measurements from your image.

```toml
[rectify]
pixels = [[20, 15], [880, 20], [889, 565], [12, 558]]
size_mm = [86, 54]
```

The rectangle substitutes for command-line width or pixel pitch. It compensates for planar perspective. Lens distortion and features at other heights can still shift the trace.

## Edit, validate and hand off

Keep the original evidence under `references/capture/` intact. Edit `design.toml` in the project root. You can also run `./cad new profile blank-plate` for an independent starter without a photo.

| Field | Meaning |
| --- | --- |
| `outline_mm` | Ordered XY pairs. The last edge closes automatically. Use 3 to 512 vertices in a simple polygon and edges at least 0.01 mm long. |
| `holes_mm` | Up to 96 triples of center X, center Y and diameter, or `[]` for no holes. |
| `scale` | Uniform XY multiplier about the origin, including centers and diameters. To change an 80 mm footprint to 84 mm, set `scale = 1.05` and verify the scaled bores. |
| `thickness_mm` | Independent extrusion height, starting at Z = 0. The optional capture command's `--scale` applies to all dimensions during import, including thickness. |
| `profile` | Printer profile used to check layers, hole webs, narrow necks and the available bed envelope. `generic-pla` is an example. |

After editing, run `./cad build bracket` and `./cad validate bracket --json`. Each successful build creates a new `out/profile-…Z/` revision. Open `review.svg` for the nominal drawing, `model.html` to inspect the solid and `checks.json` for the full resolved coordinate schedule. Physical measurements should govern fit.

- `profile.dxf` contains the full-size closed polyline on OUTLINE and circular holes on BORES, in mm.
- `model.step` contains one solid. `print.3mf` and `print.stl` carry the same nominal geometry. No automatic diameter compensation is applied.
- Validation checks the saved source and hashes. It reopens the DXF, verifies both STEP perimeters and rims, and checks mesh perimeters, hole sampling, edge pairing, topology, placement and volume.
- `./cad print bracket` revalidates and displays the handoff checklist and local 3MF path. Add `--open` only to launch the configured slicer. Confirm bed placement, thin tips and clearances in the slicer. Measure a cooled test piece before relying on the fit.
