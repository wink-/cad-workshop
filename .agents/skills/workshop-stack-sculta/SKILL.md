---
name: workshop-stack-sculta
description: Verify Sculta 3D for prepared enclosure edits or exchange mechanical part layouts as checked STL, 3MF or exact STEP. Diagnose strict Pipe errors, dense flanges, missing rims and mesh_compiler fallback.
---

# Sculta 3D in CAD Workshop

Sculta is the optional `mesh_compiler` for prepared enclosure edits. Mechanical part exchange is also available directly through the adapter. A mesh rollout leaves the part build engine and wood generator unchanged.

## Check the runtime and evidence

Use `./cad` from the checkout or `.\cad.cmd` on Windows. Check `cad workspace show` first. Point `CAD_WORKSPACE` at an absolute, prepared disposable workspace for trials. Proofs and stage changes persist in the selected workspace.

```sh
cad stack rollout status --json
cad stack rollout status --probe --json
cad stack rollout prove mesh_compiler --backend sculta --json
```

The first command only discovers files. The probe runs the local CLI and checks OpenSCAD in WSL on Windows. A Sculta `.mjs` entry point needs Node.js. An unprobed WSL engine can have `available: null`. Keep the isolated OpenSCAD 2021.01 installation and package pins intact. Never fetch or install a missing runtime automatically.

In **Advanced Studio → Benchmarks → Adoption & Skills → Engine checks**, **Test Sculta 3D** runs the same synthetic plate proof. Inspect the exit status, `passed`, `comparison_basis` and `error`. A failed CLI check can still return JSON. Only `incumbent_vs_candidate` compares both compilers. Report `analytical_vs_candidate` when OpenSCAD provided no mesh. The plate check includes placement, winding, volume and four through-bores.

## Choose the exchange path

For a validated mechanical layout, use `workshop.adapters.sculta.export_layout` with a separate trial destination. Inspect the returned `checks` and compare `verified_bores` with the layout.

- **STEP or STP** — pass the nominal layout. Tagged cylinders preserve analytic bores. The staged file must reopen as one valid solid with the expected bounds, volume and circular rims on both faces. A rim can comprise contiguous arcs on one closed wire. A geometry failure permits one grouped-cut retry within the original timeout. Record `construction` and any `retry_reason`. Preserve the earlier export if both fail.
- **STL or 3MF** — pass the printable layout with the chosen profile correction. The mesh path uses `layout_to_pipe`, a 0.004 mm default chord and clockwise inner rims. A flange exceeding 32 holes including its center uses two adjoining sectors with seams between bolts. Keep the requested chord and the source limit of 128 KiB. Check bounds, signed volume, edge pairing and both bore rims.

For reviewed generic Pipe input, `export_pipe` checks the file and geometry without a target layout. A polygonal `extrude2d` circle can produce a faceted STEP bore. Keep generic output separate from an exact master.

```sh
sculta eval --dialect pipe --unit mm --strict --out out.stl model.sculta
```

Use explicit `z0=0` for a blank on the datum. For example, a through-cutter for a 5 mm plate can use `cyl(2.25, 7, segs=64, z0=-1, at=(x, y, 0))`. Use a single `for` clause per comprehension. The adapter rejects `import(`, `include(` and `read(` directives. Keep private paths and scripts local.

## Test a prepared enclosure

Follow [enclosure editing](../../../docs/enclosure-editing.md). Sculta cannot read SCAD. Each changed selector needs a reviewed `pipe_template` in the private `src/edit-profile.json` with the same numeric placeholders as the original. Inspect the full assembly after each change. Moving a vent can preserve both size and volume.

- In **shadow**, OpenSCAD supplies the saved geometry. Inspect Sculta parity, including the 0.01 mm bounds and 0.05% volume limits, vents and sampled overlap. Missing templates skip comparison.
- In **canary**, inspect the actual backend and fallback reason. A missing template, compile failure or failed inspection can return OpenSCAD geometry. Check for `proof_not_recorded`.
- In **promoted**, a missing template or failed Sculta check stops the edit. Preserve the saved version and diagnose the failure before retrying.

For an authorized transition, use `cad stack rollout set mesh_compiler --backend sculta --stage shadow` and select the requested stage. Canary needs a passing proof without fallback. Promotion needs three consecutive passes without fallback. Failure or fallback resets the streak. `cad stack rollout rollback mesh_compiler` restores OpenSCAD and retains history. A passing proof alone gives no authority to promote or approve a physical fit.

See [fabrication](../workshop-fabrication/SKILL.md), [tool review](../workshop-tool-review/SKILL.md) and [rollout rules](../../../docs/benchmarks.md#staged-slot-rollouts-strangler-mode).
