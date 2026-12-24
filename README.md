# CAD Workshop

Vetted, deterministic engineering tools and domain skills for mechanical parts, enclosures, KiCad PCB/circuit co-design, woodworking, 2D floor plans, and conceptual architecture — with machine-aware capability adaptation and built-in verification. Every design builds from a single editable `design.toml` (or native profile) into hash-checked STEP, 3MF, STL, GLB, DXF, IFC4, and scaled vector PDFs. Works offline without an AI service, or pairs directly with external AI agents and the interactive Web Studio.

[Quick Start](#quick-start) · [Web Studio](docs/app.md) · [Roadmap](roadmap.md) · [Cross-agent plugins](docs/plugins.md) · [Install](#install-manually-on-a-new-computer) · [Personal workspace](docs/workspaces.md) · [Agent guide](AGENTS.md) · [Start skill](.agents/skills/workshop-start/SKILL.md) · [Contribute](CONTRIBUTING.md) · [MIT License](LICENSE)

## Quick Start

Install the locked Python CAD runtime and launch the interactive Studio in two commands (Windows PowerShell uses `.\setup\install.ps1` and `.\cad.cmd`):

```bash
bash setup/install.sh
./cad start --demo
```

- Use `./cad start` (without `--demo`) to open your active [personal workspace](docs/workspaces.md).
- Run `./cad status` (or `./cad status --json`) to inspect this computer's verified hardware, core CAD readiness, AI providers, and optional native tools.
- Run `./cad setup` (or `./cad setup --apply`) to get hardware- and goal-aware optional tool recommendations and finish personal workspace setup.
- Run `./cad workspace show` after installation, `./cad workspace init` once to create a separate personal data folder outside the checkout, or `./cad workspace check [--fix] [--rebuild] [--git-sync]` to verify projects and prepare a private Git repo for syncing across computers.

## Install with an AI agent

Ask your agent (Antigravity, Codex, Claude Code, or any shell-capable agent):

> Install `wink-/cad-workshop` on this computer and set up the tools appropriate for it.

The agent follows this four-step workflow (using `main` until versioned releases are tagged):

1. **Clone `main` & install core CAD**: `git clone --branch main https://github.com/wink-/cad-workshop.git && cd cad-workshop`, then run `bash setup/install.sh` (or `.\setup\install.ps1` on Windows PowerShell).
2. **Plan station-appropriate tools**: run `./cad setup --json` (add `--goal print|bim|electronics|draft` if known) to inspect OS, RAM, free disk, headless/desktop mode, GPU, and package managers.
3. **Apply with a 30-second cancel window**: run `./cad setup --apply` to initialize the personal workspace, preview the recommended optional desktop installs, and give the user **30 seconds to cancel** (`n` or `Ctrl+C`) before auto-continuing (`--skip-apps` skips desktop installs; `--yes` skips the wait). Scripted or piped runs without a terminal must pass `--yes` (or `--skip-apps`) explicitly — `--apply` refuses to auto-install desktop tools when stdin is not a TTY.
4. **Verify & connect the agent**: run any listed post-checks (`./cad doctor`, `./cad bim-check`, plus `./cad hardware-probe --save` if you explicitly installed `--profile render`), connect the matching plugin or MCP config (register the checkout in `~/.gemini/config/plugins.json` for Antigravity, `claude plugin marketplace add https://github.com/wink-/cad-workshop.git` then `claude plugin install cad-workshop@cad-workshop -y`, `codex plugin marketplace add .`, or `./cad mcp --studio --config`), and offer `./cad start`.

## Interface 1 · Tell your AI agent

Open this repository in Antigravity, OpenAI Codex, Claude Code, or any MCP-compatible host (see [the plugin guide](docs/plugins.md)):

1. **Inspect station capabilities**: run `./cad status --json` so the agent adapts to what this computer actually has installed.
2. **Follow the curated routing & rules**: point your agent at [`.agents/skills/workshop-start/SKILL.md`](.agents/skills/workshop-start/SKILL.md) and [`AGENTS.md`](AGENTS.md) (or load the bundled Antigravity / Codex / Claude Code plugin manifests, `hooks/`, and read-only `cad-reviewer` subagent) to pick the right vetted template, domain skill, build, validation, and review checks.
3. **Connect MCP + 3D viewport**: run `./cad mcp --studio --config` (add `--allow-settings` to allow workspace preference updates, or a project name + `--allow-actions` when explicitly permitted) to expose `list_skills`, `get_skill`, `list_templates`, `list_projects`, `station_profile`, `list_settings` (plus `set_settings` / `reset_settings` with `--allow-settings`), built-in catalog/machine tools, and the self-contained MCP Apps 3D viewport (`get_3d_preview`, `view_cad_file`) — with zero filesystem paths or API keys on the wire. Export binary `.glb` locally with `./cad inspect NAME --glb`.

## Interface 2 · Open the Web Studio & Built-in AI Agent

Run `./cad start` (or `./cad stop` / `./cad restart` to manage the background workspace server, and `./cad start --demo` for disposable sample designs) to start the zero-Node loopback browser Studio (`workshop/app/js/`):

- **[Zen Visual Designer](docs/app.md#zen-visual-designer)** takes a design through four stages, from **Design** to **Form · Fit · Function**, **Instructions** and **Build**. Describe a build, attach a PDF, or paste up to 12 views of one object (12 MiB combined). Pick a primary view, calibrate it against a known length and verify measured and estimated dimensions before saving. Choose **Offline only** for local intake.
- **[Motion & live drafts](docs/zen-motion.md)** lets you try a folding planer table, edit a linkage and inspect clearance across its travel (`0.5×`/`1×`/`2×` playback, plus offline Studio render `1920×1080` PNG and WebM export). Attach video frames or timestamped captions and review proposed measurements. An agent can work on the same draft with `./cad mcp --studio --allow-designer --config`. Saving a new project requires local approval.
- **Advanced Studio** opens the engineering views. Use **Collapse sidebar** beside the page name to keep just the navigation icons. Hover or focus an icon to see its label.
- **Unified WebGL 3D & Drawing Inspection**: inspect solid assemblies in the shared WebGL 1.0 technical viewport (with automatic 2D CPU fallback, GPU part picking, cutaway section planes, explode spread, keep-outs/hardware toggles, and 3D click-to-measure), toggle **Studio render** ([docs/app.md](docs/app.md#technical-vs-studio-render-mode)) backed by vendored offline Three.js `0.174.0` PBR rendering (wood grain, studio lighting, soft shadows, and `1920×1080` PNG stills without Blender), plus 2D DXFs, scaled PDF sheets, revision diffs, material takeoffs, and manufacturing packages.
- **Integrated Shop Packet Tab**: inspect inline `review.svg`, sortable/filterable Cut List, Panels, Hardware, and Keep-outs tables, Imperial (`1/16"`) / Metric (`mm`) toggling, persistent shop checklists, print views, and allowlisted HTML downloads directly inside Studio (alongside standalone `./cad view NAME`).
- **Fast Geometry-Only Previews**: live parameter edits use geometry-only builds and a content-addressed sub-part/revision cache under `.cad/cache/` for snappy interactive feedback, while **Save revision** always runs the full deterministic build and SHA-256 verification. Non-blocking `station-profile` probing keeps Projects thumbnails and 3D views responsive on startup.
- **[Settings](docs/app.md#workspace-settings--live-sync)** is available from Zen and the Advanced Studio sidebar. Use **Workspace** for units, design defaults, woodworking, printing and viewer preferences. Use **Subscriptions** to load Codex and OpenCode models, **Model roles** to choose models for chat, enclosure edits, blueprint reading and image generation, and **API keys** to manage provider credentials. For vision, choose an image-capable model. Direct Gemini supports `gemini-helium`. OpenCode uses the selected provider's billing settings.
- **Workspace sync** keeps preferences and model roles in sync across Studio, `cad settings` and MCP. The sidebar layout stays in the browser. API keys stay in the local credential store.

## Machine-Aware Capabilities

CAD Workshop runs Core Python CAD everywhere and adapts cleanly when optional desktop tools are installed (inspect with `./cad status`):

| Workflow | Core / Adapted (Every Station) | Optional Native Upgrade | Check / Install |
| --- | --- | --- | --- |
| **Core CAD** | `build123d`, Open CASCADE, `ezdxf`, `lib3mf`, `ifcopenshell`, `shapely`, `reportlab`, `.glb` | — | `./cad doctor` |
| **BIM & Architecture** | Core DXF, scaled PDFs, STEP, IFC4 export & schedules | FreeCAD 26.3 NativeIFC round trip | `./cad apps bim --install` |
| **Engineering Simulation** | Analytical screening (deflection, flow, 2D wall heat, 3D `solid_thermal`, `circuit` MNA) | FreeCAD + CalculiX (`DC3D10` FEA) / Gmsh / ngspice | `./cad apps bim --install` |
| **Rendering** | Technical WebGL + offline Three.js PBR Studio render (1080p PNG & motion WebM) | Stock Blender Cycles (optional path-traced hero plugin) | `./cad apps render --install` |
| **Manufacturing & Slicing** | Verified STEP, 3MF, STL, DXF, router templates & ZIP packages | PrusaSlicer handoff | `./cad apps print --install` |
| **Enclosure Editing** | STL mesh inspection & multi-part 3MF validation | Isolated OpenSCAD runtime (`scad_runtime`) | [Compiler setup](docs/scad-runtime.md) |
| **Electronics & PCB** | `.kicad_pcb` parser, enclosure generator, IPC-2221 trace sizing & MNA circuit solver | KiCad CLI & ngspice cross-check | `./cad apps electronics --install` |
| **AI Agent & Assistant** | Offline commands, cross-agent manifests & MCP Apps 3D preview | OpenCode ACP, Codex, BYO API keys, Local Ollama, Claude Code | `./cad status` / **Settings → Model roles** |

## Curated Engineering Domains

| Domain | Template / Command (`./cad ...`) | Skill & Guide |
| --- | --- | --- |
| **Mechanical Hardware Parts** | `new part` (`spacer`, `standoff`, `plate`, `flange`, `coupon`) | [workshop-parts](.agents/skills/workshop-parts/SKILL.md) · [Mechanical guide](docs/mechanical.md) |
| **Native assemblies and motion** | `example assembly`, `assembly NAME --all-studies` | [SolidCraft](.agents/skills/workshop-stack-solidcraft/SKILL.md) · [Assembly checks](docs/review.md#native-solidcraft-assemblies) |
| **Custom Solids & Enclosures** | `new custom`, `new profile` | [workshop-fabrication](.agents/skills/workshop-fabrication/SKILL.md) · [Custom solids](docs/custom.md) |
| **Electronics, PCBs & Circuits** | `electronics inspect\|enclosure\|trace`, `example electronics`, `simulate --study circuit` | [workshop-electronics](.agents/skills/workshop-electronics/SKILL.md) · [Electronics guide](docs/electronics.md) |
| **Woodworking & Cabinetry** | `new cabinet`, `new wood` (`units = "in\|mm"`, `[params]`, `stock_preset`), `cad view NAME` | [workshop-fabrication](.agents/skills/workshop-fabrication/SKILL.md) · [Woodworking](docs/wood.md) · [Wood code mode](docs/wood-program.md) |
| **2D Floor Plans** | `new plan` (`--units in\|mm`) | [workshop-plans](.agents/skills/workshop-plans/SKILL.md) · [Drafting guide](docs/drafting.md) |
| **Sheds, Buildings & BIM** | `new building`, `new architecture` | [workshop-buildings](.agents/skills/workshop-buildings/SKILL.md) · [Architecture](docs/architecture.md) |
| **Simulation & Thermal FEA** | `simulate --study structural\|solid_thermal\|circuit\|...` | [workshop-simulation](.agents/skills/workshop-simulation/SKILL.md) · [3D thermal guide](docs/simulation-solid-thermal.md) |
| **Manufacturing, Catalog, Intent & Review** | `manufacture`, `catalog`, `intent`, `review`, `vet inspect-plugin` | [manufacturing](.agents/skills/workshop-manufacturing/SKILL.md) · [catalog](.agents/skills/workshop-catalog/SKILL.md) · [intent](.agents/skills/workshop-intent/SKILL.md) · [review](.agents/skills/workshop-review/SKILL.md) |

## Start here

Run `./cad example catalog` to explore sample engineering data or `./cad example workshop` to browse checked sample designs. Windows users can substitute `.\cad.cmd` for `./cad`.

This public source tree starts at **v0.14.5**. Use a fresh clone. Keep your projects, measured hardware, inventory and printer profiles in a [separate personal workspace](docs/workspaces.md). Existing installations with unrelated Git history need a separate checkout. Avoid publishing branches, archives or tags from an earlier repository.

## Phase 20 · Edit an enclosure in the browser

**Available on `main`.** The [manual installation instructions](#install-manually-on-a-new-computer) distinguish the development branch, which includes Phases 18.1 through 20, from the pinned v0.19.0 release.

Open an existing project with `./cad app --open --project NAME` or `.\cad.cmd app --open --project NAME` on Windows. Replace `NAME` with the project folder name. For a prepared two-bay OpenSCAD enclosure, the **Design** page shows **Edit enclosure** next to the 3D view.

Set a workspace default under [Settings → Model roles → Enclosure edits](docs/app.md#enclosure-planner-defaults) or run `./cad ai settings --json` to inspect the available choices. Enclosure edits start offline and have their own planner, independent of Studio chat.

1. Try **20 mm taller → Preview change** offline. For an AI proposal, choose a provider and model under **Edit with** and review the request before sending it.
2. Compare **Saved** and **Preview**, then inspect the dimensions, affected parts and fit warnings. Revise the proposal or reject it.
3. **Approve** saves a new local version with its editable master and checked exports. **Version history** lets you restore a previous design as another version.

Ordinary STL assemblies support inspection and export. Parametric editing requires a private project profile and the isolated compiler on Ubuntu 24.04 x86-64 or Windows with a matching WSL 2 installation. Projects and credentials stay outside the public source tree.

[Editing and recovery](docs/enclosure-editing.md) · [Compiler setup](docs/scad-runtime.md) · [Planner evaluation](docs/opencode-planner.md) · [Assembly preparation](docs/app.md#build-a-mesh-assembly)

## Phase 19.2 · Live vision provider qualification

Use `./cad ai qualify pack --output "../vision pack"` to create three synthetic dimensioned drawings and fixed prompts. Compare Codex, Gemini and a local vision model in isolated sessions. Inspect the resulting report in **Benchmarks → Vision comparison**. The comparison checks measurements and disputed citations separately. No provider is promoted automatically.

[Live trial guide](docs/provider-qualification.md) · [Offline drawing protocol](docs/drawing-benchmark.md) · [Tool review](docs/tool-review.md)

Open **Settings → API keys** in a personal app session to [save and test keys](docs/app.md#manage-api-keys) for OpenAI, Google Gemini, OpenRouter and Anthropic. The CLI also supports `cad ai keys list`. Saving a key leaves model selection, permissions and budgets unchanged.

## Phase 19.1 · Independent design review

Use `./cad ai providers` and `./cad ai plan --project NAME` to inspect local options. Run `./cad ai review --project NAME` for a local measurement comparison, then open **Engineering → Independent design review**. A second reader can check a private offline packet. For multi-reviewer DFM checks, `cad ai board` runs up to 3 independent reviewers over a compact JSON packet and shop-packet visual sheets with zero workshop skills. It defaults to a dry-run and requires `--confirm-send` for live calls. Only the built-in synthetic drawing is eligible for the experimental Gemini adapter. Paid requests are disabled by default.

[Independent review](docs/independent-review.md) · [Drawing benchmark](docs/drawing-benchmark.md) · [Gemini API CLI](docs/gemini.md) · [Review skill](.agents/skills/workshop-independent-review/SKILL.md)

## Phase 19 · Resource-aware job scheduling

Queue existing projects with `./cad jobs add build NAME`. Inspect `./cad jobs plan`, then run one approved job with `./cad jobs run ID`. The foreground dispatcher schedules independent builds, checked simulation studies and verified stock Blender renders. Monitor work in **Fleet → Local job queue**. Windows users can substitute `.\cad.cmd` for `./cad`.

[Queue and recovery guide](docs/jobs.md) · [Optional Colab and Google Cloud Batch example](docs/cloud-jobs.md) · [Read-only agent status](docs/review.md#optional-job-status)

## Phase 18.2 · Machine capability store and agent awareness

Run `./cad machine refresh` once on an existing checkout. Use `./cad machine recommend render` before a job, or open **Fleet → Machine capabilities**. The workshop combines verified local tests, live resource availability and synthetic measurements. It keeps device identities and history in the ignored checkout data. On Windows use `.\cad.cmd` for `./cad`.

[Machine guide](docs/capabilities.md) · [Read-only MCP tools](docs/review.md#optional-machine-access) · [Machine skill](.agents/skills/workshop-machine/SKILL.md)

## Phase 18.1 · Hardware-aware rendering

Run `./cad hardware-info` to inspect a station and `./cad hardware-probe --save` to test stock Blender and select a verified Cycles backend. Use **Fleet → Inspect hardware** to review the result in the local app. On Windows use `.\cad.cmd` for `./cad`.

Compare stock CPU and GPU renders with `./cad lab devices --device HIP --repeats 3 --output "../device trial"`. The [station guide](docs/hardware.md) covers HIP, CUDA, OptiX, Metal, oneAPI, EEVEE Vulkan, local evidence and CPU recovery. [Baku remains experimental](docs/baku-compatibility.md).

## Phase 18 · Engineering lab

On Windows x64 with Radeon HIP, the [native Baku lab](docs/lab.md#render-with-native-windows-baku) can author and render the four public examples and the workbench animation. Use `cad lab native --help` for explicit HIP, HIP RT and matched stock Blender runs. The command requires the pinned community portable ZIP and leaves the station choice alone.

Use `./cad lab studio NAME` to render a checked local design in stock Blender. On an isolated Linux x86-64 station, use `./cad lab fetch --output out/baku` and `./cad lab bench --kit out/baku --output out/cpu` to compare Blender with Baku 0.6.0. The four synthetic scenes cover a printed enclosure, a workbench, a shed frame and a garage. Review the saved images, geometry, time and memory in out/cpu/review/index.html. Pending adoption returns exit code 2.

Use `./cad lab scan --online` for opt-in release monitoring. Discovery never changes installed tools. The lab keeps candidate testing separate from personal project renders.

[Lab guide](docs/lab.md) · [Amp Orb prompt and GPU trial](docs/orb.md) · [Lab skill](.agents/skills/workshop-lab/SKILL.md)

## Phase 17 · Design requirements and tool trials

Open **Mounting plate** in `./cad app --demo --open`. **Record requirements** sets the dimensions a revision must meet. **Find correction** rebuilds a proposal using only the parameters you choose. Inspect it before saving. Run `./cad benchmark feedback FILE` to check a trial against the public briefs.

Use `./cad vet init --help` to test a new tool with a disposable plate, floor plan or agent benchmark, or `./cad vet inspect-plugin <dir> [--json]` for offline static inspection and capability parity checks on Antigravity / Codex / Claude Code plugins. Compare independent attempts and review origin, permissions and rollback plan before adoption.

[Requirements and corrections](docs/intent.md) · [Tool review](docs/tool-review.md) · [Design skill](.agents/skills/workshop-intent/SKILL.md) · [Tool review skill](.agents/skills/workshop-tool-review/SKILL.md)

## Phase 16 · Agent benchmarks

Open **Benchmarks** in the local app or run `./cad benchmark reference`. The reference rebuilds six synthetic challenges and checks 102 measurements and constraints. Use `./cad benchmark pack` to prepare the same problems for each model, then `./cad benchmark run FILE` to evaluate a submission. Windows users can substitute `.\cad.cmd`.

[Benchmark guide](docs/benchmarks.md) · [Evaluation skill](.agents/skills/workshop-benchmarks/SKILL.md)

## Phase 15 · Local application

Run `./cad app --demo --open` on Linux or macOS, or `.\cad.cmd app --demo --open` in Windows PowerShell. Explore six disposable designs in the modular zero-Node Studio UI. Open **Mounting plate**, use the unified WebGL 3D controls (**Cutaway**, **Explode**, **Measure**, click-to-select) or ask `set width to 88`, inspect the fast geometry-only preview (`Fast preview · … ms · Unsaved`), then save and compare revisions or switch to the **Shop Packet** tab. Omit `--demo` to work with your selected personal workspace. Stop the local server with Ctrl+C and keep the session link private.

The [application guide](docs/app.md) covers the 3D viewer, drawing sheets, assistant, skills, inventory, fabrication, engineering checks and fleet comparisons. The built-in commands work offline. Open-ended chat is optional and uses a locally installed Ollama model.

## Phase 14 · Parts, materials and inventory

Run `./cad example catalog` or `.\cad.cmd example catalog` and open the printed HTML file. Search 148 references by supplier, dimensions or material properties. Compare up to four items, explore measured offcuts and see how sample prices translate into whole packs. The example leaves your own inventory untouched.

For a checked project, try `./cad catalog plan NAME --json`. For a solid part, compare `./cad catalog mass NAME pla` and `./cad catalog mass NAME aluminum-6061-t6`. Personal items, stock, suppliers and quotes stay in a local SQLite ledger. Use `./cad catalog backup` for private transfers.

[Catalog guide](docs/catalog.md) · [Stock planning](docs/catalog-planning.md) · [Project takeoffs](docs/catalog-project.md) · [Materials](docs/catalog-materials.md) · [MCP](docs/catalog-mcp.md) · [Agent instructions](.agents/skills/workshop-catalog/SKILL.md)

## Phase 12 · Advanced manufacturing

Run `./cad example manufacturing` or `.\cad.cmd example manufacturing`. Open the printed `index.html` to compare six print orientations, review a two-material 3MF, inspect a CNC setup, check nested laser cuts, fold a sheet-metal channel and review a full-size router guide and dimensioned part drawing.

Use `./cad print-profiles --json` to inspect printer settings and coupon history. For a validated project, initialize one process with `./cad manufacture NAME --process drawing --init`. Edit its settings, then use `--pack` instead of `--init` to create a checked ZIP. All processes stop at local review and handoff.

[Manufacturing workflows](docs/manufacturing.md) · [Profile library](docs/manufacturing.md#printer-calibration-library) · [Check a package](docs/manufacturing.md#packages-and-handoff) · [Agent instructions](.agents/skills/workshop-manufacturing/SKILL.md)

## Phase 11 · Engineering simulation

Run `./cad example simulation` or `.\cad.cmd example simulation` to compare stock thicknesses, inspect beam response, move a hinged door, calculate bore flow, screen 2D wall heat, design-day energy, 3D solid conduction/convection (`solid_thermal`), and linear MNA circuits (`circuit` with `total_heat_load_w` thermal coupling). Open the printed `index.html` for all eight local studies, or run `./cad example electronics` for the KiCad PCB to custom enclosure + IPC-2221 trace workflow.

With the FreeCAD 26.3 BIM tools (or `ngspice`) installed, try `./cad example simulation --study structural --native` or `--study solid_thermal --native` for interactive 3D stress/temperature maps, `./cad example simulation --study circuit --native` for SPICE cross-checks, or `./cad example simulation --study optimization --native` to recheck a lighter mounting plate. The studies use example materials and loads. Review limits and warnings before using results.

[Run a study](docs/simulation.md) · [3D solid thermal](docs/simulation-solid-thermal.md) · [Electronics & PCB](docs/electronics.md) · [Plate optimization](docs/simulation-optimization.md) · [Native solvers](docs/simulation.md#native-software) · [Agent instructions](.agents/skills/workshop-simulation/SKILL.md)

## Phase 10 · Architecture and BIM

**[FreeCAD 26.3 setup](docs/freecad.md)** · Install the desktop release with `./cad apps bim --install`. Run `./cad bim-check` for a NativeIFC round trip of both examples or `./cad bim-check NAME` for a built architecture project. Launch the selected desktop with `./cad freecad`. On Windows use `.\cad.cmd` in place of `./cad`.

Run `./cad example architecture` or `.\cad.cmd example architecture` to inspect a two-storey garage with a loft and an L-shaped courtyard studio. Start a project with `./cad new architecture my-garage`. Each checked issue includes coordinated plans, elevations, sections, roof, service and site drawings as applicable, plus STEP, IFC4, DXF, GeoJSON and quantity schedules.

[Start a building](docs/architecture.md) · [Drawing sets](docs/architecture-drawings.md) · [IFC and Bonsai](docs/architecture-ifc.md) · [QGIS](docs/architecture-site.md) · [Existing floor plans](docs/architecture-from-plan.md)

**Privacy** · Architecture IFC files include a copy of the editable source, comments and site coordinates. Review before sharing.

## Phase 9 · Woodworking and cabinetry

Run `./cad example wood` or `.\cad.cmd example wood` to build a local portfolio with all 12 designs. Try `./cad new wood garage-bench --family workbench` for the editable 12 ft garage workbench. New wood projects start in inches; add `--units mm` for millimetres. Wood projects support safe `[params]` formulas, native `units = "in"` (`25.4 mm/in`), actual sheet `stock_preset` profiles (`us-ply-23-32`, `baltic-birch-18`), optional `[appearance]` paint/finish presets (`frame_color`, `panel_color`, `accent_color`, `finish`, `sheen`), and `[[keepouts]]` tool & storage tote clearance checks (with solid-shaded 3D black-and-yellow tote props for `27-gal`, `17-gal`, and `12-gal` bins). Inspect everything with `./cad view garage-bench`—serving a live-reloading HTML shop packet (`1/16"` Imperial/Metric toggle, inline `review.svg`, 3D hardware + saw silhouettes + gap **Measure** ruler, **Measurements → Save & Rebuild** drawer, `assembly.html` checklists & fastener callouts, native Imperial `cutting.html` / `labels.html`, and unified **Print Shop Packet**), alongside `./cad arsenal measure <id>` to record verified tool dimensions.

To design from individual boards, try [wood code mode](docs/wood-program.md). Run `./cad wood check --input examples/wood/slatted-panel.json --material ash --json` for a quick geometry check. The [display stand walkthrough](docs/wood-program.md#preview-and-save-one-project-without-studio) shows how to inspect a staged STEP assembly, paired holes, finishes and stock use before saving the exact design you reviewed. The Python, CLI and project-scoped MCP tools work without Studio.

For [drawers with different depths](docs/furniture.md#mix-slide-lengths-in-one-drawer-stack), set one slide length per drawer from bottom to top. In an inch project, `slide_length_in = [20, 20, 18]` gives the top drawer a shorter box and rails. A single value still sets the whole stack.

In **Shop Packet → Build Along**, select a machined piece and download its [full-size paper template](docs/templates.md#print-one-piece-from-studio). Print the PDF at 100%, check both scale bars and align the registration marks to transfer the layout onto the wood.

[Start a wood project](docs/wood.md) · [Furniture](docs/furniture.md) · [Joinery](docs/joinery.md) · [Cut planning and costs](docs/wood-cutting.md) · [Templates](docs/templates.md) · [Hardware arsenal](docs/arsenal.md)

## Phase 8 · Reverse engineering

Run `./cad example capture` or `.\cad.cmd example capture` to rebuild five synthetic references. Open the printed local index to inspect the overlays, measurement ledger, models and drawing callouts. [Capture guide](docs/capture.md) · [Photos and sketches](docs/photo.md) · [Scanned plans](docs/scan-plan.md) · [STL and point clouds](docs/spatial.md)

## Try the whole workshop

With version 0.19.0 installed, run `./cad example workshop` on Linux or macOS or `.\cad.cmd example workshop` on Windows. Open the printed `index.html` locally. The example builds and validates five designs in a temporary folder and saves a portable index with drawings, interactive models and exports. It leaves your own projects alone.

| Task | Where to start |
| --- | --- |
| Make a printable enclosure and estimate filament, time and cost | [Custom solids](docs/custom.md) |
| Build a bookcase with adjustable dimensions and panel drilling | [Cabinets](docs/cabinet.md) |
| Plan stock purchases, cuts, labels and offcuts for panels or lumber | [Cut planning](docs/cutting.md) |
| Check furniture placement, equipment access and door swings | [Room layouts](docs/layout.md) |
| Exchange plans, spaces, walls, openings and framing | [IFC4](docs/bim.md) |
| Print a scale model with a removable roof | [Miniatures](docs/miniature.md) |
| Compare options, browse projects and verify a design ZIP | [Experiments and handoff](docs/studio.md) |

## Review designs with an agent

The workshop includes [local agent skills](.agents/skills), revision comparisons, room access checks, [assembly inspection](examples/assembly/assembly.toml), live FreeCAD and Blender views, and a read-only project MCP server. See [design review and agent setup](docs/review.md). Existing installations can run `./cad update` or `.\cad.cmd update` from a clean Git checkout.

After a build, run `./cad review NAME`. After a second build, run `./cad compare NAME` and open the printed HTML path to highlight changes. Use `./cad components` for nominal bearing, washer and screw envelopes. Use `./cad mcp NAME --config` only for projects you choose to connect. No agent account is required for local commands.

## Self-Hosting, Deployment & Opt-In Cloud Sync

Run locally on `127.0.0.1` by default, or opt into self-hosted / always-on hosting and portable backup:

- **Self-hosted server (`--serve`)**: set an owner passphrase with `./cad auth set-passphrase`, then run `./cad start --serve --bind 0.0.0.0 --port 8765 --public-origin https://cad.example.com --no-open` (or add `--trusted-proxy` + `--auth-header` behind Caddy or `tailscale serve`) for `HttpOnly` cookie sessions, per-project write locks, and live multi-device SSE updates (`/events`). See [Self-hosting in `docs/app.md`](docs/app.md#self-hosting---serve--headless-credentials).
- **Docker & native station services**: use [`Dockerfile`](Dockerfile), [`docker-compose.yml`](docker-compose.yml), and [`deploy/Caddyfile.example`](deploy/Caddyfile.example), or install a user-level macOS `launchd` / Linux `systemd --user` background service via `./cad service install`. See [the deployment guide](deploy/README.md).
- **Opt-in Supabase cloud sync**: deploy [`deploy/supabase-schema.sql`](deploy/supabase-schema.sql) and run `./cad cloud-sync init|push|pull|status` to back up portable `design.toml` projects, catalog events, arsenal items, and `.glb` / `review.svg` packets with 3-way conflict detection while keeping station databases, passphrases, and keys local.

## Deploy and maintain your computers

Use the [fleet guide](docs/fleet.md) for one-command deployment, local machine defaults, installation checks, private project sync and recovery. To install from the deployment kit, extract its contents and run one command from its folder.

| Computer | New or existing checkout |
|---|---|
| Linux or macOS | `bash deploy.sh "$HOME/cad-workshop"` |
| Windows PowerShell | `powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\deploy.ps1 -Destination "$HOME\cad-workshop"` |

In the installed checkout, run `./cad fleet check` or `.\cad.cmd fleet check`. Use `cad update --check` to preview a release and `cad update` to apply it. Use `cad rollback` to return to the saved version. Configure station-specific defaults with `cad machine configure`. Project transfers always require their own commands.

## Install manually on a new computer

Clone `main` into a writable local directory (fresh installs track `main` while no stable release tag is pinned):

```text
git clone --branch main https://github.com/wink-/cad-workshop.git
cd cad-workshop
```

You can also select `main` on GitHub, download **Code → Download ZIP**, extract it and open a terminal inside the directory. Continue below with the installer for your platform.

**Linux x64 or macOS on Intel or Apple Silicon**

```bash
bash setup/install.sh
./cad example
```

**Windows x64 in PowerShell**

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\setup\install.ps1
.\cad.cmd example
```

Run as a regular user. Setup obtains a checksum-verified uv binary if needed, selects Python 3.12.14, installs the locked packages in `.cad/venv` and runs `doctor`. The first installation needs network access and several hundred MB of downloads. No Python setup or virtual environment activation is required. For a downloaded Windows ZIP, see [script trust and troubleshooting](docs/deployment.md).

A successful setup prints **Workshop ready.** The reference model should report **1,828.8 mm** in STEP and DXF and **36.576 mm** in the 1:50 3MF. Open `revision/review.svg` under the directory printed by `example`. [Inspect the example and check it in FreeCAD](examples/shed/README.md).

## Add the desktop tools you need

The base installation does not change desktop software. The following commands preview the package-manager commands, install missing apps when explicitly requested, then check discovery. On Windows replace `./cad` with `.\cad.cmd`.

```bash
./cad apps workstation
./cad apps workstation --install
./cad doctor --profile workstation
```

| Profile | Desktop tools |
|---|---|
| `bim` | FreeCAD 26.3 and NativeIFC |
| `workstation` | Git, FreeCAD 26.3 and Codex CLI |
| `print` | PrusaSlicer |
| `draft` | LibreCAD |
| `render` | Blender (optional path-traced Cycles plugin; opt-in via `--profile render`) |

Combine profiles with `./cad apps workstation print draft --install`. Restart the terminal after native installs. FreeCAD uses the verified 26.3 release. Other desktop packages use system package managers. Their versions are separate from the locked Python engine. [Platform requirements, updates and rollback](docs/deployment.md) cover details.

## Build a shed or small building

```bash
./cad example building
./cad new building workshop
./cad build workshop
./cad validate workshop
```

On Windows use `.\cad.cmd`. Edit `projects/workshop/design.toml` and rebuild. The default is a 16 × 12 ft gable shed. For a metric project append `--units mm` to the new command. To copy an existing floor plan, run `./cad new building studio-3d --from-plan studio`.

Open `model.html` for an offline 3D viewer with selectable members. Review `drawings.pdf` for scaled plans, elevations, sections and framing layouts. The two STEP assemblies, DXFs, cut list and material takeoff are in the same output directory. The [building guide](docs/buildings.md) covers example dimensions, layer conventions and the independent FreeCAD audit. These are single-story rectangular concepts requiring structural and site review.

## Draft a floor plan

```bash
./cad example plan
./cad new plan studio
./cad build studio
./cad validate studio
```

On Windows use `.\cad.cmd`. Edit `projects/studio/design.toml` and rebuild. The starter uses inches and a Letter sheet at 1:48. For millimeters and A4 at 1:50 use `./cad new plan studio-mm --units mm`. Open `plan.pdf` for scaled printing, `plan.dxf` for CAD review or `review.svg` in a browser. Check the scale bar at actual size.

**[Architectural drafting guide](docs/drafting.md)** covers walls, room areas, door swings, windows, dimensions, plot scales and file validation. Existing users should rerun setup after pulling v0.3.0 to install the new geometry and PDF packages.

## Make a part

Use `./cad` on macOS or Linux, and `.\cad.cmd` on Windows.

```bash
./cad parts
./cad hardware M4
./cad new part fixture --type plate --hardware M4
./cad build fixture
./cad validate fixture
./cad print fixture
```

Edit `projects/fixture/design.toml` and rebuild to create another revision. Open `review.svg` in the printed output directory. The default profile is an uncalibrated example. `cad print` shows the handoff checklist. Add `--open` to open the verified 3MF in a local slicer. No job is sent to a printer.

**[Mechanical parts and print guide](docs/mechanical.md)** · [Hardware table](library/hardware.csv) · [Example FDM profile](profiles/print/generic-pla.toml)

## More project templates

```bash
./cad new part spacer
./cad new building garden-shed
./cad new plan kitchen
./cad new custom sensor-box
./cad new cabinet shelves
```

Part projects default to a round M4 spacer. Plans start with an editable three-room drawing. Buildings start with an editable shed. The earlier [reference shed](examples/shed) remains available with `cad example` as a separate exchange test.

**New designs stay local.** The workshop Git repository ignores `projects/` contents by default. Use a separate private repository per design with `cad sync` or make an offline snapshot with `cad backup NAME`. [Project storage instructions](projects/README.md)

## Work with an agent

Open this checkout in Codex or start `codex` from the repository root. Sign in or configure a local provider separately. [AGENTS.md](AGENTS.md) describes the design workflow, file ownership, drawing conventions and verification steps.

Try this prompt

> Create an M4 mounting plate 80 × 50 × 5 mm with a 60 × 30 mm hole pattern. Build it, check all exports and show the review sheet. Tell me which printer assumptions still need verification.

Use `./cad --help` for supported commands. `./cad doctor --json` produces a machine-readable check report. Run the [test suite](docs/deployment.md#verify-and-update) before changing the core.


## License and limitations

CAD Workshop code and documentation are available under the [MIT License](LICENSE). Dependencies, optional desktop applications and referenced supplier materials retain their own licenses. Generic dimensions and costs are planning references. Verify physical parts, site conditions, structural decisions and manufacturing settings before use. Read [security and privacy](SECURITY.md) before sharing files.
