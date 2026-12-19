---
name: workshop-electronics
description: Inspect KiCad .kicad_pcb files, generate custom 3D enclosures with mounting standoffs and edge cutouts, size copper traces per IPC-2221, and run MNA or ngspice circuit studies.
---

# Electronics, PCB enclosures, and circuit simulation

Work from the repository root with `./cad` (or `.\cad.cmd` on Windows). Treat every `.kicad_pcb`, netlist, and thermal/current assumption as unverified until measured against the physical board, actual connector datasheets, and printer profile.

1. Use a regular, unlinked board file. If a shared file is rejected, confirm its identity and preserve the master before inspecting a private standalone copy. Run `./cad electronics inspect <pcb> --json`. Confirm the board outline (`Edge.Cuts`) is closed, check board thickness, verify the normalized bottom-left (+X right, +Y up) mounting hole coordinates, and inspect edge connector offsets, widths, and `Height_mm` assumptions.
2. **Generate and validate the enclosure**: Run `./cad electronics enclosure <pcb> <name> --profile <profile> --json`. Inspect `projects/<name>/design.toml` and `brief.md`, then run `./cad build <name> --json` and `./cad validate <name> --json`. Review `review.svg`, `model.html`, and `print.md` for standoff clearance, corner wall margins, and connector plug clearance. Compare every hole center to its standoff from the same datum. Recheck cable insertion and any lid vents with the cover installed, even if the enclosure size and volume are unchanged.
3. **Size high-current traces**: Run `./cad electronics trace --current-a <A> --oz <oz> --rise-c <dT> --length-mm <mm> [--internal] --json` for power rails. Verify trace widths, IR drop, and heat dissipation against IPC-2221 chart limits (`<= 35 A`, `<= 400 mil`, `<= 100 C` rise).
4. **Simulate DC operating point, AC response, and heat load**: Add `src/circuit.toml` to a built `part`, `custom`, or `profile` project via `./cad simulate <name> --study circuit --init` and run `./cad simulate <name> --study circuit --json` (add `--native` when `ngspice` is installed). Pass `total_heat_load_w` from `results.json` into enclosure thermal reviews, and verify component power dissipation (`limit_mw`) and `-3 dB` filter bandwidth on physical hardware before fabrication.
