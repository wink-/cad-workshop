---
name: workshop-fabrication
description: Model custom printable solids or woodworking projects with hardware, joinery and printable patterns, and plan sheet or lumber purchases, cuts and labels in CAD Workshop.
---

# Fabrication

Read AGENTS.md, the project brief and the guide for the requested job. Inspect Git state first. Respect project privacy. Use `./cad` on Linux or macOS and `.\cad.cmd` on Windows.

- For a custom solid read docs/custom.md. Record datum, envelope, fit and printer assumptions. Use `cad new custom NAME` and edit design.toml. Try a named parameter with `cad custom NAME --set width=108 --json` when width exists. Keep feature IDs stable. Use the catalog workflow when calibrated fastener correction is needed.
- For the existing panel cabinet workflow read docs/cabinet.md. Use `cad new cabinet NAME`. Check clear widths, shelf elevations, measured thickness, joint details, pin geometry, grain and anti-tip restraints. For a building use the building skill before planning lumber.
- Run `cad build NAME --json`, `cad validate NAME --json` and `cad review NAME --json`. Inspect review.svg and the 3D view, and present an interactive 3D preview to the user (`open_3d_viewer` / `get_3d_preview` over MCP when available, or an inline `generative_ui` 3D preview built from verified outputs). Compare fixed dimensions against the prior revision. Record unresolved fits. For custom prints review print.md, unsupported geometry and slicing on the actual machine.
- For cuts read docs/cutting.md. Confirm stock sizes and actual prices, kerf and trim. Run `cad cut NAME --json` and `cad cut NAME --check --json`. Review maps and reconcile shop.csv with source IDs and grain constraints before using labels. State waste, cost basis and exclusions. Do not promise optimality, order stock or operate machinery.


## Woodworking

1. Read docs/wood.md and select a family from docs/furniture.md or docs/joinery.md. Start `cad new wood NAME --family FAMILY`. Record actual stock dimensions, grain and design loads, supplier hardware, working clearances and price sources. Keep example prices identified.
2. Build, validate and review. Reconcile solid IDs with panels.csv and cut-list.csv, the bores and pockets in machining.dxf with operations.csv and fitting locations with hardware.csv. Show an interactive 3D preview (`open_3d_viewer` / `get_3d_preview` or an inline `generative_ui` 3D preview from `panels.csv` and `cut-list.csv`) alongside the exploded model and assembly.pdf. Check movement, joinery, anchorage and structural capacity separately.
3. Follow docs/wood-cutting.md. Recheck the plan and shopping.csv with current supplier rates and allowances. Report board length, sheet area and hardware quantities separately.
4. Read docs/templates.md before `cad templates NAME --piece ID`. Match the revision, selected face, datum and inward depth. Verify both 100 mm scale bars on the actual print, check registration and test the fit in scrap. Keep the physical steps open until the user verifies them.
