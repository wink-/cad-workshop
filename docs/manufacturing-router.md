# Router pocket templates

This process creates a female guide for a recess matching the outside silhouette of an insert. A concentric bushing bears against the inside of the template. Use a convex, flat part or profile with a single outside boundary. Internal bores are ignored. The four registration holes belong to the template border.

## Try the reference plate

Run `./cad example manufacturing --process router` or `.\cad.cmd example manufacturing --process router`. For a built project follow the [job workflow](manufacturing.md#prepare-a-private-job) with `--process router`. Review the [example settings](../examples/manufacturing/router.toml) against the measured cutter, guide and stock.

| Input | Example | Meaning |
| --- | ---: | --- |
| bit_mm | 6 | Cutter diameter |
| bushing_od_mm / bushing_id_mm | 12 / 9 | Outside and inside guide diameters |
| projection_mm | 5 | Bushing protrusion below the base |
| clearance_mm | 0.2 | Extra pocket space on each side |
| thickness_mm | 9 | Guide stock thickness |
| border_mm | 20 | Blank margin around the aperture |
| registration_mm | 4 | Diameter of the four border holes |
| paper | a4 | Portrait A4, letter, A3 or tabloid |

The example's radial offset is (12 − 6) / 2 = 3 mm. For an 80 × 50 mm rounded plate the desired recess spans 80.4 × 50.4 mm and the guide opening measures approximately **86.4 × 56.4 mm**. The example blank is 126.4 × 96.4 × 9 mm. The numerical contour check allows 0.025 mm for discretization. Confirm manufacturing tolerances separately.

The workflow shrinks the desired pocket by the cutter radius to find reachable centers, then expands by the bushing radius to form the aperture. It reverses the offsets to check the recovered envelope. Sharp corners can leave material that prevents the part seating. Review the corner shortfall and resolve the fit before proceeding. Disconnected and collapsed shapes are rejected. Checks require 0.5 mm radial cutter clearance and bushing wall, at least 1 mm recess for guide projection and 4 mm web around registration holes.

## Files to review

- `router-guide.pdf` uses 1:1 paper coordinates. Print at actual size and physically measure both 100 mm bars. No page fitting. Oversized guides need larger paper or a revised design.
- `router-guide.dxf` uses separate BLANK, OPENING and REGISTRATION layers. The template STEP is independently reopened to verify volume, position and registration holes. Curved apertures are approximated by short straight segments.
- `guide.csv` reports vertices and registration centers in the original XY datum. `preview.svg` distinguishes the intended pocket from the larger aperture.
- Inspect cutter reach, stock, bushing concentricity, workholding and registration on the actual equipment. The template describes XY geometry only. Choose and verify pocket depth independently. Check fit in scrap.

For tiled woodworking face patterns and joinery marks see [wood templates](templates.md).
