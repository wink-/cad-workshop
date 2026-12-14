# Steady-state solid conduction and surface convection

Use `solid_thermal` to estimate steady-state temperatures in a heated `part`, `custom` or `profile` solid cooled by surface convection, and optionally verify 3D conduction with [Gmsh](https://gmsh.info/) and [CalculiX](https://www.calculix.de/). Heat enters uniformly across the planar `X-min` face, and all remaining exposed exterior surfaces convect to `ambient_c`. Rotate the CAD model and rebuild if the heated face is not at `X-min`, or if either X extreme lacks a flat end face.

## Try the reference plate

Run from the workshop directory. On Windows replace `./cad` with `.\cad.cmd`.

```sh
./cad example simulation --study solid_thermal
./cad example simulation --study solid_thermal --native
```

The first command solves the analytical 1D fin conduction–convection screening model in the pinned core and generates solver inputs. The second command meshes the nominal STEP solid twice with Gmsh and solves steady-state 3D `DC3D10` heat transfer in CalculiX. It uses the same `CAD_GMSH` / `CAD_CCX` / FreeCAD 26.3 discovery path as the [structural study](simulation-structural.md).

## Study an editable part

```sh
./cad new part heatsink --type plate --hardware M4
./cad build heatsink
./cad simulate heatsink --study solid_thermal --init
```

Review `projects/heatsink/src/solid_thermal.toml` before running. The [starter file](../examples/simulation/solid_thermal.toml) provides illustrative properties for 6061-T6 aluminum (`k = 167 W/(m·K)`) under a `12 W` heat input. Printed polymers and filled composites have much lower and often anisotropic thermal conductivity; replace `material` and `conductivity_w_mk` with measured values for the physical part.

| Input | Default | Range | Meaning |
| --- | ---: | --- | --- |
| `material` | 6061-T6 aluminum | 1–64 chars | Descriptive label |
| `conductivity_w_mk` | 167.0 | 0.01–5000 | Isotropic thermal conductivity in W/(m·K) |
| `heat_load_w` | 12.0 | 0.001–1e6 | Steady heat input in W on the planar `X-min` end |
| `ambient_c` | 25.0 | −50–150 | Ambient fluid temperature in °C |
| `convection_w_m2k` | 18.0 | 0.5–5000 | Uniform surface convection coefficient in W/(m²·K) |
| `max_temp_c` | 85.0 | −49–1000 | Allowable peak temperature in °C (`> ambient_c`) |
| `mesh_mm` | 4.0 | 0.01–1000 | Coarse target tetrahedral mesh size in mm |
| `refinement` | 0.6 | 0.4–0.9 | Fine size multiplier (`fine_mm = mesh_mm * refinement`) |

```sh
./cad simulate heatsink --study solid_thermal --json
./cad simulate heatsink --study solid_thermal --native --json
./cad simulate heatsink --study solid_thermal --native --check --json
```

## Read the results

* `thermal_profile.csv` tabulates 25 stations along `X` (`x_mm`, `temp_c`, `rise_c`, `flux_w_m2`) from the 1D screening solution.
* `plot.svg` plots the temperature profile against distance from the heated `X-min` face, marks the `max_temp_c` limit, and overlays fine 3D mesh temperatures in 40 bins when `--native` runs.
* `model.html` (in native results) shows the interactive 3D temperature and element conductive heat-flux fields on the fine `DC3D10` mesh with heat-input arrows on `X-min`.
* `refinement.csv` (in native results) records node/element counts, mesh quality, volume, end areas, peak/cold/mean temperatures, peak heat flux, and the convective surface energy balance on both meshes.
* `shape.step`, `mesh_case.json`, `coarse.geo`, `fine.geo`, `reproduce.md` (plus `coarse.inp` and `fine.inp` in native results) allow independent offline reproduction.

## Thermal model and checks

### 1D conduction–convection screening

The screening model extracts the STEP bounding length $L$, solid volume $V$, total surface area $S$, and flat end areas $A_{\text{hot}}$ (`X-min`) and $A_{\text{tip}}$ (`X-max`). It defines effective cross-sectional area $A_c = V / L$, lateral convecting area $A_{\text{lat}} = \max(0, S - A_{\text{hot}} - A_{\text{tip}})$, effective perimeter $P = A_{\text{lat}} / L$, and Biot number $\text{Bi} = h \cdot \frac{V}{A_{\text{lat}} + A_{\text{tip}}} / k$.

With $\theta(x) = T(x) - T_{\text{ambient}}$, $m = \sqrt{h P / (k A_c)}$, and tip parameter $\beta = \frac{h}{m k} \cdot \frac{A_{\text{tip}}}{A_c}$, the analytical temperature excess is:

```text
theta(x) = [Q / (m * k * A_c)] * [cosh(m*(L - x)) + beta*sinh(m*(L - x))] / [sinh(m*L) + beta*cosh(m*L)]
```

In the insulated-sides limit $P = 0$, this reduces cleanly to $\theta(x) = Q \left(\frac{1}{h A_{\text{tip}}} + \frac{L - x}{k A_c}\right)$. Lateral and tip convective heat flows satisfy $Q_{\text{lat}} + Q_{\text{tip}} = Q$ to $< 10^{-6} Q$. A warning flags $\text{Bi} > 0.1$ (where transverse gradients across thickness or radius become significant) or a negative temperature margin (`max_temp_c - peak_temp_c < 0`).

On the `80 × 50 × 5 mm` M4 reference plate with the example inputs, the 1D screen gives $T_{\text{peak}} \approx 105.54\ ^\circ\text{C}$, $T_{\text{cold}} \approx 93.85\ ^\circ\text{C}$, $R_{\text{th}} \approx 6.71\ \text{K/W}$, $\text{Bi} \approx 2.30 \times 10^{-4}$, and flags the `-20.54 °C` margin against the `85 °C` limit.

### Native 3D CalculiX (`DC3D10`)

The native adapter scales material and boundary inputs into consistent `(mm, W, K)` deck units (`k_mm = k * 1e-3` in `W/(mm·K)` and `h_mm2 = h * 1e-6` in `W/(mm²·K)`). It distributes `+heat_load_w` on degree of freedom `11` (`*CFLUX`) across the planar `X-min` face using consistent quadratic triangle nodal weights, and applies `*FILM` convection to `ambient_c` on every remaining exterior boundary triangle using CalculiX `DC3D10` face numbering (`F1: 1-2-3`, `F2: 1-4-2`, `F3: 2-4-3`, `F4: 3-4-1`).

The parser checks every nodal temperature (`NT >= ambient_c - 1e-6`), verifies global reaction heat balance (`RFL`), and integrates convective heat loss over all `*FILM` boundary triangles to confirm total convected power matches `heat_load_w` within `2%` on both coarse and fine meshes.

## Engineering limits

This study models steady-state linear isotropic conduction with uniform surface convection. It excludes radiation, temperature-dependent conductivity, natural-convection spatial variation, thermal contact resistance, internal volumetric heat generation, transient warm-up, and structural thermal stresses. Verify actual heat dissipation, mounting interfaces, and safety margins independently.
