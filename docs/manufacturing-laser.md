# Laser profiles and sheet layouts

Use this route for one flat design repeated on one or more sheets. The checked nominal STEP supplies the outline, bores and stock thickness. The printer-specific mesh and bore corrections stay separate. The route generates geometry for review. It sends nothing to a machine.

## Try the example

Run from the checkout using `./cad` on Linux and macOS or `.\cad.cmd` on Windows.

```sh
./cad example manufacturing --process laser --json
```

Open the reported index. The 80 × 40 × 4 mm pattern has three holes and two clipped corners. The example packs 12 pieces on one 300 × 200 mm sheet. Its 48 contours total about 3.527 m of compensated centerline, and the net parts occupy 58.1% of the sheet. This is a sizing exercise using assumed values.

## Prepare a project

```sh
./cad new profile mounting-tab
./cad build mounting-tab
./cad validate mounting-tab
./cad manufacture mounting-tab --process laser --init
```

Edit `projects/mounting-tab/design.toml` for the part. Rebuild and validate after a geometry change. Supported inputs include [captured profiles](capture.md) and [catalog parts](mechanical.md) consisting of one vertical extrusion with an XY base at Z = 0. The outer edge can be a simple polygon, a circle or an axis-aligned rectangle with four equal fillets. Holes must be circular and go through the whole part. Pockets, bevels, slots inside the outline and engraving are outside this workflow.

Edit `projects/mounting-tab/src/manufacturing/laser.toml` after initialization. The [example](../examples/manufacturing/laser.toml) supplies all required values. Measure the full kerf on matching material. Verify stock thickness against CAD, material approval and shop limits independently.

| Field | Meaning | Allowed value |
| --- | --- | --- |
| `quantity` | Identical finished pieces | Integer 1–100 |
| `sheet_mm` | Full stock width and height | Two numbers, each 1–10000 mm |
| `kerf_mm` | Full measured cut width | 0.001–5 mm |
| `edge_margin_mm` | Clear distance from swept cut to sheet edge | 0–1000 mm |
| `spacing_mm` | Clear distance between swept cuts of adjacent parts | 0.01–100 mm |
| `min_web_mm` | Minimum retained material checked between holes and to the outer edge | 0.01–100 mm |
| `rotate` | Permit 90° counterclockwise turns | `true` or `false` |

```sh
./cad manufacture mounting-tab --process laser --pack --json
./cad manufacture mounting-tab --process laser --check --pack --json
```

The first command creates a new local revision with a ZIP. The second checks the latest revision against current inputs. To check a transferred ZIP separately, run `./cad verify-manufacturing PATH --sha256 SHA256` using the archive path and a trusted digest.

## Read the output

**Apply kerf compensation once.** With a 0.20 mm kerf the outer centerline moves outward by 0.10 mm and a 5.00 mm bore gets a 4.80 mm path diameter. A second offset would change both dimensions.

| File | Use |
| --- | --- |
| `nominal.dxf` | Finished part at the original STEP XY datum. Use this reference if the shop applies its own offset. |
| `compensated.dxf` | One piece at the same datum with centerline offsets already included. |
| `sheet-001.dxf` and following sheets | Compensated layouts. Origin at the lower left, X right, Y up. The stock boundary is omitted to avoid creating another cut. |
| `contours.csv` | Per-piece nominal and compensated lengths, signed radial or edge offsets and circle dimensions. H01 onward follows the checked CAD bore order. |
| `placements.csv` | Per-piece sheet assignment, rotation around the STEP origin, subsequent XY translation and centerline bounds. |
| `sheets.csv` | Stock dimensions, counts, centerline length and net utilization for each sheet. |
| `preview.svg` | Scaled review of one part and the first sheet. Inspect every sheet DXF separately. |

DXF model space uses 1:1 millimeters. Layers `CUT_INNER` and `CUT_OUTER` contain only true circles or closed lightweight polylines with straight edges and exact quarter-arc bulges where needed. The exporter reopens every DXF and verifies units, layers, closure, geometry and path length. Confirm a known dimension in the receiving application.

## Limits of the checks

The layout reserves the compensated bounding box plus half the kerf on all sides, then adds the specified clear gaps. For the example, a finished span of 80 mm needs 80.4 mm before margins. The search tries several rectangular splits. It may leave usable space, and it never shares cut lines or nests pieces inside holes. Disable rotation for directional stock.

Checks reject lost holes, inadequate webs, disconnected necks, unstable offsets, closed notches and layouts that cannot fit the chosen sheet. Narrow protrusions and sharp inside corners still need review. The neck check erodes the outline by half the requested web and checks connectivity. It cannot certify every local width. Real kerf, thermal effects, small features and edge condition require a physical sample. Lengths omit travel and lead-ins. Layer order supplies no machining sequence, process settings or controller program.
