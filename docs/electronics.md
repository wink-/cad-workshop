# Electronics, KiCad enclosures, and circuit simulation

CAD Workshop supports KiCad `.kicad_pcb` board inspection, parametric `custom` enclosure generation, IPC-2221 copper trace sizing, and linear Modified Nodal Analysis (MNA) circuit simulation with optional `ngspice` cross-checking.

## 1. Inspect a KiCad PCB

The pure-Python S-expression parser reads KiCad 6/7/8/9 `.kicad_pcb` files safely without invoking external binaries or `eval`/`exec`. Symlinks, junctions, binary nulls, nesting deeper than 64 levels, and files larger than 20 MiB are rejected.

```sh
./cad electronics inspect examples/electronics/controller.kicad_pcb --json
```

Extracted features:

- **Board outline**: Derived from closed `Edge.Cuts` (`gr_rect`, `gr_line`, `gr_arc`, `gr_poly`) with positive `width_mm` and `depth_mm`, plus `thickness_mm` from `(general (thickness ...))` (default `1.6 mm`).
- **CAD coordinate normalization**: KiCad sheet Y grows downward; all coordinates convert to CAD bottom-left origin in mm (`x_rel = x - min_x`, `y_rel = max_y - y`, +X right, +Y up).
- **Mounting holes**: `np_thru_hole` pads or `MountingHole` / mechanical footprints with `drill >= 1.2 mm` (ignoring small `< 1.2 mm` connector alignment pins).
- **Edge connectors**: Footprints matching `J*`, `USB*`, `PWR*`, `CON*`, `HDMI*`, `ETH*` within `5 mm` of an `Edge.Cuts` boundary, reporting `edge` (`left`, `right`, `front`, `back`), `offset_mm`, `width_mm`, and `height_mm`. Explicit `(property "Height_mm" ...)` and courtyard bounds are used when present; conservative defaults are recorded in `assumptions`.

## 2. Generate a custom 3D enclosure

Create a parametric `custom` project directly from a `.kicad_pcb` file:

```sh
./cad electronics enclosure examples/electronics/controller.kicad_pcb my-box --profile generic-pla --json
./cad build my-box --json
./cad validate my-box --json
```

The generator builds an open-top tray (`shell`) with named `[parameters]`, internal cylindrical `standoff-*` bosses on the floor, concentric `hole-*` through bores, and side-wall `port-*` cutouts aligned to every detected edge connector. Wall thickness, floor thickness, and standoff outer diameter are checked against the selected printer profile (`line_width_mm * wall_lines` and `layer_mm * min_layers`) and bed envelope so `custom` geometry checks remain consistent.

## 3. Size copper traces (IPC-2221)

Compute minimum trace width, cross-sectional area, resistance, voltage drop, and Joule heat dissipation using the IPC-2221 empirical current equation $I = k \cdot \Delta T^{0.44} \cdot A^{0.725}$ ($k = 0.048$ external, $k = 0.024$ internal, $t = 1.378\text{ mil}\cdot\text{oz}$):

```sh
./cad electronics trace --current-a 3.0 --oz 1.0 --rise-c 10.0 --length-mm 40.0 --json
```

Copper resistivity is temperature-adjusted to $T_{\text{amb}} + \Delta T$ using $\alpha = 0.00393\text{ K}^{-1}$. Currents above 35 A, widths above 400 mil, or temperatures approaching FR-4 limits emit explicit warnings.

## 4. Circuit simulation and thermal coupling

The `circuit` study runs on validated `part`, `custom`, and `profile` projects using [circuit.toml](../examples/simulation/circuit.toml).

```sh
./cad simulate my-box --study circuit --init
./cad simulate my-box --study circuit --json
./cad simulate my-box --study circuit --check
```

- **DC operating point**: Solves linear MNA for `V`, `I`, `R`, `C`, and `L` networks with ground node `"0"`/`"gnd"`, verifying KCL residuals (`< 1e-9 A`) and Tellegen's power balance ($\sum P_{\text{passive}} + \sum P_{\text{sources}} = 0$ within `1e-9 W`).
- **AC small-signal sweep**: When reactive components (`C` or `L`) are present, solves $(G + j\omega C_{\text{mna}}) x = b$ over logarithmically spaced frequencies and reports passband gain and `-3 dB` bandwidth (`ac_sweep.csv` and `plot.svg`).
- **Thermal coupling**: Reports `total_heat_load_w` (total resistive dissipation in Watts) explicitly so steady heat load can be carried into enclosure thermal studies.
- **Optional `ngspice` cross-check**: Add `--native` to run `ngspice -b` on the generated `netlist.cir` (discovered via `CAD_NGSPICE` or `PATH`) and verify DC node voltages match MNA within `1e-4 V`.

## Limits

- S-expression parsing and generated enclosure cutouts rely on nominal board geometry and explicit or conservative connector dimensions; verify physical boards, connector plugs, and printer tolerances with a test print before production.
- Circuit MNA covers linear lumped `V/I/R/C/L` elements only; nonlinear semiconductors, transient surges, EMI, creepage, and board thermal spreading require separate verification.
