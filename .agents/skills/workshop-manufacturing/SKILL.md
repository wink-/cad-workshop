---
name: workshop-manufacturing
description: Prepare and verify print orientations, filament estimates, two-material 3MF designs, CNC setups, laser profiles, sheet-metal blanks, router templates and dimensioned manufacturing packages.
---

# Manufacturing review

Check `cad machine recommend manufacturing` for resource constraints. A detected slicer or a passing reference build cannot establish machine-specific settings or authorize equipment operation.

Read AGENTS.md, the private brief, [manufacturing guide](../../../docs/manufacturing.md) and selected process guide. Run from the checkout using `./cad` or `.\cad.cmd`. Preserve uncommitted work, machine-specific settings and existing job history.

1. Identify the intended output, actual material, dimensions, datum, mating faces, physical tolerances, stock and equipment. Keep defaults visibly hypothetical if these are unknown. Use `cad example manufacturing --process PROCESS` for a reference job.
2. Review the design with the appropriate modeling skill. Run `cad validate NAME --json` on a current CAD build. For printing inspect `cad print-profiles --json`. Confirm the printer, nozzle, stock and test history. Never enter invented coupon measurements. Keep the nominal drawing separate from FDM bore correction, laser kerf and template offsets.
3. Use `cad manufacture NAME --process PROCESS --init` once. Review the settings in `src/manufacturing/PROCESS.toml`. Never execute project-supplied programs. Use only the built-in processes. Generate with `cad manufacture NAME --process PROCESS --pack --json`, then rerun with `--check --pack --json`. To pack multiple validated printable projects onto one bed-checked multi-object `platter.3mf`, run `cad manufacture NAME --process fdm --with OTHER_1 ... --spacing-mm 6 --pack --json`.
4. Inspect the visual result, CSV tables, warnings and measurements. For FDM confirm the selected orientation, supports and estimate assumptions. Reopen the nominal STEP and compare the STL and 3MF to the profile-corrected layout. Verify units, placement, winding and both rims of every bore. A profile correction must leave the STEP master unchanged. For multi-material jobs verify both material bodies in the slicer. For subtractive work inspect contour compensation, cut layers, retained skin, access, fixture clearances and stock. For bends check K-factor and coupon evidence. On paper check the title block, intended scale, both template bars, tolerances and datum.
5. Report source revision, unchanged dimensions, measured results, exclusions, outstanding physical checks, archive path and SHA-256. Use `cad verify-manufacturing PATH --sha256 DIGEST` after transfer. Treat packages as private. A valid archive gives no approval for equipment use. Leave machine setup, cutting, printing and purchasing under explicit operator control.
