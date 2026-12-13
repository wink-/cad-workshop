# Sheet metal brackets

Turn a rounded mounting plate into a channel or L-bracket. The original plate is the flat center section, called the web. The job adds material for one or two upturned ends. The four hole locations, nominal diameters, web thickness and corner rounds stay fixed.

## First job

Run from the workshop root. Use `.\cad.cmd` on Windows. For an isolated example run `./cad example manufacturing --process sheetmetal --json`. For an editable project, choose an unused name.

```sh
./cad new part bracket --type plate --hardware M4
./cad build bracket
./cad validate bracket
./cad manufacture bracket --process sheetmetal --init
```

Review [the plate dimensions](mechanical.md) in `projects/bracket/design.toml`. The plate's `height_mm` is the sheet thickness. The manufacturing job uses the nominal STEP. Diameter correction from the printer profile affects the print meshes only.

Edit `projects/bracket/src/manufacturing/sheetmetal.toml` using the [example settings](../examples/manufacturing/sheetmetal.toml). All lengths are in millimeters.

| Setting | Example | Meaning |
| --- | ---: | --- |
| `material` | Low carbon steel | Descriptive label. Confirm grade, temper and grain separately. |
| `inside_radius_mm` | 5 | Final inside radius common to both bends |
| `k_factor` | 0.42 | Neutral axis offset from the inside surface divided by thickness |
| `negative_y_leg_mm` | 25 | Straight vertical length above the arc on the −Y end |
| `positive_y_leg_mm` | 25 | Straight vertical length above the arc on the +Y end |
| `landing_mm` | 5 | Extra flat length between the web edge and each bend tangent |
| `minimum_radius_mm` | 5 | Shop limit on inside radius |
| `minimum_straight_mm` | 15 | Shop limit on the straight portion of each active leg |
| `minimum_hole_gap_mm` | 10 | Required gap from the maximum bore edge to the nearest bend tangent |

Set either leg to zero for a single bend. Both can be nonzero and unequal. Each bend runs along X, turns up 90° toward +Z and spans the straight portion of the web edge between corner rounds. The example limits are placeholders for a particular stock and process. Confirm them with the shop before use.

```sh
./cad manufacture bracket --process sheetmetal --pack --json
./cad manufacture bracket --process sheetmetal --check --pack --json
```

Open the returned `index.html` for the drawing, measurement checks and interactive folded view. `--pack` includes a local ZIP. Verify a received package with `./cad verify-manufacturing PATH --sha256 SHA256`, using the expected digest from the sender. After a geometry change, build and validate the plate again. After a settings change, generate a fresh manufacturing revision. The original plate project stays editable.

## Choose the right file

| File | Use |
| --- | --- |
| `cut.dxf` | Developed blank in mm. A closed polyline with true corner arcs and four circles share the CUT layer. No bend references or kerf offsets. |
| `flat.dxf` | The same geometry plus dashed BEND_UP centerlines. **Never cut the bend lines.** |
| `flat.step` | Solid of the blank at its nominal sheet thickness |
| `folded.step`, `folded.html` | Constant-thickness solid and offline interactive model of the formed part |
| `preview.svg` | Flat view and folded section with separate drawing scales |
| `bends.csv` | Signed centerline, tangent and free-edge Y coordinates, X span, radius, allowance, setback, deduction and heights |
| `holes.csv` | Nominal, lower and upper bore diameters with clearances to each bend |
| `instructions.md` | Review and inspection checklist with the job dimensions |
| `cad/` | Original plate references only. These files omit the added lands and legs. |

The web center is XY zero even if the ends differ. Its underside is Z = 0. In the flat view X points right and Y points up. The formed section is through X = 0. Each centerline lies midway through the developed bend zone. Machine references, backgauge offsets and bend order require separate review.

## Check the development

For sheet thickness t, inside radius R and K factor K, each 90° bend has the following dimensions.

- Bend allowance BA = π(R + Kt)/2
- Outside setback = R + t
- Bend deduction BD = 2(R + t) − BA
- Outside height from Z = 0 = straight leg + R + t

Add the landing, allowance and straight leg to the web depth for each active end. Independently, the folded outside depth plus the outside heights minus one deduction per bend must give the same flat length.

For the 80 × 50 × 5 mm M4 web the two 25 mm legs give **80 × 132.305 mm flat** and **80 × 80 × 35 mm folded**. Each bend has 11.153 mm allowance and 8.847 mm deduction. The axes extend from X = −35 to +35 at Y = ±35.576. The closest hole center is 15 mm from the tangent. With a 4.60 mm maximum bore, the checked edge gap is 12.70 mm.

Both DXFs are reopened and checked for units, layers, arc geometry, holes, net area and cut length. Each STEP must reopen as one valid solid with the expected bounds, volumes and paired bore rims. The folded solid also needs both 90° radii and the correct height on each leg. A constant-thickness bend's geometric volume uses the mid-radius. The developed length uses the neutral radius, so volumes can differ when K is below 0.5. Base stock estimates on the flat blank.

## Before fabrication

This process supports one rounded plate, 0.3–12 mm thick, with K from 0.1 to 0.5. The straight edge must span at least two sheet thicknesses and each landing must be at least one thickness long. There are no flange holes, intersecting bends, relief cuts, tooling model or machine instructions.

Measure a same-stock 90° coupon after springback. Subtract its original blank length from the sum of its two outside dimensions to get BD. Then BA = 2(R + t) − BD and K = (2 BA / π − R) / t. Update the settings from measured values. If stock thickness changes, revise and rebuild the plate.

Check shoulder cracking, hole distortion, burrs, tool access, bend sequence, fastener access and finished tolerances on a first article. The dimensional checks cannot establish physical acceptance, bendability or load capacity.
