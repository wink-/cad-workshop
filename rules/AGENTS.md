---
trigger: always_on
alwaysApply: true
description: Core CAD Workshop workflow, verification, units, and privacy invariants.
---

# CAD Workshop Agent Rules

- **Verify station capabilities first**: run CLI commands from the CAD Workshop checkout (`./cad` on Linux/macOS, `.\cad.cmd` on Windows), starting with `./cad status --json` (or `station_profile` over MCP), before selecting workflows. Never assume optional desktop tools (FreeCAD, Blender, PrusaSlicer, KiCad CLI, ngspice) are installed or run app installers without an explicit user request.
- **Keep one editable master**: edit `projects/<name>/design.toml`, `src/*.toml`, or native CAD masters (`FreeCAD`, `DXF`, `IFC`). Never patch generated artifacts inside `out/` or personal `.cad/catalog.sqlite3` ledgers.
- **Preserve units and datums**: use millimeters (`25.4 mm/in` at unit boundaries), record coordinate datums explicitly, and keep nominal STEP geometry separate from physical tolerances and printer diameter corrections.
- **Rebuild, validate, and review every edit**: run `./cad build <name> --json`, `./cad validate <name> --json`, and `./cad review <name> --json` (plus `./cad compare <name>` with `--lock` on fixed interfaces). Reopen checked exports rather than trusting screenshots alone.
- **Always show a visual preview after building**: whenever a project is built or updated, open `open_3d_viewer` / `get_3d_preview` via MCP (when supported by the client) or render an inline `generative_ui` interactive 3D preview from the verified build outputs (`panels.csv`, `cut-list.csv`, or `.glb`/`.stl`), and note `./cad view <name>` (or `./cad start --project <name>`) for full browser inspection.
- **Verify external specs and model tool keep-outs**: check `./cad arsenal search "<query>" --json` first for saved hardware/machines, separate manufacturer-published specs from third-party/AI web estimates, run physical sanity checks on web dimensions (e.g., packaged/guard height vs. base-to-tabletop height), record unpublished mating specs in `missing_for_cad` rather than hardcoding guesses, and model the target tool's full *overall* keep-out envelope (frame, rails, controls, dust ports)—not just its tabletop—before claiming fit.
- **Never fabricate physical or safety claims**: digital geometry, mesh checks, and analytical/FEA/circuit screening cannot verify physical fit, printer calibration, structural capacity, electrical safety, or building code compliance. Report active assumptions and required physical checks.
- **Protect private workspaces and Git**: keep `projects/`, `profiles/local/`, ledgers, backups, credentials, and personal home/user paths out of tracked files and public outputs. Check `git status` and preserve uncommitted work.
