---
name: workshop-start
description: First stop for any CAD Workshop goal. Inspect this computer's verified capabilities, pick the right template and domain skill, and build, validate and review designs safely or launch the interactive Studio.
---

# Start here for any CAD Workshop goal

CAD Workshop builds real, hash-checked engineering artifacts (STEP, 3MF, STL, GLB, DXF, IFC4, scaled vector PDFs, cut lists and review sheets) from editable local sources. Start every new task by checking what this station supports, matching the goal to a vetted template and domain skill, and keeping all private designs outside the public repository.

## 1. Check verified station capabilities first

Run `./cad workspace show` first (`.\cad.cmd workspace show` on Windows). Verify the intended workspace and preserve changes in both the checkout and any separate project repository. Use `./cad workspace check [--fix] [--rebuild] [--git-sync]` if a workspace or project fails to load in Studio or after syncing across computers. Inspect capabilities before choosing a workflow.

- **"commit my workspace" / "sync my workspace"**: stop Studio if running (`./cad stop`), run `./cad workspace check --git-sync --json` (`--fix --git-sync` only for initial setup or safe structural fixes), halt on any error (nested `.git`, secrets, oversized files, public remote, live Studio/SQLite sidecars, or broken projects), and otherwise commit and push only inside the private personal workspace repository (never into the public `cad-workshop` repo). On the receiving computer, run `git pull` followed by `./cad workspace check --fix` (plus `--rebuild` if desired).

- **CLI**: run `./cad status --json` (or `.\cad.cmd status --json` on Windows).
- **MCP**: call `station_profile` (available in `./cad mcp --studio` or `--allow-skills`, and configured automatically by the [cross-agent plugin manifests](../../../docs/plugins.md) for Antigravity, OpenAI Codex, and Claude Code).

Use the reported capability profile to adapt cleanly:

- **Core CAD** (`build123d`, Open CASCADE, `ezdxf`, `ifcopenshell`, `lib3mf`, `shapely`, `reportlab`) plus built-in **Technical WebGL & offline Three.js PBR Studio render** (`1920×1080` PNG, motion WebM) run offline on every installed station for parts, solids, plans, woodworking, buildings, KiCad `.kicad_pcb` enclosures, analytical screening, `.glb` exports (`./cad inspect NAME --glb`) and packaging.
- **Optional native apps** (`FreeCAD 26.3` for BIM round trips and native CalculiX/Gmsh FEA, `Blender` as an opt-in path-traced Cycles plugin via `--profile render` / `./cad apps render --install`, `PrusaSlicer` for slicing, `KiCad CLI` and `ngspice` for native PCB/SPICE cross-checks, `Ollama` for local inference) expand capabilities when installed and verified. Never run `./cad apps ... --install` unless the user explicitly asks to install desktop software.
- **New-computer onboarding**: when the user asks you to install or set up `wink-/cad-workshop` on a new computer, clone `main`, run `setup/install.sh` (or `.\setup\install.ps1`), inspect `./cad setup --json` for station-appropriate optional tools, and run `./cad setup --apply` (which shows the preview and gives a 30-second auto-continue cancel countdown before optional desktop installs) followed by any listed post-checks and agent plugin/MCP setup.

## 2. Route the user's goal to a template and domain skill

Check active workspace projects first (`list_projects` over MCP or `./cad workspace show`), then select the matching template (`./cad new <kind> <name>`) and read that domain's `SKILL.md`:

| User goal | Template (`./cad new ...`) | Primary skill |
| --- | --- | --- |
| Spacers, standoffs, mounting plates, flanges, fit coupons | `part --type <part> --hardware <id>` | `workshop-parts` |
| Custom 3D enclosures, brackets, multi-feature solids | `custom` | `workshop-fabrication` |
| KiCad PCB inspection, enclosures, IPC-2221 traces & circuits | `custom` / `cad electronics` | `workshop-electronics` |
| Traced or measured 2D outlines extruded to 3D + DXF | `profile` | `workshop-fabrication` / `workshop-capture` |
| Adjustable shelving cabinets with panel drilling | `cabinet` | `workshop-fabrication` |
| Custom wood, slats, frames, drawer furniture or cut-list references | `wood check` → `wood preview NAME` / MCP `check_wood_program` → `preview_wood_program` | `workshop-fabrication` → Wood code mode |
| Workbenches, desks, furniture & two-piece wood joinery | `wood --family <family>` | `workshop-fabrication` |
| Orthogonal 2D floor plans, doors, room routes & PDFs | `plan --units in\|mm` | `workshop-plans` |
| Single-storey framed sheds & small buildings | `building [--from-plan PLAN]` | `workshop-buildings` |
| Multi-storey buildings, sites, utilities & IFC4 BIM | `architecture` | `workshop-buildings` |

Once a design is built, pair it with the cross-cutting engineering skills as needed:

- **Requirements & locked specs**: `workshop-intent` (`intent.json` targets and bounded parameter proposals)
- **Hardware, materials & stock planning**: `workshop-catalog` (`./cad hardware`, `./cad catalog`, cut/stock estimates)
- **Curated hardware arsenal & patterns**: `workshop-arsenal` (`./cad arsenal search`, `./cad arsenal ingest`, `./cad arsenal measure`)
- **Engineering screening & native FEA**: `workshop-simulation` (`./cad simulate`, including 3D `solid_thermal` and linear MNA `circuit`)
- **Print, CNC, laser, sheet metal & router handoff**: `workshop-manufacturing` (`./cad manufacture`)
- **Revision diffs & pre-handoff audit**: `workshop-review` (`./cad review`, `./cad compare --lock ...`)
- **Third-party plugin & capability inspection**: `workshop-tool-review` (`./cad vet inspect-plugin <dir> [--json]`)
- Use build123d for everyday parts and [SolidCraft](../workshop-stack-solidcraft/SKILL.md) for native assemblies. Run `cad assembly NAME` on a checked project with `src/assembly.sc`. Use [Sculta](../workshop-stack-sculta/SKILL.md) for prepared enclosure trials. `./cad stack rollout status --json` discovers files and `--probe` checks versions. In **Advanced Studio → Benchmarks → Adoption & Skills → Engine checks**, the test buttons record synthetic part and enclosure trials. Use a disposable workspace for trials.

## 3. Iterate safely or launch the interactive Studio

Choose the workflow that fits how the user wants to work:

1. **Direct agentic CAD loop (CLI + editable TOML)**:
   - Create a local project with `./cad new <kind> <name>` (or list available templates via `list_templates` over MCP).
   - Edit `projects/<name>/design.toml` as the single authoritative source. Never patch generated files under `out/`.
   - Rebuild, reopen exports and verify with:
     - `./cad build <name> --json`
     - `./cad validate <name> --json`
     - `./cad review <name> --json` (and `./cad compare <name>` after revisions)
   - Match the viewer revision to `cad review NAME --json` before using a preview. When a visual review is in scope, call `open_3d_viewer` (or `get_3d_preview`) over MCP when available, or embed an inline `generative_ui` 3D preview artifact from the verified build outputs, and pick the right inspection tool:
     - `./cad view <name>` — live-reloading HTML shop packet (best for wood/mixed builds: inline `review.svg`, 3D hardware + saw silhouettes + gap **Measure** ruler, Imperial/Metric sync, live **Measurements** drawer, `assembly.html`, and unified **Print Shop Packet**). Use `./cad view <name> --write` for a static offline shop packet.
     - `./cad start --project <name>` — full Web Studio with interactive parameter forms, revision diffs, OpenSCAD enclosure editing, simulation, built-in AI assistant, and **Technical / Studio render** toggle ([docs/app.md](../../../docs/app.md#technical-vs-studio-render-mode)) for offline Three.js PBR `1920×1080` PNG stills and folding-table WebM clips (or `.cad/venv/bin/python -Es -m workshop.app.studio_capture --out out/studio-eval` for reproducible headless captures); reserve Blender / `workshop-lab` for opt-in path-traced hero renders.
     - `./cad inspect <name> --glb` — standalone binary `.glb` mesh export.
2. **Interactive Web Studio & built-in AI agent**:
   - Run `./cad start` for the active workspace, or `./cad start --demo` for disposable sample designs.
   - If Studio is already running, use the existing session. Use `./cad restart --background` for an intended restart and `./cad stop` for a managed shutdown. Keep session URLs private. Read redirected Windows CLI output as UTF-8. If a command fails after writing a file, check the workspace and revision before repeating it.
   - For hinged workbenches, follow the [cart checks](../../../docs/furniture.md#cart-interference-checks) in **Collisions**. Replay all three swing orders and label provisional hardware dimensions. A saved-pose check alone cannot establish full travel.
   - The Studio provides the live 3D viewer with a **Technical / Studio render** toggle (offline Three.js PBR stills and motion WebM), scaled PDF/SVG sheet viewer, parameter editor, revision comparison and built-in AI assistant supporting user-supplied API keys (**Settings → API keys** for OpenAI, Google Gemini, Anthropic, OpenRouter), **Local Ollama**, or **Offline** command mode.
3. **Cross-agent plugins & MCP Apps 3D viewport**:
   - Generate client configuration with `./cad mcp --studio --config` (or use the checked-in manifests described in [docs/plugins.md](../../../docs/plugins.md) for Antigravity, OpenAI Codex, and Claude Code). The local config contains the launcher paths needed to start the server and must stay private. Tool results expose discovery tools plus MCP Apps `open_3d_viewer` / `get_3d_preview` / `view_cad_file` without leaking filesystem paths or API keys. Pass `--allow-actions` explicitly alongside a project name only when authorized to validate or build that single project; use `cad-reviewer` for read-only pre-handoff checks.

## 4. Safety, verification and privacy rules

- **Keep private data out of Git**: `projects/`, local printer profiles, ledgers, credentials and absolute machine paths stay in the active [personal workspace](../../../docs/workspaces.md). Never commit them or echo local paths/keys in shared outputs.
- **Never fabricate physical fit or safety claims**: digital geometry, mesh checks and analytical studies do not verify physical part fit, material strength, printer calibration, structural loads, foundations, egress or building code. Report measured CAD results, active printer/stock assumptions and physical checks still required.
- **Close the measurement loop safely and keep master edits in TOML**: never run `cad arsenal measure ... --promote` with web specs or guesses—only use physical tape/caliper readings supplied by the user (`--template` and `--dry-run` before measuring). When workspace files are writable, edit `design.toml` directly and run CLI `build` / `validate` / `review` (letting `cad view` auto-reload), reserving the browser `POST /api/rebuild` drawer for interactive user adjustments without exposing CSRF tokens or forwarding ports off `127.0.0.1`.
- **Verify external specs and model overall tool keep-outs**: cross-check web-sourced tool/hardware dimensions against manufacturer manuals and physical sanity checks (rejecting packaged or guard heights masquerading as working surface heights), record unpublished dimensions in `missing_for_cad`, and include the full overall keep-out envelope (roll cage, fence rails, controls, dust ports) rather than only the tabletop when designing stands or enclosures.
- **Preserve uncommitted work and master history**: inspect `git status` and existing project files before editing, and leave machine operation, slicing parameters and purchasing decisions with the user.
