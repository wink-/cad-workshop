---
name: workshop-fabrication
description: Build custom solids and wood projects, check moving carts, hinges, caster and latch interference, and plan stock, cuts, templates and labels.
---

# Fabrication

Read AGENTS.md, the project brief and the guide for the requested job. Inspect Git state first. Respect project privacy. Use `./cad` on Linux or macOS and `.\cad.cmd` on Windows.

- For a custom solid read docs/custom.md. Record datum, envelope, fit and printer assumptions. Use `cad new custom NAME` and edit design.toml. Try a named parameter with `cad custom NAME --set width=108 --json` when width exists. Keep feature IDs stable. Use the catalog workflow when calibrated fastener correction is needed.
- For the existing panel cabinet workflow read docs/cabinet.md. Use `cad new cabinet NAME`. Check clear widths, shelf elevations, measured thickness, joint details, pin geometry, grain and anti-tip restraints. For a building use the building skill before planning lumber.
- Run `cad build NAME --json`, `cad validate NAME --json` and `cad review NAME --json`. Inspect review.svg and the 3D view, and present an interactive 3D preview to the user (`open_3d_viewer` / `get_3d_preview` over MCP when available, or an inline `generative_ui` 3D preview built from verified outputs). For shop/catalog visuals without Blender, use Web Studio's built-in **Studio render** mode (offline Three.js PBR `1920×1080` PNG stills and folding-table WebM, or `.cad/venv/bin/python -Es -m workshop.app.studio_capture`). Compare fixed dimensions against the prior revision. Record unresolved fits. For custom prints review print.md, unsupported geometry and slicing on the actual machine.
- For cuts read docs/cutting.md. Confirm stock sizes and actual prices, kerf and trim. Run `cad cut NAME --json` and `cad cut NAME --check --json`. Review maps and reconcile shop.csv with source IDs and grain constraints before using labels. State waste, cost basis and exclusions. Do not promise optimality, order stock or operate machinery.

## Woodworking

1. Read docs/wood.md and select a family from docs/furniture.md or docs/joinery.md. Start `cad new wood NAME --family FAMILY`. New wood projects use inches; pass `--units mm` for millimetres. Prefer `[params]` linked height/layout formulas, native `units = "in"` (or `"mm"`), `stock_preset` profiles (e.g. `us-ply-nominal`, `us-ply-23-32`), and explicit `[[keepouts]]` (distinguish `mode = "both"` for fixed tool bodies/ports from `mode = "deployed"` for removable hoses/workpieces). Whenever modeling folding wings, pair `bracket_positions` with `bracket_arm_height` so `cad validate` verifies solid wood backing. Record actual stock dimensions, grain and design loads, supplier hardware, working clearances and price sources. Keep example prices identified.
2. Edit `design.toml` directly and run `cad build NAME --json`, `cad validate NAME --json`, and `cad review NAME --json` (letting `cad view` auto-reload rather than driving the browser `POST /api/rebuild` drawer programmatically). Reconcile solid IDs with panels.csv and cut-list.csv, the bores and pockets in machining.dxf with operations.csv and fitting locations with hardware.csv. Show an interactive 3D preview (`open_3d_viewer` / `get_3d_preview` or an inline `generative_ui` 3D preview from `panels.csv` and `cut-list.csv`), switch to **Studio render** in Web Studio for grain-aligned wood `[appearance]` PBR stills (`1920×1080` PNG) or folding-table WebM clips without installing Blender, and run `cad view NAME` for the live-reloading HTML shop packet (inline `review.svg`, 3D hardware + saw silhouettes + gap ruler, `Measurements` live rebuild drawer, `assembly.html` checklists & fastener callouts, and unified `shop-packet.html` alongside `assembly.pdf`). Check movement, joinery, anchorage and structural capacity separately.
3. Follow docs/wood-cutting.md. Recheck the plan (`cutting.html`, `labels.html`, and `shopping.csv`) with current supplier rates and allowances (note `units = "in"` defaults to `1/8"` kerf, `1/4"` trim, and supports `*_in` cutting keys). Report board length, sheet area and hardware quantities separately.
4. Read docs/templates.md before `cad templates NAME --piece ID`. Match the revision, selected face, datum and inward depth. Verify both 100 mm scale bars on the actual print, check registration and test the fit in scrap. Keep the physical steps open until the user verifies them.

### Compact fixtures, French cleats & multi-project showcases

- Check `cad settings list --json` defaults first (`units.display_units`, `wood.default_stock_preset`).
- `frame = "explicit"` works with `workbench`, `bench`, `desk`, `table`, `workshop`, and `garage` families, accepts envelopes down to `25 mm` (`~1"`), and allows single-edge `[[edge_profiles]]` `chamfer` up to `0.96 × thickness` (e.g. `11/16"` on `23/32"` ply) for full-depth `45°` cleat bevels (`face = "y-", edges = ["z+"]` on wall rails; `face = "y+", edges = ["z-"]` on holder cleats).
- When generating `design.toml` coordinates from Python, format floats to 6 fixed decimals (`f"{v:.6f}".rstrip("0").rstrip(".")`) or `[params]` formulas — never Python `:g`, whose 6-sig-fig truncation causes micron-scale B-Rep clash failures.
- Pass explicit `offsets_in` / `offsets_mm` on `[[pocket_holes]]` whenever a piece also has `[[notches]]` or `[[grooves]]` (`≥ 3 mm` web), and set `grain = "none"` on vertical `48" × 96"` wall sheets for `cad cut`.
- `[[wings]]` models horizontal (`normal = 2`) hinged flaps with folded `Z = 0` clearance checks (`hinge_z > wing_depth` for `fold_deg = -90`). Model vertical side-hinged doors/leaves with a fixed spine, leaf panel, and butt-hinge `[[extra_hardware]]` stations.
- For multi-project suites (e.g. wall + mounted holders), use `cad cut WALL --with HOLDER_1 HOLDER_2 ... --exclude-material osb-7-16 --json` to guillotine-nest all projects onto shared `4' × 8'` sheets and exclude reference-only sheathing. Keep multi-project HTML showcases strictly on `127.0.0.1` rooted at `projects/` so `../sibling/out/...` links resolve; for phone or remote viewing, copy PNG previews into the conversation artifact directory and publish a user-facing markdown gallery instead of binding off loopback.

### Woodshop DFM & Craft Checklist

Before handing off a finished wood design, check both `cad review NAME --json` and `cad cut NAME --json` for woodshop DFM warnings (`NARROW_POCKET_HOLE_PAIR`, `UNFASTENED_WOOD_PART`, `DOUBLE_FRONT_HANDLE_BOLT`, `SCREW_ON_GLUE_SEAM`, `POCKET_SCREW_TIP_COLLISION`, `TRAPPED_CROSS_GRAIN_PANEL`, `LOW_YIELD_ORPHAN_STOCK`, `TIGHT_BOARD_END_MARGIN`) and audit `shopping.csv` + `stock.csv`:

- **Consolidate stock widths**: prefer symmetric equal-width glue-ups (e.g. `3 × 1×6` = `16-1/2"` instead of buying an orphan `1×10` for one piece) to cut waste and keep panels flatter.
- **Hide glue seams & avoid driving into them**: orient laminated `1×2` leg seams to the sides so front/back faces stay seamless, face front-rail pocket holes upward (`z+`), and keep case-side pocket holes clear of drawer-slide tracks; do not land pocket screws within `3.0 mm` of a same-role glue seam (shift at least `6 mm` / `1/4"` off the seam or use solid stock).
- **Stagger orthogonal pocket screws**: inside a shared receiving piece (assuming mid-thickness exit and `19.05 mm` / `~3/4"` penetration), stagger crossing pocket screws from different owners by at least `13 mm` (`1/2"`) so tips clear the `6.0 mm` (`1/4"`) collision check.
- **Respect pine splitting & end trim**: use **1 centered pocket screw per end** on `<= 2"` (`1×2`) stock, and set `trim_in = 0.5` (`1/2"` per end) in `src/cutting.toml` on retail boards or rough framing so cuts never rely on exact factory-square ends. Note `cad cut` automatically balances same-SKU board slack (lifting minimum offcut margin by `>= 3.175 mm` / `1/8"` without increasing purchased length or board count).
- **Match fasteners to double fronts & seasonal movement**: itemize `#8-32 × 1-3/4"` (`45 mm`) machine screws whenever a pull bolts through a double-thickness (`1-1/2"`) drawer front, and fasten cross-grain solid tops/shelves (`>= 200 mm` wide) with figure-8 clips or slotted fasteners while leaving `1.5–3.0 mm` (`1/16–1/8"`) total expansion slack at corner leg notches (or unglued seams).

## Moving carts and folding benches

Follow [cart interference checks](../../../docs/furniture.md#cart-interference-checks). Keep mounting plates on supported stock. Set `[[cart_motion.swivel_offsets]]` from the plate center in saved XY axes and `swivel_radius_mm` from the pivot to the furthest wheel, fork or brake. Model the parked latch body and keeper on their own rails. Label every unmeasured value.

In Studio open **Collisions** and run **Together** and both hinge-first orders. Inspect the worst angle and minimum gap per pair. Check same-cart swivels, unmodelled fittings and intentional endpoint contact. Try a larger local radius to confirm warnings, then restore the saved radius. For a hardware-only change compare the wood IDs, cut list, panels and operations with the baseline and rerun `cad cut NAME --check --json`. A clear sampled swing still needs a physical mock-up.

## Dual-engine neutral exchange backends

Optional companion backends integrate via neutral STEP, STL, and 3MF exchange while keeping `design.toml` and `cad validate` authoritative (DXF remains on `ezdxf`):

- **`brep_kernel` (SolidCraft alongside `build123d`)**: [workshop-stack-solidcraft](../workshop-stack-solidcraft/SKILL.md)
- **`mesh_compiler` (Sculta alongside isolated `OpenSCAD 2021.01`)**: [workshop-stack-sculta](../workshop-stack-sculta/SKILL.md)

Use `cad stack rollout status --json` to check routing. SolidCraft handles the five mechanical part families. Sculta handles prepared enclosure selectors with a reviewed Pipe template. Wood builds keep their own generator.
