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
- **Never fabricate physical or safety claims**: digital geometry, mesh checks, and analytical/FEA/circuit screening cannot verify physical fit, printer calibration, structural capacity, electrical safety, or building code compliance. Report active assumptions and required physical checks.
- **Protect private workspaces and Git**: keep `projects/`, `profiles/local/`, ledgers, backups, credentials, and personal home/user paths out of tracked files and public outputs. Check `git status` and preserve uncommitted work.
