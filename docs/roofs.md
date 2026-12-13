# Architectural roofs

Use a single `[[roofs]]` entry in an architecture project's `design.toml` to cover the highest level. It follows that level's **outer** wall outline. A porch can have its own attached roof in `[[porches]]`. Dimensions are in millimeters, X points east, Y north and Z up.

## Check the garage

The [garage example](../examples/architecture/garage.toml) has a 7315.2 × 10972.8 mm loft. The roof starts at the outside face of the loft walls, 3048 + 2438.4 = 5486.4 mm above project zero.

```toml
[[roofs]]
id = "main"
level = "loft"
style = "gambrel"
pitch = 10
upper_pitch = 4
break_fraction = 0.5
ridge_axis = "y"
overhang_mm = 300
thickness_mm = 100
material = "roofing"
infill_material = "cladding"
```

Run from the workshop root. Use `.\cad.cmd` on Windows.

```sh
./cad new architecture garage-study
./cad build garage-study --json
./cad validate garage-study --json
```

The lower pitch rises 1524 mm over the first 1828.8 mm of half-span. The upper pitch rises another 609.6 mm. Check the underside of the ridge at Z = 7620 mm, the top at 7720 mm and the underside of the overhanging eave at 5236.4 mm. The four sloped faces total about 108.76 m² including overhangs. The separate porch covering is outside this total.

## Choose a profile

The required fields are `id`, `level`, `style` and `pitch`. Set pitch as rise per **12 horizontal units**, from 0.1 through 24. For example, 6 corresponds to a 1 in 2 slope. Choose only the settings for the selected style. When changing styles remove unused fields.

| Style | Outline and settings | Result |
| --- | --- | --- |
| `gable` | Rectangle. `ridge_axis = "x"` runs east–west by default. Use `"y"` for north–south. | Two planes and two triangular end walls |
| `hip` | Rectangle. All sides have the same pitch. | A ridge along the longer direction, or a single peak on a square |
| `gambrel` | Rectangle. Set `ridge_axis`, `upper_pitch` (default 4, less than `pitch`) and `break_fraction` (0.05–0.95, default 0.5). | Four planes and two fitted end walls. The break is a fraction of the horizontal wall-to-ridge run. |
| `lean-to` | Rectangle. Use `high_side = "north"` (default), `"east"`, `"south"` or `"west"`. | One plane with two sloped end walls and a beveled high wall |
| `intersecting` | Orthogonal L or T. One pitch for both perpendicular wings. | Clipped roof planes sharing matching valley lines, with end walls at the exposed gables |

Optional common settings are `overhang_mm` (0–5000, default 0), `thickness_mm` (1–1000, default 100), `material` (default `"roofing"`) and `infill_material` (default `"cladding"`). Overhang projects horizontally from every outer edge, including the gable ends. Slopes continue past the walls. Therefore the low edge drops as overhang increases. Thickness is the **vertical** distance between parallel faces, keeping a shared plumb seam even at a gambrel break. The corresponding thickness perpendicular to a face is the vertical thickness divided by √(1 + (pitch/12)²).

## Intersecting wings

The [courtyard example](../examples/architecture/courtyard.toml) shows an L. A T-shaped level can use this counterclockwise outer outline and roof. The wing overlap belongs to a single roof. The generator finds the two spanning rectangles and clips the active planes along their intersections. Rotating the outline also rotates its valleys.

```toml
[[levels]]
id = "studio"
z_mm = 0
height_mm = 2700
wall_mm = 160
slab_mm = 180
outline = [[0,0], [8000,0], [8000,3000], [5500,3000],
           [5500,8000], [2000,8000], [2000,3000], [0,3000]]

[[roofs]]
id = "cross"
level = "studio"
style = "intersecting"
pitch = 6
overhang_mm = 250
```

Each wing needs enough length for the full gable profile and its wall thickness. A T has three exposed gable ends and an L has two. Outlines with courtyards, oblique edges, multiple wings or several stepped roof levels need separate design work.

## Read the issue

Inspect `model.html` and `model.step` for closed end walls, uniform eaves, intersections and clearances to the porch. Check the elevations and sections in `drawings.pdf`. Match each `roofs.csv` row to the corresponding roof solid. The end-wall solids appear separately as `roof-infill` in `elements.csv`.

- `plan_m2` measures the horizontal projection of one facet after clipping. `area_m2` measures its sloped face including overhang. Summing either column counts each patch once.
- `eave_mm` gives Z at the low wall before overhang. `low_mm` and `high_mm` give the minimum underside and maximum upper surface elevations per facet.
- `roof-edges.csv` gives the two world XYZ endpoints on the **top** surface, the adjacent facet IDs and the full 3D length of every segment. A blank `facet2` indicates a perimeter edge. Eaves are low horizontal edges, rakes are sloping perimeter edges and `high-edge` is the top of a lean-to. Shared segments are ridges, hips, valleys or gambrel breaks. Each appears once, split at junctions.
- The example garage has a single 11572.8 mm ridge running from Y = −300 to Y = 11272.8 at X = 3657.6 mm, two breaks, two eaves and eight rake segments.
- Actual ordering quantities depend on laps, waste, panel layouts, hips, valleys, ridge details, flashings and drainage. Confirm those details, structural spans, connections and site loads before fabrication or construction.
