# Cantilever stress and displacement

Use this study to estimate how far a part bends under an end load, inspect the stress around holes and compare two mesh sizes. It supports one solid in a `part`, `custom` or `profile` project. The X axis runs from the clamped end to the loaded end. Each end needs a flat face normal to X at the extreme of the solid. Rotate the design and rebuild if necessary.

## Try the reference plate

Run from the workshop directory. On Windows use `.\cad.cmd` in place of `./cad`.

```sh
./cad example simulation --study structural
./cad example simulation --study structural --native
```

The first command needs only the core environment. It calculates a rectangular beam estimate and generates native solver inputs. The second command solves the actual nominal STEP solid with [Gmsh](https://gmsh.info/) and [CalculiX](https://www.calculix.de/). It requires both tools.

To install the bundled tools, see the [FreeCAD guide](freecad.md) and run `./cad apps bim --install`. Solver discovery checks explicit `CAD_GMSH` and `CAD_CCX` overrides, the verified FreeCAD 26.3 installation and the system PATH. Set each override to the absolute path of a trusted executable. Use `gmsh -info` to check that the build includes OpenCASCADE and Netgen. Use `ccx -v` to check CalculiX. A failed native run stops before publication.

## Study an editable part

```sh
./cad new part mount --type plate --hardware M4
./cad build mount
./cad simulate mount --study structural --init
```

Edit `projects/mount/src/structural.toml` before running the study. The [starter file](../examples/simulation/structural.toml) contains example properties for a homogeneous aluminum plate. The printer profile does not set these properties. A printed shell, sparse infill or layer bond can behave very differently.

| Input | Default | Meaning |
| --- | ---: | --- |
| `material` | 6061-T6 aluminum | Descriptive label. Supply the matching properties separately. |
| `young_mpa` | 69000 | Young's modulus in N/mm² |
| `poisson_ratio` | 0.33 | Lateral strain coupling in the 3D model |
| `yield_mpa` | 240 | Stress threshold for the yield warning |
| `load_n` | 10 | Positive total force in newtons, distributed across the entire planar X-max end |
| `direction` | `"-z"` | Downward bending. Use `"+x"` for tension. |
| `displacement_limit_mm` | 0.5 | Allowed mean travel along the force on the loaded face |
| `mesh_mm` | 4 | Coarse target size in mm |
| `refinement` | 0.7 | Fine size multiplier, from 0.4 through 0.9 |

```sh
./cad simulate mount --study structural --json
./cad simulate mount --study structural --native --json
./cad simulate mount --study structural --check --native --json
```

Open the returned `index.html` in the latest `projects/mount/out/sim-structural-…Z/` revision. The last command checks the saved files, settings and source revision. It requires that the latest result came from a native solve. Changing a load or material requires a new study. Changing geometry requires a new build and study.

## Read the results

* `beam.csv` samples 41 stations from the clamp. `plot.svg` compares the gross-section curves with the fine mesh's local maxima in 40 distance intervals when available. The plotted local displacement can exceed the reported mean displacement.
* `model.html` in native results shows the fine mesh, its boundary conditions and displacement or stress. The greatest nodal displacement magnitude includes all three components. The tip metric instead averages the displacement component along the force over the loaded face. Use a solver ID to locate a specific element.
* `hotspots.csv` ranks up to 25 elements by each element's largest sampled von Mises stress. Each row identifies the corresponding integration point, undeformed XYZ in mm and six global stress components in MPa. Element, node and integration point IDs start at one. Compare positions across meshes because IDs can change.
* `reactions.csv` lists the three support force components at each fixed node for the fine mesh. The summary reaction is positive opposite the applied force.
* `refinement.csv` records both mesh sizes, node and element counts, quality, volume, end areas, displacements, stress and equilibrium residuals. Relative change uses the finer result as the denominator. A warning flags changes over 2% in mean travel or 10% in peak stress.
* `results.json` includes the versioned method, checks, warnings and demand ratios. Yield ratio is sampled stress divided by the supplied yield strength, or nominal stress divided by yield for the beam estimate. Displacement ratio divides mean travel by its limit. A ratio below one says only that this model's value lies below that input limit.
* To reproduce a solve, read `reproduce.md` and inspect `shape.step`, `mesh_case.json`, `coarse.geo`, `fine.geo` and `mesh_to_inp.py`. Work in a disposable copy to preserve the saved hashes. Native results also include both CalculiX input decks, `coarse.inp` and `fine.inp`.

## Mechanical model and checks

The independent beam calculation uses the STEP bounding box, with length L along X, breadth b along Y and thickness h along Z. It fills every hole and corner cutout. For end force F, modulus E, area A = bh and second moment I = bh³/12, the bending estimate gives FL³/(3EI) travel and FLh/(2I) maximum nominal normal stress. Axial tension gives FL/(EA) travel and F/A stress. Treat this as a scale check for slender, prismatic parts. It omits shear deformation, three-dimensional constraint effects and stress concentration.

The native run meshes the checked nominal solid twice with straight-sided quadratic tetrahedra (C3D10). Curved surfaces become facets. Gmsh refines boundaries by curvature and optimizes the mesh with Netgen. Every displacement component on the planar X-min end is fixed. Under uniform end traction the quadratic triangular basis gives one third of each triangle's load to each midside node and zero to its corners. The same area weights give the mean tip travel. A 10 N input always means 10 N total, even after refinement.

The bridge checks positive element volumes, midside positions, mesh extents, end areas and volume against STEP. Volume and both end areas must each agree within 2%. Minimum tetrahedron mean ratio must exceed 0.02, with a warning below 0.15. Each mesh is limited to 90,000 nodes and 45,000 elements. Increase `mesh_mm` for oversized requests. Use a different local mesh strategy in an independent solver if this leaves thin sections unresolved.

The parser checks every displacement, support reaction and four stress integration points per element. It verifies the clamp and balances both forces and moments in 3D, using the mean support position as the moment origin. Force residual must be at most 0.01% of the applied force. Moment residual must be at most 0.02% of force times the distance from that origin to the load centroid. Both checks run on both meshes.

### Benchmarks

A Linux run with Gmsh 4.15.2 and CalculiX 2.23 gave these results on the 80 × 50 × 5 mm M4 reference plate under 10 N downward. Mesh details and local stress can vary by version and platform.

| Method | Elements | Tip travel (mm) | Stress (MPa) |
| --- | ---: | ---: | ---: |
| Gross section | — | 0.04749 | 3.84 nominal |
| 4 mm target | 5,105 | 0.04838 | 6.66 von Mises |
| 2.8 mm target | 10,303 | 0.04850 | 6.88 von Mises |

The finer mesh gave a 10.0000002 N opposing reaction. Travel changed by 0.24% and peak stress by 3.29%. The peak occurred near a hole, at approximately (−30.17, −12.72, 0.18) mm.

The [reference tests](../tests/test_sim_structural.py) also use a solid 80 × 10 × 5 mm beam with E = 69,000 MPa, zero Poisson ratio and a 10 N load. The transverse solve gave 0.23799 mm against the 0.23745 mm slender beam estimate. A separate tension case recovered 0.000231884 mm and 0.200 MPa. Zero Poisson ratio removes lateral constraint effects from that uniform tension check.

### Engineering limits

Two meshes measure sensitivity. They cannot establish convergence. Investigate sharp corners, holes and abrupt restraints. A mathematical stress singularity can grow under refinement even when displacement stabilizes. The report flags peaks within one thickness of either end, capped at 20% of span, and reports an interior peak separately when available. This screen cannot identify every singularity.

The study assumes small displacement, static loading and homogeneous isotropic linear elasticity. It omits fastener contact, preload, self-weight, buckling, fatigue, plasticity, print orientation and safety factors. Check the actual attachments, material properties, load cases, manufacturing variation and required design factors independently before relying on a result.
