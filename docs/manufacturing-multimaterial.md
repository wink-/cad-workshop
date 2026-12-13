# Two-material prints

Use `multimaterial` to put a second material or color on the top of a
validated part, flat profile or custom solid. The split is horizontal in the
original print orientation. A plate can have a contrasting top skin. An open
tray can have a different color around the rim. Both bodies share an exact
contact face in a single 3MF assembly.

## Try the plate

```sh
./cad example manufacturing --process multimaterial
```

Open the reported review page. The example starts with the 80 × 50 × 5 mm
M4 mounting plate and the generic PLA profile. The two-color version retains
all four 4.5 mm bores and the 60 × 30 mm pattern. The 1 mm cap starts at
**Z = 4 mm**. The shared surface covers about 3914.92 mm² of the print mesh.

| Body | Z range | Solid volume | Solid mass | Filament equivalent |
| --- | --- | ---: | ---: | ---: |
| Lagoon PLA base | 0–4 mm | 15659.68 mm³ | 19.42 g | 6.51 m |
| Marigold PLA cap | 4–5 mm | 3914.92 mm³ | 4.85 g | 1.63 m |

The exploded view separates the bodies for inspection only. The actual
model has no intentional gap. In `preview.svg`, compare the contact face
and the open bores with the original print. The view looks down from +Z.

## Prepare a project

Run these commands from the workshop root. For Windows, substitute
`.\cad.cmd` for `./cad`.

```sh
./cad new part accent-plate --type plate --hardware M4
./cad build accent-plate --profile generic-pla
./cad validate accent-plate
./cad manufacture accent-plate --process multimaterial --init
```

Edit `projects/accent-plate/src/manufacturing/multimaterial.toml`. The
[example settings](../examples/manufacturing/multimaterial.toml) describe
two spools of PLA with illustrative densities, diameters and prices.
For a thinner accent, set `cap_mm = 0.6` at the top of the file. On the
5 mm plate that places the interface at 4.4 mm. The same cap on a 27 mm
tray starts at 26.4 mm. Choose a boundary that matches real layers.

```sh
./cad manufacture accent-plate --process multimaterial --pack
./cad manufacture accent-plate --process multimaterial --check --pack
```

The command writes a new revision under `projects/accent-plate/out/`.
Use `--pack` for a portable ZIP, or leave it off both commands for a local
folder. To check a transferred archive, supply its path and the expected
SHA-256 digest from a trusted copy of the original result.

```sh
./cad verify-manufacturing "path/to/package.zip" --sha256 EXPECTED_DIGEST
```

### Settings

| Entry | Meaning |
| --- | --- |
| `cap_mm` | Thickness measured down from the highest point. Leave at least 0.01 mm on each side. |
| `currency` | Three uppercase letters for the two stock prices. |
| `[base]`, `[cap]` | One stock table per body. All fields below are required in both tables. |
| `name` | Distinct stock names, 1–20 characters. Start with an ASCII letter. Digits, spaces, hyphens, periods and underscores are allowed. |
| `polymer` | Uppercase stock code such as `PLA` or `PETG`, up to 12 letters, digits, plus or minus signs, starting with a letter. |
| `color` | Distinct opaque display colors in quoted `"#RRGGBB"` form. |
| `density_g_cm3` | Stock density from 0.1 to 20 g/cm³. |
| `filament_mm` | Round feedstock diameter from 0.5 to 5 mm. |
| `price_per_kg` | Unit price from 0 to 100000 in the stated currency. |

## Inspect and slice

1. Open `multimaterial.3mf` as **one multipart model** at 100% in
   millimeters. Its build item contains `Base` and `Cap`. The original
   single-material geometry remains in `cad/print.3mf`. Use the latter
   for comparison only.
2. Verify both component names, heights and material mappings. Some slicers
   ignore 3MF display colors or merge components. Assign stock manually if
   needed. Stop if the cap moved to the bed or the registration changed.
   Keep the two parts together through any XY placement.
3. Check the actual first layer, subsequent layer boundaries, overhangs,
   supports, purging, adhesion, material compatibility and equipment.
   The nominal layer spacing in the source profile is only a reference.
   The file carries geometry and material identities without machine settings.
4. Compare sliced usage with `materials.csv`. This table lists the two Z
   ranges, volumes, densities, prices and solid equivalents. Mass in grams
   equals volume in mm³ times density in g/cm³ divided by 1000. Length
   in meters equals volume divided by filament cross-section in mm² and
   then by 1000. Stock cost equals mass in kg times price per kg.
   Infill, purge, support, waste, taxes, machine time and labor are excluded.
5. Before relying on a physical part, check a cooled test piece for bond
   quality, dimensional change, bore fit and delamination. Revisit any
   compensation when changing polymers.

## Scope and verification

The validated `print.3mf` supplies the mesh, including any existing profile
correction on catalog bores. The nominal STEP stays intact. The workshop
clips individual triangles in the original coordinates and triangulates the
shared section once. The two copies of the interface face opposite ways.
A 3MF Core base material group supplies both stock names and colors, with
one material index per mesh and identity placement under a single assembly.

The exporter reopens the package with strict lib3mf and a separate XML
reader. Checks cover units, assignments, component references, connectivity,
edge pairing, orientation and positive volumes. Every body stays on its
side of the plane. The contact triangles must coincide in reverse winding
and fill the section, including any holes. Exterior faces are checked for
containment in their source triangles and conservation of oriented area.
The combined envelope and signed volume must agree with the original.
`results.json` records the checks and per-body estimates.

The source must contain at most 65536 triangles in one connected shell.
Each result must also have one connected shell. Splits through detached
posts, enclosed voids with separate shells, or within 0.00001 mm of a mesh
vertex can fail. Move the boundary away from ledges or change the source
design, rebuild and validate. The numerical checks cover mesh exchange.
They provide no physical tolerance, toolpath or strength guarantee.
