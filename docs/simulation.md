# Engineering simulation

Use studies to compare a defined load case or operating condition before buying stock or making a prototype. Run them locally against a checked design. On Windows replace `./cad` with `.\cad.cmd`.

## Try the reference cases

```sh
./cad example simulation
./cad example simulation --study structural --native
./cad example simulation --study optimization --native
```

The first command runs six studies in the pinned core. Open the printed `index.html` to see plots, inputs, results and limitations. Each run creates a new directory under `out/` using temporary projects. The other two commands use the Gmsh and CalculiX tools available with the verified [FreeCAD 26.3 deployment](freecad.md). They add offline interactive stress and displacement views. No desktop session or cloud compute is needed.

| Study and guide | Checked CAD input | Core calculation | Additional work with `--native` |
| --- | --- | --- | --- |
| [structural](simulation-structural.md) | part, custom or profile with flat ends at both X extremes | Rectangular gross section in bending or tension | Gmsh and CalculiX, two 3D meshes and force and moment balance |
| [optimization](simulation-optimization.md) | part of type plate | SciPy thickness threshold and discrete stock comparison, validated STEP trial | Compare the original and screened trial by finite elements |
| [motion](simulation-motion.md) | architecture, side-hinged door | Rotation under torque and viscous drag | Project Chrono rigid-body trajectory |
| [airflow](simulation-airflow.md) | part, one straight circular bore | Fully developed laminar flow and radial finite volumes | OpenFOAM axisymmetric passage and flux checks |
| [thermal](simulation-thermal.md) | architecture, net opaque exterior walls | Steady conduction through layers with surface films | Elmer FEM temperature field and heat flux |
| [energy](simulation-energy.md) | architecture, all levels conditioned | Hourly sensible heat balance for two synthetic days | EnergyPlus design days, verified areas and zone results |

## Use a project

For a fresh example select an unused project name. For existing work preserve the current source and settings. Rebuild only as needed.

```sh
./cad new part fixture --type plate --hardware M4
./cad build fixture
./cad validate fixture
./cad simulate fixture --study structural --init
```

Review `projects/fixture/src/structural.toml` before proceeding. The sample assumes solid aluminum and a 10 N force. Replace assumed material data and loads with defensible values. A printer profile controls CAD export checks and cannot establish the properties of a physical part. Run the study and check the latest result.

```sh
./cad simulate fixture --study structural --json
./cad simulate fixture --study structural --check
./cad simulate fixture --study structural --native --json
./cad simulate fixture --study structural --native --check
```

For a garage substitute a built architecture project and use `--study motion`, `thermal` or `energy`. The settings for each study are independent. Check that wall U-values, air temperatures, infiltration and operating conditions describe compatible scenarios before relating energy to heat flow.

- The default project study is `structural`. The default simulation example is `all`. Select a single study to require only that solver. The all-native example requires every solver and publishes only after every study succeeds.
- `--init` creates a new input and refuses to replace existing settings. These TOML files are included in normal source backups. Review them when moving between computers.
- `--json` prints the report location and machine-readable measurements. Read `warnings` even on successful runs. A check can pass with a limit exceeded, a questionable physical assumption or no suitable stock.
- `--check` validates the current CAD build and compares its exact revision, settings bytes and file hashes with the latest saved study of that type. Append `--native` to require a native result. A rebuild creates a new revision even if the dimensions match. Run again after changing any input. The check does not rerun physics, authenticate against deliberate replacement of all files, or certify a design.

## Native software

The core pins SciPy 1.18.1, already present in the CAD dependency set. No solver is installed by a simulation command. The separate native programs below were exercised on Linux. Use a trusted local installation and absolute overrides in your shell. Keep solver libraries and Python interpreters separate from the locked core. Follow the individual guides for setup, version constraints and supported inputs.

| Program used for the sample | Local selection |
| --- | --- |
| Gmsh 4.15.2 and CalculiX 2.23 | FreeCAD 26.3 package or PATH. Override with `CAD_GMSH` and `CAD_CCX` for standalone binaries. Gmsh needs OpenCASCADE and Netgen. |
| Project Chrono 9.0.1 | `CAD_PYCHRONO` points to a Python interpreter containing PyChrono |
| OpenFOAM v1912 | Source the solver environment. `CAD_OPENFOAM_BIN` selects a folder with blockMesh, checkMesh and icoFoam |
| ElmerSolver 26.2 | `CAD_ELMER_SOLVER` or PATH with the Elmer libraries configured |
| EnergyPlus 26.2.0 | `CAD_ENERGYPLUS` or PATH with the matching installation data |

An explicit native request fails on missing or invalid tools, solver errors or failed numerical checks. A previous successful study can still be present after a failed attempt. Confirm the new command succeeded and inspect its reported revision and time.

## Evidence and privacy

Each successful run publishes a separate `projects/NAME/out/sim-STUDY-…Z/` directory. Keep the directory together when reviewing offline.

| File | Contents |
| --- | --- |
| `index.html`, `plot.svg`, CSV tables | Review, assumptions, limits, charts and data for independent checks |
| `design.toml`, `study.toml` | Exact editable inputs used, including comments |
| `source.json` | Project, CAD revision, CAD export hashes, settings digest, application and Python versions, UTC time |
| `results.json` | Calculation method, units, numerical checks, warnings and method-specific details |
| `checks.json` | SHA-256 inventory of the study, including nested solver inputs and any 3D views |

Studies can reveal survey positions, private comments, part geometry and loads. They remain local. Keep the source CAD build with the record. Only use reviewed scripts and trusted solver binaries. Safety, manufacturability, service life, permitting and measured performance require independent assessment.
