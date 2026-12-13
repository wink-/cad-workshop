# Door motion with Project Chrono

How long does a door take to open under a steady torque? This study uses one side-hinged door from a checked [architecture project](architecture.md). It estimates the opening time, free-edge speed, kinetic energy and work dissipated by an idealized damper. The optional [Project Chrono](https://projectchrono.org/) run independently integrates a rigid body on a revolute joint.

## Try the garage

```sh
./cad example simulation --study motion
```

The garage's D02 door is a 1000 × 2150 × 44 mm rectangular proxy. At an assumed equivalent density of 330 kg/m³ its mass is 31.218 kg. A 12 N·m opening torque against 8 N·m·s/rad of viscous drag gives **1.863 seconds to 75°**, with an edge speed of **1.142 m/s** at that instant. The analytical drive work is 15.708 J. About 6.784 J remains as kinetic energy and 8.924 J goes into drag.

Use a built architecture project for a custom case. On Windows replace `./cad` with `.\cad.cmd`.

```sh
./cad simulate my-garage --study motion --init
```

Edit `projects/my-garage/src/motion.toml`. Choose a `door` ID from the built `openings.csv`. Overhead doors use different mechanisms and are excluded.

| Setting | Units and range | Interpretation |
| --- | --- | --- |
| `door_id` | Exact opening ID | Must match one door solid in `elements.csv` |
| `density_kg_m3` | 10–2500 kg/m³ | Equivalent density of the whole leaf |
| `drive_torque_nm` | 0.01–500 N·m | Constant positive torque about the hinge |
| `drag_nm_s_per_rad` | 0–500 N·m·s/rad | Torque opposing motion per unit angular speed |
| `target_deg` | 1–120° | Angle at which to report the response |

A measured mass divided by the proxy volume in cubic metres gives an equivalent density. A force perpendicular to the leaf at the handle gives torque equal to force in newtons times distance from the hinge in metres. The study assumes the torque stays constant as the door opens.

```sh
./cad simulate my-garage --study motion --json
./cad simulate my-garage --study motion --check
```

Inspect `plot.svg` and `motion.csv`. Each run gives 201 samples with analytical time, angle, speed, acceleration, free-edge midpoint coordinates in the drawing's XY system, drive work and kinetic energy. Native runs add Chrono angle, speed and pin drift at the same times. The plan trace follows the design's hinge end and swing direction. The pivot passes through the middle of the closed proxy's thickness.

## Optional native comparison

Use a separate Python environment with the [official Project Chrono package](https://anaconda.org/projectchrono/pychrono). The similarly named PyPI distribution is unrelated. For a platform with matching Conda builds, create an isolated environment and locate its interpreter.

```sh
conda create -n cad-chrono -c projectchrono -c conda-forge python=3.12 pychrono=9.0.1
conda activate cad-chrono
python -I -c "import sys, pychrono.core as c; print(sys.executable, c.ChSystemNSC)"
```

Set `CAD_PYCHRONO` to that interpreter's absolute path. On Linux or macOS use `export CAD_PYCHRONO="$CONDA_PREFIX/bin/python"`. In PowerShell use `$env:CAD_PYCHRONO = "$env:CONDA_PREFIX\python.exe"`. The fallback searches PATH for `pychrono-python`, `python3` and `python` in order.

```sh
./cad example simulation --study motion --native
./cad simulate my-garage --study motion --native
```

Every study also emits `chrono-input.json` and `chrono_door.py`. From an unchanged study output directory, with the Chrono environment active, run `python -I chrono_door.py` to print the native trajectory in SI units. The Workshop's native command always runs its packaged driver in a private working directory. The driver uses the CPU dynamics core. It needs neither graphics nor a scene file.

Linux verification used the native core from the official `linux-64/pychrono-9.0.1-py312hf1de3a3_6104.conda` build in an isolated CPython 3.12 environment. The archive SHA-256 was `898231249db70fe6682600508073a77ec71f7bd5e168b7035c3f28268ec3eb50`. Chrono reached 75.0162° at the analytical endpoint of the sample. Solver version and numerical errors are recorded for each native run. Availability of the full Conda dependency set varies by platform.

## Model and checks

A uniform rectangular leaf of width `w` and thickness `d` has inertia `I = m(w²/3 + d²/12)` about its ideal edge hinge. The motion starts at rest with `I dω/dt = T − cω`. Gravity creates no moment about the vertical pin. For nonzero drag, speed is `ω = T/c × (1 − exp(−ct/I))`. Integrating gives angle, and bisection finds the first target crossing. At zero drag the time is `sqrt(2 I θ / T)` with θ in radians. Independent numerical integration of `cω²` checks the work balance.

Chrono uses the leaf's **center-of-mass inertia**, an offset vertical revolute joint and an updated drive-minus-drag torque each step. The comparison requires a maximum angle discrepancy within 0.1% of target, speed discrepancy within 0.5% of final analytical speed and hinge drift within 0.01% of leaf width. Runs are bounded to 300 s of modeled time, at most 2000 damping time constants and 10,000–400,000 native steps.

**Treat the results as a free-swing estimate.** The rectangular door proxy can include rough-opening allowances. A hollow or glazed leaf can have different inertia even at the same mass. Confirm the actual hinge offset, mass distribution and closer behavior. There is no modeled stop or latch at the target, and no collision, clearance, wind, hinge load or safety assessment.
