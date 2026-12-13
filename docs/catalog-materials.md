# Compare solid mass by material

Use a current `part`, `profile` or `custom` build to ask how much one fully dense part would weigh in different materials. Each call reads the same design without changing its printer profile, geometry or cost assumptions.

## Try a spacer

Run these commands at the workshop root with a new project name. In PowerShell use `.\cad.cmd`.

```sh
./cad catalog search --category material --where "density_kg_m3<=1300"
./cad catalog show pla
./cad new part sample-ring --type spacer --hardware M4
./cad build sample-ring
./cad validate sample-ring
./cad catalog mass sample-ring pla --json
./cad catalog mass sample-ring aluminum-6061-t6 --json
./cad catalog mass sample-ring steel-1018 --json
```

The example spacer has a 12 mm outside diameter, a 4.5 mm nominal bore and a height of 10 mm. Its volume is about 972 mm³. At full density this gives about 1.21 g of PLA, 2.62 g of 6061-T6 aluminum or 7.65 g of 1018 steel. Geometry and material compatibility still need review before changing a manufacturing process.

The command validates the newest CAD build, including the reopened STEP solid. A stale design, changed printer profile, modified export or mismatched validation record requires a rebuild. The JSON records the revision, source and STEP hashes, material ID and hash, nominal volume, density, calculated grams, source and warnings. For density ranges the result includes `mass_low_g` and `mass_high_g`.

```text
mass_g = volume_mm3 × density_kg_m3 / 1,000,000
```

Modeled bores and cavities reduce the volume. The estimate excludes printer-specific bore corrections, infill, supports, hardware, coatings and waste. Use the [FDM workflow](manufacturing-fdm.md) for approximate filament consumption and confirm that estimate in the slicer.

## Read the reference values

Each entry in [materials.toml](../library/catalog/materials.toml) names the source and gives its URL, units and caveats. The data work offline. An omitted property is unknown. Numeric precision reflects the source or a unit conversion and gives no guarantee about a particular batch.

| Family | Material IDs | How to use the values |
|---|---|---|
| Metals | `aluminum-6061-t6`, `steel-1018`, `stainless-304` | Check the grade, process and temper. Conductivity is in W/(m·K), linear expansion in µm/(m·K) and specific heat in J/(kg·K). |
| Elements | `aluminum`, `copper`, `titanium`, `silicon` | The Royal Society of Chemistry gives elemental values. Young’s, shear and bulk moduli describe different modes of deformation. |
| Filaments | `pla`, `petg`, `asa`, `pc-blend` | Use bulk filament density for solid mass. Printed test bars depend on layer direction, material conditioning and slicing. |
| Plastics | `abs`, `acrylic`, `hdpe`, `acetal` | Curbell’s ASTM D792 specific gravity multiplied by 1,000 approximates kg/m³. ASTM D638 tensile and D790 flexural moduli use 1 psi ≈ 0.00000689476 GPa. |
| Woods | `douglas-fir`, `eastern-white-pine`, `western-red-cedar`, `white-oak`, `hard-maple`, `black-walnut` | The Wood Database reports average dried weight at 12% moisture and a modulus of elasticity in bending. Use species, grain direction, grade and actual moisture when assessing boards. |
| Other materials | `glass-common`, `concrete-dense` | The nominal density is the midpoint of the Engineering ToolBox range. The endpoints describe alternative densities, without a probability distribution. |

Density conversion from g/cm³ to kg/m³ multiplies the source value by 1,000. Stiffness entries are in GPa. None of these entries provides a design allowable or certifies a load case. Obtain current stock data and test the actual part where weight or performance matters.

## Filament source sheets

The [PLA safety data sheet, section 9](https://storage.googleapis.com/prusa3d-content-prod-14e8-wordpress-prusament-prod/2024/08/50ad5a54-24_08_20_sds_prusament-pla-by-prusa-polymers_en.pdf) gives the density and melting range. The printed tensile modulus fields use the horizontal and vertical XZ columns of Prusa Polymers’ ISO 527-1 tables for [PETG](https://storage.googleapis.com/prusa3d-content-prod-14e8-wordpress-prusament-prod/2023/10/9f8d2165-tds_prusament-petg_n_en.pdf), [ASA](https://storage.googleapis.com/prusa3d-content-prod-14e8-wordpress-prusament-prod/2024/05/bc8551ef-tds_prusament-asa_2024_en.pdf) and [PC Blend](https://prusament.com/wp-content/uploads/2022/10/PCBlend_Prusament_TDS_2022_16_EN.pdf). Heat deflection uses the ISO 75 test at 1.80 MPa. Determine continuous service temperature and slicer settings separately.
