# Architectural drawing sets

Each architecture build produces a bookmarked vector `drawings.pdf` in its revision folder. Edit `design.toml` and rebuild to revise all views. The PDF takes its dimensions, IDs and quantities from the same model as the CAD files and CSV schedules. Keep the drawing set with its matching revision.

## Plot a review copy

```sh
./cad new architecture garage-study
./cad build garage-study
./cad validate garage-study --json
```

The [garage example](../examples/architecture/garage.toml) uses landscape A3 at 1:64. The 14 sheets include a separate site plan at 1:100. Select **Actual size** or **100%** in the print dialog. Disable automatic shrinking, enlargement and borderless scaling. Measure the bar on each scaled view. The garage's 2,000 mm bar should print at **31.25 mm** on the floor plans and **20 mm** on the site plan.

Set `paper` and the integer `scale` denominator at the top of the design. For one larger issue, use `./cad build garage-study --paper a2 --scale 1:40`. A building view that exceeds its frame stops the build. Increase the denominator or choose larger paper. The site plan selects a separate denominator to fit the parcel and surveyed points. Read the actual ratio in each title block. A location key and a schedule marked NTS have no plotting scale.

## Read the sheets

| Sheet | What to check |
|---|---|
| C-101 | Parcel edges, required and measured setbacks, footprint including roof projections, local spot elevations and terrain triangles. Dashed green marks the buildable limit. Orange marks projected encroachments. |
| A-101 onward | One north-up plan for each storey, in order from the lowest floor. Overall dimensions span the outer wall faces. Tags connect walls, openings and spaces to their schedules. Check stair direction, slab void, platform and door arcs. |
| A-190 | Roof outlines, pitches, downhill arrows, seam lengths and wall projections. Roof dimensions include overhangs. |
| A-201 to A-204 | Views from south, east, north and west. The vertical datum is the model's Z coordinate. Overall dimensions span the projected exterior and foundation. |
| A-301 and A-302 | Actual vertical intersections through the envelope and access components. The cut-plane coordinates match the red dashed lines on the plans. X cuts look west. Y cuts look north. |
| E-101 and P-101 onward | Schematic electrical and plumbing plans for populated levels. Small circles locate fixtures. Outer rings identify vertical segments. Follow the route key and check exact XYZ coordinates in `routes.csv`. |
| A-601 onward | Paginated storey, space, wall, rough opening, access, roof and service schedules as applicable. Use the corresponding CSVs for additional columns and full precision. |

The set omits sheets for absent features. Lengths are millimeters unless labeled otherwise. Model X points east, Y north and Z up. Opening offsets run from the start of the directed host wall to the first jamb. A hinge at `start` uses the first jamb. A hinge at `end` uses the second. Facing in the direction of the wall, `left` swings left and `right` swings right. Exterior walls run counterclockwise, so a left swing opens inward. Panel divisions in elevations are illustrative. Verify the specified products and clear opening widths separately.

The primary section crosses the longer plan dimension near its midpoint. The generator shifts the cut to avoid coincident wall faces. For a stair, the second section runs along the centerline of the first flight if this differs from the primary plane. Sections show cut material only. For example, the garage cuts at Y = 5,486.4 mm and X = 6,260 mm let you compare the gambrel profile with the longitudinal stair opening. See [access](architecture-access.md) and [roofs](roofs.md).

## Check a revision

Validation reopens the PDF and checks sheet order, physical media and crop boxes, unit scale, rotation, ordered labels, schedule cells and plotted vector endpoints. It independently measures overall dimension lines, plan opening spans and each scale bar against the design and drawing scale. The checks report lists sheet IDs, scales, measured bar lengths and section planes. A successful digital check cannot verify the printer settings.

Review dense labels, service overlaps, exterior occlusion and intersections visually. Large surveys retain the spot marks and boundary geometry but omit individual spot or edge labels above 24 entries. Check the survey and setback CSVs. Service drawings show coordination intent. They omit circuit design, pipe sizing, gradients, sleeves and connection details. Review [site assumptions](architecture-site.md) and [services](architecture-services.md) before relying on these views. Confirm actual site measurements, loads, foundations, connections, access, egress, utilities and local permits with qualified reviewers.
