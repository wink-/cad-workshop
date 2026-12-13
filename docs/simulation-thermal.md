# Steady heat transfer through exterior walls

Use the thermal study to compare opaque wall assemblies at one pair of indoor and outdoor air temperatures. It reads the validated [architecture](architecture.md) schedules and computes signed heat flow, face temperatures and thermal resistance. The optional [Elmer](https://github.com/ElmerCSC/elmerfem) run solves the same boundary conditions with finite elements and checks the result independently.

## Run a study

Run from the checkout. On Windows use `.\cad.cmd` in place of `./cad`. Try `./cad example simulation --study thermal` for an isolated garage example. For an existing architecture project named `garage`, start with a current build.

```sh
./cad build garage
./cad simulate garage --study thermal --init
```

Edit `projects/garage/src/thermal.toml`. Run `--init` once. Review the assumed conductivities against the wall specification, then calculate and verify the saved study.

```sh
./cad simulate garage --study thermal --json
./cad simulate garage --study thermal --check
```

A wall or opening edit requires a new CAD build. A change to the thermal settings requires a fresh simulation. The verification command checks the published files, settings and CAD revision. Re-run the study to repeat the computation.

## Example inputs

All six settings are required in [thermal.toml](../examples/simulation/thermal.toml). They apply to every exterior wall at every level.

| Setting | Example | Meaning |
| --- | ---: | --- |
| `inside_air_c` | 20 | Indoor air temperature in °C |
| `outside_air_c` | −10 | Outdoor air temperature in °C |
| `inside_film_w_m2k` | 8 | Indoor surface heat transfer coefficient in W/(m² K) |
| `outside_film_w_m2k` | 25 | Outdoor surface heat transfer coefficient in W/(m² K) |
| `substrate_w_mk` | 0.13 | Effective conductivity of the remaining wall depth in W/(m K) |
| `insulation_w_mk` | 0.04 | Effective conductivity of the insulation in W/(m K) |

The study accepts finite numerical temperatures from −100 to 100 °C, film coefficients from 0.1 to 500 W/(m² K) and conductivities from 0.001 to 500 W/(m K). These are study input bounds. Verify the actual material properties and appropriate film coefficients for your conditions.

## How the geometry drives the result

The study checks each exterior row of `walls.csv` against its length times height minus rough openings from `openings.csv`. It excludes partitions and uses the projected **net exterior face area**. Insulation thickness comes from the [finish schedule](architecture-services.md) in `finishes.csv`. Purchasing allowances and material waste never enter the calculation.

The model places the insulation on the outside, with the remaining depth represented by one homogeneous inner substrate. Both layers are continuous. An omitted insulation schedule produces a warning and uses substrate conductivity throughout that level. Full-depth insulation uses a single layer. Changing the layer order would change interface temperatures, even with the same overall resistance.

For each distinct assembly, resistance per unit area in m² K/W is the sum of the two surface-film resistances and the solid layers. Convert thicknesses to metres before dividing by conductivity.

```text
R = 1/h_inside + thickness_substrate/k_substrate + thickness_insulation/k_insulation + 1/h_outside
U = 1/R
Heat flux (W/m²) = U × (T_inside − T_outside)
Heat flow (W) = sum of each wall's net area × its heat flux
```

Positive heat flow is outward. A warmer exterior reverses its sign. Equal air temperatures give zero flow and leave the U-value unchanged.

**Garage check.** The example has 168.154 m² of opaque exterior walls. Its 180 mm wall includes 100 mm of insulation. With the sample inputs, R is 3.28038 m² K/W and U is 0.30484 W/(m² K). At a 30 K temperature difference the predicted flux is 9.14527 W/m² and the total is about **1.538 kW outward**. The indoor face is about 18.86 °C.

## Read the result

Open the reported `index.html` in the new study directory. The chart shows the assembly with the largest area. Dashed surface-film spans are schematic. Solid layers use proportional thicknesses.

| File | Use |
| --- | --- |
| `wall-heat.csv` | Match every exterior wall ID to its area, assembly, heat flow and face temperatures. |
| `resistances.csv` | Compare the resistance share and temperature drop of each film and layer. |
| `temperatures.csv` | Inspect calculated temperatures by node. The optional native run adds Elmer temperatures and differences. |
| `wall-01/wall.sif` and `wall-01/mesh/` | Reproduce a finite element case. Each distinct depth and insulation combination gets its own folder. |

## Cross-check with ElmerSolver

Use the free [official Elmer distribution and build instructions](https://github.com/ElmerCSC/elmerfem/blob/devel/README.adoc) for your OS. The project lists Windows installers, the [Ubuntu packages](https://launchpad.net/~elmer-csc-ubuntu/+archive/ubuntu/elmer-csc-ppa) and macOS build instructions. Install the solver and heat equation library together. Put `ElmerSolver` on PATH or set the local environment variable `CAD_ELMER_SOLVER` to its absolute executable path. Verify that `ElmerSolver -v` works in the same shell. The adapter has been tested with ElmerSolver 26.2 on Linux.

```sh
./cad example simulation --study thermal --native
./cad simulate garage --study thermal --native
./cad simulate garage --study thermal --native --check
```

The normal calculation also generates all solver inputs. To run them manually, copy a complete `wall-01` directory into a separate working folder and run `ElmerSolver wall.sif` there. This preserves the checked study.

The 2D strip is 100 mm high. Each layer has four bilinear quadrilaterals through its thickness and two vertically. The top and bottom edges are adiabatic. Indoor and outdoor faces exchange heat through the specified films. The temperature profile is piecewise linear, so the interface-aligned elements can represent the exact solution for these assumptions.

The adapter expects a single ASCII 3 temperature field in the original node order. It checks all nodes to 0.0001 K and compares both film fluxes and each layer's conductive flux with the resistance model. The flux tolerance is 0.0001 W/m² plus 0.001% of the absolute reference flux. It integrates the outdoor film flux along the strip and scales the average by net wall area for the Elmer total. A missing solver, timeout, incompatible result or failed comparison stops the native study.

**Limits.** The study omits windows, doors, roof infill, roofs, floors, thermal bridges, framing paths, infiltration, solar gains, moisture and thermal storage. Solver agreement checks the idealized model. Whole-building loads, condensation risk, HVAC sizing, material suitability and code compliance require separate analysis.
