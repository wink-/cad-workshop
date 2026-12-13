# Property lines, setbacks and terrain

An architecture project can include one parcel, a required setback for each boundary edge and surveyed elevation points. Keep original surveys private. Confirm boundary monuments, easements, the vertical datum and local rules with the surveyor and permitting authority. The check compares modeled geometry to the distances you supply.

## Enter a site

Edit the existing `[site]` table in `projects/NAME/design.toml` or add it once at the end. These coordinates illustrate a 23 × 21 m parcel. The geometry uses **local millimetres**, with X east, Y north and Z up. Use the same datum as the building levels.

```toml
[site]
boundary = [[-5000,-6000], [18000,-6000], [18000,15000], [-5000,15000]]
setbacks = [3000,1500,2000,1500]
terrain = [
  [-5000,-6000,-450], [18000,-6000,-640],
  [18000,15000,-340], [-5000,15000,-170],
  [4000,5000,-300],
]
```

Use three to 256 distinct XY boundary vertices in order, omitting the repeated start. Concave parcels are supported. Avoid crossing edges. Edge s1 runs from the first vertex to the second. The final edge returns to the start. Here the south edge needs 3000 mm clearance. Use `setbacks = 1500` for a uniform 1500 mm on all sides.

Terrain is optional. Supply three to 2048 XYZ observations with unique XY locations spanning an area. Include measured corners for complete coverage. The site surface uses Delaunay triangles through these points. At parcel cuts the surface interpolates elevations on each triangle's plane. It stops at the sample hull, reports incomplete coverage, and clips the surface to the parcel. It can bridge unsampled gaps, retaining walls or abrupt grade changes. Check the surveyed points and triangle distribution. The model does not estimate earthwork or verify drainage.

## Check the design

Run `./cad build NAME` and `./cad validate NAME --json` from the checkout, or use `.\cad.cmd` on Windows. Inspect the site sheet in `drawings.pdf` and the terrain in `model.html`.

- `site.csv` summarizes parcel area, remaining area inside the setbacks, the combined footprint, coverage, violations, terrain surface area and steepest triangle grade. Coverage uses the fraction of the parcel occupied by the projection. The encroachment area includes the portion outside the parcel.
- `setbacks.csv` shows the shortest distance from the combined projection to each finite boundary segment. A negative residual means more clearance is required. The projection includes every floor and modeled element, including decks, porches, foundations, roof projections and service routes. An inclined element can contribute its convex projected hull. Review local exemptions separately.
- Distances use the actual segments. Mapped curved setback boundaries use short chords, so their areas are approximate. A boundary crossing, insufficient setback or empty buildable area triggers a warning. Builds can succeed with warnings. A clear result applies only to the supplied geometry and rules.
- `spot-levels.csv` gives the source XYZ observations and mapped coordinates. `terrain.csv` lists plan and slope areas, elevation ranges and grades. Grade is rise divided by horizontal run times 100. The site status concerns the boundary and setbacks only.

## Map in QGIS

`site.geojson` is a **metric GeoJSON feature collection using the legacy CRS convention**. Standard RFC 7946 viewers assume longitude and latitude and can place this file incorrectly. Its polygons include the parcel, setback envelope, projected building and any encroachment. Lines identify setback edges. Terrain polygons and spot points retain Z.

By default coordinates are local metres and `crs` is null. For surveyed projected coordinates, add both lines below within `[site]`. Replace these synthetic values with the actual projected EPSG code and the easting, northing and elevation **in metres** at model (0, 0, 0).

```toml
epsg = 32618
origin_m = [500000, 4500000, 100]
```

The export adds each local coordinate divided by 1000 to its corresponding origin value. For example, the first spot above maps to (499995, 4499994, 99.55) m. Model axes must already align with grid east and north. No rotation, datum transformation, geoid correction or geographic reprojection occurs. The core records the declared CRS. The QGIS helper checks the installed CRS registry for a projected system using metres.

Open a fresh project in QGIS 3.36 or later. In the Python console, use the helper from your trusted workshop installation and the verified revision's data file. Substitute both absolute paths.

```python
import runpy
helper = runpy.run_path(r"/path/to/cad-workshop/workshop/architecture/site_qgis.py")
layers = helper["load"](r"/path/to/revision/site.geojson")
iface.mapCanvas().setExtent(layers["boundary"].extent().buffered(3))
iface.mapCanvas().refresh()
```

The helper builds styled in-memory layers grouped under CAD Workshop site. It sets the CRS of an empty project. Local data requires an empty project and uses an engineering CRS. Save layers to a private GeoPackage if you need to retain them across QGIS sessions. When the design changes, rebuild and reload the new file.
