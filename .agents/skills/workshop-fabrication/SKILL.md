---
name: workshop-fabrication
description: Build custom solids and wood projects, check moving carts, hinges, caster and latch interference, and plan stock, cuts, templates and labels.
---

# Fabrication

Read AGENTS.md, the project brief and the guide for the requested job. Inspect Git state first. Respect project privacy. Use `./cad` on Linux or macOS and `.\cad.cmd` on Windows.

- For a custom solid read docs/custom.md. Record datum, envelope, fit and printer assumptions. Use `cad new custom NAME` and edit design.toml. Try a named parameter with `cad custom NAME --set width=108 --json` when width exists. Keep feature IDs stable. Use the catalog workflow when calibrated fastener correction is needed.
- For the existing panel cabinet workflow read docs/cabinet.md. Use `cad new cabinet NAME`. Check clear widths, shelf elevations, measured thickness, joint details, pin geometry, grain and anti-tip restraints. For a building use the building skill before planning lumber.
- Run `cad build NAME --json`, `cad validate NAME --json` and `cad review NAME --json`. Inspect review.svg and the 3D view, and present an interactive 3D preview to the user (`open_3d_viewer` / `get_3d_preview` over MCP when available, or an inline `generative_ui` 3D preview built from verified outputs). Compare fixed dimensions against the prior revision. Record unresolved fits. For custom prints review print.md, unsupported geometry and slicing on the actual machine.
- For cuts read docs/cutting.md. Confirm stock sizes and actual prices, kerf and trim. Run `cad cut NAME --json` and `cad cut NAME --check --json`. Review maps and reconcile shop.csv with source IDs and grain constraints before using labels. State waste, cost basis and exclusions. Do not promise optimality, order stock or operate machinery.

## Woodworking

1. Read docs/wood.md and select a family from docs/furniture.md or docs/joinery.md. Start `cad new wood NAME --family FAMILY`. Prefer `[params]` linked height/layout formulas, native `units = "in"` (or `"mm"`), `stock_preset` profiles (e.g. `us-ply-nominal`, `us-ply-23-32`), and explicit `[[keepouts]]` (distinguish `mode = "both"` for fixed tool bodies/ports from `mode = "deployed"` for removable hoses/workpieces). Whenever modeling folding wings, pair `bracket_positions` with `bracket_arm_height` so `cad validate` verifies solid wood backing. Record actual stock dimensions, grain and design loads, supplier hardware, working clearances and price sources. Keep example prices identified.
2. Edit `design.toml` directly and run `cad build NAME --json`, `cad validate NAME --json`, and `cad review NAME --json` (letting `cad view` auto-reload rather than driving the browser `POST /api/rebuild` drawer programmatically). Reconcile solid IDs with panels.csv and cut-list.csv, the bores and pockets in machining.dxf with operations.csv and fitting locations with hardware.csv. Show an interactive 3D preview (`open_3d_viewer` / `get_3d_preview` or an inline `generative_ui` 3D preview from `panels.csv` and `cut-list.csv`), and run `cad view NAME` for the live-reloading HTML shop packet (inline `review.svg`, 3D hardware + saw silhouettes + gap ruler, `Measurements` live rebuild drawer, `assembly.html` checklists & fastener callouts, and unified `shop-packet.html` alongside `assembly.pdf`). Check movement, joinery, anchorage and structural capacity separately.
3. Follow docs/wood-cutting.md. Recheck the plan (`cutting.html`, `labels.html`, and `shopping.csv`) with current supplier rates and allowances (note `units = "in"` defaults to `1/8"` kerf, `1/4"` trim, and supports `*_in` cutting keys). Report board length, sheet area and hardware quantities separately.
4. Read docs/templates.md before `cad templates NAME --piece ID`. Match the revision, selected face, datum and inward depth. Verify both 100 mm scale bars on the actual print, check registration and test the fit in scrap. Keep the physical steps open until the user verifies them.

## Moving carts and folding benches

Follow [cart interference checks](../../../docs/furniture.md#cart-interference-checks). Keep mounting plates on supported stock. Set `[[cart_motion.swivel_offsets]]` from the plate center in saved XY axes and `swivel_radius_mm` from the pivot to the furthest wheel, fork or brake. Model the parked latch body and keeper on their own rails. Label every unmeasured value.

In Studio open **Collisions** and run **Together** and both hinge-first orders. Inspect the worst angle and minimum gap per pair. Check same-cart swivels, unmodelled fittings and intentional endpoint contact. Try a larger local radius to confirm warnings, then restore the saved radius. For a hardware-only change compare the wood IDs, cut list, panels and operations with the baseline and rerun `cad cut NAME --check --json`. A clear sampled swing still needs a physical mock-up.

## Dual-engine neutral exchange backends

Optional companion backends integrate via neutral STEP, STL, and 3MF exchange while keeping `design.toml` and `cad validate` authoritative (DXF remains on `ezdxf`):

- **`brep_kernel` (SolidCraft alongside `build123d`)**: [workshop-stack-solidcraft](../workshop-stack-solidcraft/SKILL.md)
- **`mesh_compiler` (Sculta alongside isolated `OpenSCAD 2021.01`)**: [workshop-stack-sculta](../workshop-stack-sculta/SKILL.md)

Use `cad stack rollout status --json` to check routing. SolidCraft handles the five mechanical part families. Sculta handles prepared enclosure selectors with a reviewed Pipe template. Wood builds keep their own generator.
