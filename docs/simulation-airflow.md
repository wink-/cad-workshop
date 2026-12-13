# Airflow through a nominal bore

Estimate how much dry air would pass through one open bore **if it were a
fully developed segment of a straight tube**. This is useful for comparing
diameters, tolerances and lengths under identical conditions. A short spacer
or plate discharging into a room can have large entrance and exit losses.
Measure the assembled system before choosing hardware or operating conditions.

## Try the M4 spacer

```sh
./cad example simulation --study airflow
```

The example uses a 4.5 mm bore, a 10 mm length and a frictional pressure
difference of 0.05 Pa. At 20 °C and 101325 Pa absolute, the expected rate is
**0.16650 L/min** with a mean speed of 0.17448 m/s and Reynolds number 52.13.
At the lower and upper diameter limits of 4.4 and 4.6 mm the estimates are
0.15218 and 0.18180 L/min. The length is only 2.22 diameters, so the short
passage warning is intentional.

## Study a part

```sh
./cad new part vent-sleeve --type spacer --hardware M4
./cad build vent-sleeve
./cad simulate vent-sleeve --study airflow --init
# Review projects/vent-sleeve/src/airflow.toml and select a bore.
./cad simulate vent-sleeve --study airflow
./cad simulate vent-sleeve --study airflow --check
```

The study takes its dimensions from the verified catalog part. Choose a row
from the latest build's `bores.csv`. The bore ID, nominal diameter, position,
part height and both circular rims in `model.step` must agree. A compensated
print mesh can differ from the design. Use a measured diameter to revise the
design if needed, then rebuild and rerun. Check the selected row again after
changing the part layout. A standard M4 flange has a 20 mm center bore.
For that opening, use `bore_id = 1` and `pressure_drop_pa = 0.0005` to stay
within the laminar regime. OpenFOAM gives 1.08235 L/min for this example.

| Input | Meaning | Limits |
| --- | --- | --- |
| `bore_id` | One-based ID in the bore schedule | Integer, actual row with diameter 0.1–100 mm |
| `pressure_drop_pa` | Upstream minus downstream pressure along this segment | 0.000001–1000 Pa and ≤1% of absolute pressure |
| `outlet_absolute_pressure_pa` | Downstream absolute pressure used for density | 50000–200000 Pa |
| `air_temperature_c` | Constant dry-air temperature | −30 to 80 °C |

The assumptions require Reynolds number ≤1000 and centerline Mach number
≤0.1 at all scheduled diameter limits. The generated case is capped at
10000 time steps even when the external solver is disabled. Reduce the
pressure difference if the study exceeds these limits.

Read `index.html` in the new study directory. The two panels in `plot.svg`
show the parabolic velocity profile across the diameter and pressure along
the axis. `velocity.csv` compares radial samples to the exact solution.
`pressure.csv` gives pressure relative to the outlet. `sensitivity.csv`
varies only the diameter at fixed frictional pressure difference, using any
acceptance band in the bore schedule. `results.json` records the inputs
derived from CAD, physical properties, grid checks and native comparisons.

## Calculation and checks

All equations use SI units. With absolute temperature T in kelvin, density
is p / (287.05 T), sound speed is √(1.4 × 287.05 T), and Sutherland's law
gives dynamic viscosity μ = 1.716 × 10⁻⁵ (T / 273.15)¹·⁵ × 384.15 / (T + 111)
in Pa s. The fluid properties remain constant along the segment.

For radius R, length L and pressure difference Δp, the Hagen–Poiseuille
solution gives mean speed U = Δp R² / (8 μ L), flow Q = π R² U and axial
speed u(r) = 2 U (1 − r²/R²). Doubling the diameter at fixed Δp and length
multiplies Q by 16 while the assumptions hold. Wall shear is Δp R / (2 L).
The study also recovers Δp using the Darcy friction factor 64/Re.

A separate radial finite-volume calculation balances the pressure gradient
against viscous shear in 24 and 48 annuli with axis symmetry and a stationary
no-slip wall. Speeds must decrease away from the axis, momentum must balance,
the fine-grid flow error must stay below 0.1% and the error ratio must be
between 3.95 and 4.05 on refinement.

## Optional OpenFOAM run

The core calculation always writes a complete `openfoam/` case. To solve it
automatically, load a trusted OpenCFD OpenFOAM environment containing
`blockMesh`, `checkMesh` and `icoFoam`. The tested build is OpenFOAM v1912
from [Debian's openfoam package](https://packages.debian.org/trixie/openfoam).
Use a Linux shell or run the workshop and solver together inside WSL. For
a standard Debian 13 installation, the following configures the shell.

```sh
sudo apt install openfoam
export WM_PROJECT_DIR=/usr/share/openfoam
export FOAM_ETC="$WM_PROJECT_DIR/etc"
export CAD_OPENFOAM_BIN=/usr/bin
./cad example simulation --study airflow --native
./cad simulate vent-sleeve --study airflow --native
./cad simulate vent-sleeve --study airflow --check --native
```

`CAD_OPENFOAM_BIN` is optional. Set it to the absolute directory containing
all three binaries or let the workshop search PATH. Use a writable `TMPDIR`
without spaces. Each native run regenerates the numeric case in an isolated
temporary directory. The mesher and checker each get 30 seconds, and the
solver gets 90 seconds. The retained case contains the seven input files.
To inspect full time directories, copy the case elsewhere and run `blockMesh`,
`checkMesh` and `icoFoam` from that copy. Changing the stored study invalidates
its integrity check.

The generated case models a 4° wedge with 24 radial cells, one angular cell
and six axial cells. Pressure is fixed at both ends in kinematic units
(Δp / density at the inlet, zero at the outlet). Velocity has zero normal
gradient there and starts from rest. The run advances for four radial
diffusion times R²/ν. The area of the planar wedge is R² sin(2°) cos(2°).
Dividing the face flux sum by that area and multiplying by π R² recovers
full-bore flow. Native output includes `native-velocity.csv` and
`native-pressure.csv` with samples averaged along the other axis.

The mesh must pass `checkMesh`. Every Courant number must be below one.
The reader checks field units, counts and finite values at the requested
times. The following limits apply to the native solution.

| Comparison | Maximum error | Reference |
| --- | ---: | --- |
| Integrated outlet flux | 1% | Analytic flow |
| Inlet and outlet imbalance | 0.001% | Analytic flow |
| Axial velocity profile | 1% | Peak speed |
| Transverse speed components | 0.1% | Peak speed |
| Pressure along the bore | 0.1% | Pressure drop |
| Velocity change from half-time to final time | 0.01% | Peak speed |

OpenFOAM computed **0.16644 L/min** for the example, within 0.036% of the
analytic result. This comparison checks the idealized equations. It excludes
obstructions, neighboring bores, printed roughness, leaks, entry development,
external volumes and pressure losses outside the straight passage.
