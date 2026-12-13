# Nominal part drawings and inspection limits

Use the drawing process for a [catalog part](mechanical.md) such as a plate, flange, spacer, standoff or gauge coupon. It works from a validated design and its nominal STEP solid. It cannot infer dimensions from a mesh, arbitrary STEP import, custom project or assembly.

## Try a mounting plate

Run from the checkout root. In PowerShell substitute `.\cad.cmd` for `./cad`. To run an isolated example, use `./cad example manufacturing --process drawing --json`. To make an editable project, use a new name and run these commands.

```bash
./cad new part drawing-study --type plate --hardware M4
./cad build drawing-study --profile generic-pla
./cad validate drawing-study --json
./cad manufacture drawing-study --process drawing --init
```

Review `projects/drawing-study/src/manufacturing/drawing.toml`, especially the example material, revision and proposed limits. Generate the drawing and check the saved output.

```bash
./cad manufacture drawing-study --process drawing --json
./cad manufacture drawing-study --process drawing --check
```

Open `drawing.pdf` in the reported output directory. On A3 the example prints at 2:1. The 80 × 50 × 5 mm plate appears 160 mm wide. Print at actual size on the stated paper and measure the 50 mm check bar. Use the written sizes and schedules for inspection.

With the blank centered at X = Y = 0, +X runs right and +Y up. H01 is at (−30, −15) mm. The other three holes complete a 60 × 30 mm rectangle. Section A–A looks along +Y at the Y coordinate of H01. Only material intersecting this plane is hatched. The section shows two gaps on the lower row, each 4.50 mm wide in the model. The bottom face is Z = 0.

## Set acceptance limits

The [example settings](../examples/manufacturing/drawing.toml) are assumptions for review. All keys are required. Confirm any proposed limits with the designer, fabricator and inspector.

| Setting | Meaning |
|---|---|
| `paper` | Landscape `"a3"` (420 × 297 mm) or `"a2"` (594 × 420 mm) |
| `scale` | `"auto"` takes the largest ratio within the view area. Explicit drawing-to-model ratios are `10:1`, `5:1`, `4:1`, `3:1`, `2:1`, `1:1`, `1:2`, `1:4`, `1:5` and `1:10`. Quote the ratio. |
| `revision` | Up to 12 letters, digits, hyphens and underscores, starting with a letter or digit |
| `material` | Title block description, up to 40 printable ASCII characters. The example PLA designation has no physical test behind it. |
| `general_tolerance_mm` | Bilateral tolerance for external sizes, thickness and profile features, initially ±0.10 mm |
| `coordinate_tolerance_mm` | Bilateral tolerance per axis from the centered blank, initially ±0.05 mm |
| `other_bore_tolerance_mm` | Bilateral diameter tolerance on flange center and coupon gauge holes, initially ±0.05 mm |

Each drawing tolerance is a positive half-width from 0.001 to 5 mm. Fastener hole diameters use the fit and `bore_tolerance_mm` in `design.toml`. The example M4 normal fit gives 4.50 ±0.10 mm, inclusive. A printer correction of +0.15 mm affects the print exports only. Each X and Y limit applies independently, so the example H01 must fall within X = −30.05 to −29.95 and Y = −15.05 to −14.95 mm. A REF dimension is derived from other sizes or coordinates and adds no separate acceptance test.

## Read the files

| Output | Use |
|---|---|
| `drawing.pdf` | Scaled vector top view, section, inspection notes, schedule, title block and first 12 digits of the STEP SHA-256. Continuation sheets list remaining hole IDs. |
| `preview.svg` | Portable first-sheet preview. For dense patterns use all PDF sheets or the CSV. |
| `holes.csv` | ID, purpose, X, Y and diameter with inclusive ranges, plus nominal through depth. Coordinates retain up to eight decimals compared with four on paper. |
| `dimensions.csv` | External feature limits and derived reference dimensions. Blank limits indicate a reference. |
| `drawing.dxf` | Full-size model space in mm. `PROFILE` and `THRU` carry the nominal plan. `CENTERS`, `LABELS`, `DIMS`, `CUT` and `HATCH` add annotation and a separate section below the plan. |

On a flange H01 is the center bore. H02 starts at +X and numbering proceeds counterclockwise. On a coupon, count from the clipped end. Where tags would overlap, the drawing omits some tags and reports a warning. Locate every hole using the schedule. If the views or labels cannot fit, try A2 or a different permitted scale.

DXF linear dimensions contain the actual measured spans with explicit review text. Regenerate after design changes so the text and schedules stay current. Edit `design.toml`, rebuild and validate before issuing a fresh drawing. Drawing-only changes need another manufacturing run.

## Verification and limits

Generation checks the source hashes, nominal STEP envelope, volume and bore rims. It rereads the PDF page sizes, text and vector geometry, checks label clearances, verifies the DXF units, profile, holes, cut and dimension measurements, and checks the CSV content and SVG bore circles. Altered file hashes fail the later `--check`.

The report warns when gauge intervals touch or overlap. A conservative web screen deducts the largest diameter tolerance, twice the diagonal coordinate allowance and twice the external size tolerance from the minimum nominal web. Compare this estimate with the build's required wall and investigate any warning against the actual geometry.

These drawings describe finished geometry. Verify the proposed material, mating hardware, machining or print capability, tool access, datum setup and actual measurements before use. The checks do not establish geometric tolerancing, assembly fit, process capability or structural adequacy.
