# Phase 8 · Reverse engineering

Use a new project for each capture. Work from the checkout with `./cad` on Linux and macOS or `.\cad.cmd` on Windows. Relative input paths start at the checkout. Use an absolute path for source material elsewhere. Capture runs locally. It builds and reopens the reconstructed exports before creating the project.

## Try the full workflow

```sh
./cad example capture
```

Open the printed index. The five synthetic examples include a photo-style silhouette, a line sketch, a raster plan, a closed STL and a phone-style XYZ cloud. The drawing example demonstrates dimension extraction from a searchable PDF. For your own measurements, use the following commands with real local paths.

| Source | Command | Editable result |
| --- | --- | --- |
| Flat part, square-on photograph | `cad capture photo bracket part.jpg --width-mm 80 --thickness-mm 5` | [Profile and holes](photo.md) |
| Ink sketch | `cad capture sketch plate sketch.png --mm-per-px 0.15 --thickness-mm 4` | Closed centerline profile |
| Scanned plan | `cad capture plan room plan.pdf --page 2 --width-mm 7200` | [Wall centerlines and room markers](scan-plan.md) |
| Mesh | `cad capture stl spacer original.stl --units mm` | [Editable planar cross-section](spatial.md) |
| Phone point cloud | `cad capture cloud scan room.ply --units m --scale 0.02 --thickness-mm 150` | Inferred footprint at 1:50, 3 mm thick |
| Technical drawing | `cad dimensions drawing.pdf --page 1 --units mm` | Callout candidates in HTML, CSV and JSON |

Use `--json` on any command. For raster sources a single calibrated width means the traced object's outside width, including both sides of the walls on a plan. The alternate `--mm-per-px` applies to decoded pixels. A PDF page is rasterized locally at up to 216 dpi, capped for large sheets. For a plan, classify candidate openings manually before depending on door or window locations.

## Reconstruct a bracket with five measurements

Put the following example in a local file called `calipers.toml`. Values are full-size millimeters. Trace once under a trial name if the numbered hole order is uncertain.

```toml
[measured]
width_mm = 80
depth_mm = 50
thickness_mm = 5
hole_1_diameter_mm = 6.5
hole_2_diameter_mm = 6.5
```

```sh
./cad capture photo drawer-tab part.jpg --measurements calipers.toml
./cad capture-check drawer-tab
./cad variants drawer-tab thickness_mm 5 6 7
```

Review `projects/drawer-tab/references/capture/index.html`. Toggle the source under the traced geometry. The ledger shows which values were supplied, observed or inferred. Optionally set `hole_1_x_mm` or `hole_1_y_mm` for measured centers from the trace datum. Hole numbering starts at 1. An independent width or depth changes the outline and corresponding center positions around the minimum corner. A round hole keeps its original diameter unless measured separately. The optional model factor multiplies all lengths after corrections. Measured means operator-supplied, with no independent certification. The thickness choices above are design alternatives. Their strength needs separate review.

To keep a revision, edit the selected parameters in `design.toml`, then run `cad build drawer-tab`, `cad validate drawer-tab` and `cad compare drawer-tab`. The saved capture remains a baseline. `cad capture-check` checks the original source, evidence files, design snapshot and revision and returns nonzero on drift. Keep the raw reference with your private backup if needed. The ordinary design release excludes it.

## An oblique photograph

Use a flat, rectangular frame around the whole object in the same plane. Measure the frame and enter its four stored pixel corners clockwise, starting at the top left. Supply these in the measurements file instead of a width or pixel pitch argument.

```toml
[rectify]
pixels = [[64, 40], [978, 72], [950, 641], [50, 624]]
size_mm = [160, 100]
[measured]
thickness_mm = 4
```

The homography rectifies only that plane. It cannot recover hidden surfaces, undercuts, nonplanar depth, camera distortion or material properties. Confirm fit with calipers. For colored, shaded or busy photographs use a contrasting backdrop and check the optical overlay. A trace that is open, ambiguous, clipped or unsuitable for the selected print profile can be rejected. No model is sent to a printer.

## Technical dimensions

`cad dimensions` reads linear, aligned, radial and diameter DIMENSION entities in DXF model space, plus text labels. Verify overridden display text against geometry. PDF text extraction uses the selected page. Scanned text and raster drawings use an optional local Tesseract executable on PATH. For example, install the Tesseract OCR package with English language data, verify `tesseract --version`, then run `cad dimensions plate.png --units mm`. Use `--ocr always` to read a rasterized PDF page, or `--ocr never` to require searchable text. Tesseract runs offline and its line confidence is included.

Callouts can overlap, be rotated, rounded, dimensionless or refer to different views. Check title-block numbers, quantity prefixes, tolerances and the drawing's unit convention. The extractor preserves source lines and flags assumed units. It does not assign a drawing value to a feature automatically. Verify before entering it in the measured table.

## Deployment

This release pins OpenCV headless for image processing and PDFium for rasterization and text extraction in the project lock. Run an online install or update once per new platform to populate the cache. Optional OCR is separate. No system-wide Python packages or cloud image services are required.
