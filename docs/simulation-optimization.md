# Comparing plate thicknesses

How much material can be removed from a four-hole mounting plate while keeping the same bolt pattern and meeting an illustrative displacement and yield limit? Try `./cad example simulation --study optimization`. Add `--native` to solve both the original and the lightest screened trial. For an existing plate follow the [study workflow](simulation.md#use-a-project) with `--study optimization`.

## Reference comparison

The [stock settings](../examples/simulation/optimization.toml) use an 80 × 50 × 5 mm plate with four normal M4 clearances, assumed 6061-T6 aluminum, 10 N downward at X-max and a clamp across X-min. The trial keeps the footprint, corners, bore diameters, pitch and fit. The limits are 0.30 mm mean tip travel and twice the sampled equivalent stress below a 240 MPa yield value.

| Quantity | Original | Trial |
| --- | ---: | ---: |
| Thickness | 5 mm | 3 mm |
| Calculated mass | 52.85 g | 31.71 g |
| Beam travel | 0.059 mm | 0.275 mm |
| CalculiX tip travel, approximately | 0.049 mm | 0.222 mm |
| CalculiX sampled peak, approximately | 6.9 MPa | 17 MPa |

This illustration saves **40% by mass**. Thinner stock increases stress and movement. Recheck any constraints on stack height, fastener grip length and stiffness. Mesh-dependent peaks vary across builds. This example cannot establish physical load capacity.

## Selection and verification

1. Replace the example list with 2 to 16 distinct available gauges, in mm. Enter density in kg/m³, Young's modulus and yield stress in MPa, force in N, travel limit in mm and a dimensionless yield factor of at least one. Enter a Poisson ratio, mesh size in mm and refinement multiplier for native verification. Keep all fields in the example.
2. The screen uses a constant effective breadth `b = depth − max(2 × bore diameter, 2 × corner radius)`. Nominal STEP volume divided by current thickness gives the area for mass calculations. This breadth approximation ignores local geometry and gives no guaranteed bound. Span must be at least ten times each thickness.
3. For thickness `t`, evaluate end travel `4 F L³ / (E b t³)` and bending stress `6 F L / (b t²)`. The larger of travel divided by its limit and factored stress divided by yield is the demand ratio. SciPy brackets the continuous threshold at ratio 1 and checks it against the closed-form solution. For the example the threshold is 2.914 mm.
4. `gauges.csv` compares every listed thickness. Only the lightest screened gauge is rebuilt and checked. The workflow changes just `dimensions.height_mm` in an isolated project, validates the new STEP and bore positions and checks proportional volume. A selected design is saved as `candidate.toml` and `candidate.step`. The original stays unchanged.
5. With `--native`, inspect `baseline/` and `trial/` for [structural evidence](simulation-structural.md), including both meshes and the peak locations. The trial is withheld on solver warnings or excess travel or factored stress. If no gauge passes the screen, no trial exists. Revise the choices and rerun if necessary. This search does not automatically test every gauge by FEM.

Compare like cases only. A wide plate can depart significantly from beam theory. Confirm joints, contact, material direction, real load paths, instability, fatigue and manufacturing limits separately. Use a newly reviewed design revision if you choose to adopt a change.
