# CAD Workshop application

The application runs the same Python engine as the command line. A current desktop browser is the only additional requirement. Installation uses the existing pinned environment. No web build step, cloud account or model is required.

## Try a measured correction

Follow the [mounting plate walkthrough](intent.md) in demo mode. **Record requirements** creates a separate brief for a project. **Find correction** lets you choose which dimensions may change. Check the preview, then explicitly save. If the proposal misses a requirement, review the brief and permitted variables. The saved master stays unchanged.

In **Benchmarks**, load a participant submission and choose **Check brief** to see measured discrepancies. Use the [command line](benchmarks.md#check-one-revision) to compare the original and revised submissions. New tools can be evaluated separately with [cad vet](tool-review.md).

## Open a workshop

Run one command in the [installed checkout](../README.md#install-manually-on-a-new-computer).

| Mode | macOS or Linux | Windows PowerShell |
|---|---|---|
| Quick Studio launch (personal workspace) | `./cad start` | `.\cad.cmd start` |
| Quick Studio demo (temporary examples) | `./cad start --demo` | `.\cad.cmd start --demo` |
| Stop running Web Studio server | `./cad stop` | `.\cad.cmd stop` |
| Restart Web Studio (detached) | `./cad restart -d` | `.\cad.cmd restart -d` |
| Inspect computer status (CLI / JSON) | `./cad status` / `./cad status --json` | `.\cad.cmd status` / `.\cad.cmd status --json` |
| App launcher (no browser / custom port) | `./cad app --open` | `.\cad.cmd app --open` |
| Open a project directly in Design | `./cad start --project NAME` | `.\cad.cmd start --project NAME` |

`./cad start` prints a concise station capability summary and opens the browser Studio (`--no-open` prints the session URL without launching a browser, `-d` / `--background` detaches it, and `--restart` stops any existing personal server for that workspace first; `./cad app` accepts the same options). In sandboxed or ephemeral Windows shells whose job object disallows process breakaway, run `.\cad.cmd start --no-open` in the foreground (or managed daemon) instead of `-d` / `--background`. `./cad stop [--json]` cleanly shuts down the workspace server recorded in `.cad/server.json` (which stores only non-secret process metadata and never persists session tokens), and `./cad restart [-d] [--no-open]` stops it and launches a fresh session (reusing the prior port when free). `./cad status` reads the local capability profile passively without starting model services or hardware probes.

Each workspace tracks one personal Studio server. A second launch preserves the running session. Return to its tab or use `./cad restart -d` to replace it deliberately. A demo session runs independently.

Use the project folder name for `NAME`. If you land on **Projects**, check the selected workspace and project name. If a model opens with **Parts** but no **Edit enclosure**, check the [profile and compiler requirements](enclosure-editing.md#prepare-and-transport-a-project). The stock Custom template and demo projects use their own design controls.

Leave the terminal running. Omit `--open` (or pass `--no-open` to `start`) to copy the printed private session link into your browser. Use Ctrl+C in that terminal to stop the server. The demo creates six examples, two saved versions of the mounting plate and synthetic inventory. Those designs disappear when the process stops. Files downloaded through the browser remain on disk.

Run `cad workspace show` to confirm the [personal workspace](workspaces.md) before starting a real session. The application reads and writes the same projects as the CLI. Refresh after outside changes and restart the server after switching workspaces. Keep backups of important source files. Use one writer per project.

## Make a reversible edit

1. In the demo, open **Mounting plate**. Drag to orbit, Shift-drag to pan, and scroll to zoom. Use the viewport toolbar (**Iso**, **Top**, **Front**, **Right**, **Edges**, **Keep-outs**, **Hardware**, **Measure**, **mm**/**in**, **−**/**+**) and the **Cutaway** (`Off`/`X`/`Y`/`Z`) and **Explode** sliders below the canvas; click any part to highlight it or pick two parts in **Measure** mode for a 3D gap and center-to-center ruler. In **Garden shed** you can switch between the shell and framing.
2. Ask the assistant `what are the dimensions?`, then `set width to 88`. The part starts at 80 × 50 × 5 mm. You can also enter numbers directly in **Parameters**. After a short 220 ms debounce, the CAD engine runs a fast geometry-only preview (`Fast preview · <N> ms · Unsaved`) using a content-addressed sub-part/revision mesh cache under `.cad/cache/` (or falls back automatically to full candidate validation when `intent.json` is active). Wait for the preview and review measurements and findings. **Reset** discards the proposed change.
3. Choose **Save revision**. The app always runs a full deterministic rebuild, exports STEP/DXF/PDF/SVG files, validates the geometry, and verifies SHA-256 hashes before replacing the master. A failed edit keeps the previous design. **Validate** reopens the saved geometry. Open **Exports** for hash-checked files.
4. In **History**, select a baseline and inspect both drawings, measurement deltas and the full comparison. **Restore as new** requires confirmation. It restores the selected design source into a new validated build, preserving the existing revisions. Secondary jobs, inventory and project settings are separate. Regenerate dependent plans, simulation results and manufacturing packages after a design change.

The side panel edits simple decimal fields and named wall, door, window, level and opening dimensions in supported TOML layouts. For example, in the inch studio plan try `set doors.D1.width to 34`. Use the original input units. Some values such as scale are unitless. Use the editable project master for expressions, arrays of points, new geometry and other schema changes, then refresh and build. Complicated edits can take several seconds.

### Preview joinery from chat

In **Design**, choose **Whole project** and ask the assistant to revise pocket-hole spacing or add screw joints. For an explicit wood assembly with up to 64 parts and 64 pocket patterns, the request includes the stock positions, sizes, pattern IDs and existing screw pairs. Review the outgoing request before sending it. Part-only chat stays scoped to the selected part.

Give the entry face, receiving piece, screw gauge and length, clearance diameter, and locations. Include pilot diameter and depth when known. The assistant can propose new straight joints and replace literal pocket counts or offsets in separate tables. Use a separate request for dimension changes. Studio checks the proposal and opens a source preview. Review the exact edits and findings before choosing **Save source**, or choose **Revert**. Regenerate the cut plan in **Shop Packet** when the saved revision changes.

For a recessed screw head, identify the existing joint and specify counterbore diameter and depth on its entry face. Studio retains the existing clearance centers and rechecks screw reach from the seat. For a two-layer bar pull, give the existing pull, backing piece, horizontal or vertical spacing, through diameter and bolt length. Studio locates the pair from the saved pull center and checks both layers. The preview includes the affected joint and fitting IDs.

If slide drilling details are missing, ask to mark each slide pending against its fixed support. Each drawer side and its support then carry a reminder in Build Along and selected-piece chat. The pending record creates no holes or fasteners. Clear it in the source only after checking the actual mounting pattern. See [hardware fields](wood.md#pulls-and-slide-patterns).

### Inspect and change a part

In **Design**, pick a body in the canvas or search **Parts**. **Isolate** hides the other bodies until you choose **Show all**. The visible span and minimum are axis-aligned bounds at the displayed pose. The measurement tool reports gaps between bounding boxes. Neither measurement establishes physical clearance.

For explicit wood stock, the inspector exposes literal XYZ values in single-line `size_in`, `size_mm`, `origin_in` and `origin_mm` arrays in named `[[extra_boards]]` or `[[extra_panels]]` tables. Width, depth and height follow assembly X, Y and Z. Enter values directly or select **Change this part** and try `set width to 14` with the offline assistant. The server limits that request to numeric fields of the selected part. **Whole project** clears the scope. Generated parts and formulas stay under their original parameters. Review mating pieces, operations and fittings independently.

Preview, undo, reset and explicit save use the existing checked revision workflow. **Build it** takes the selected stock ID to the matching shop step. **Open in Design** returns to the same revision. Use **Generate checked cut plan** after changing the design. A previous plan cannot supply stock positions for a different revision.

### Technical vs. Studio render mode

Both **Design** (including **Zen Visual Designer**) and **Motion & live drafts** include a **Technical / Studio render** toggle backed by a pinned, offline [Three.js `0.174.0`](../workshop/app/vendor/VENDOR.md) WebGL 2 PBR renderer served locally under `script-src 'self'` (zero CDN, zero Node.js build step, zero runtime network access).

- **Technical** (default) keeps the lightweight WebGL 1.0 CAD viewport with crisp edge lines, part picking, cutaway planes, explode spread, and click-to-measure gap rulers.
- **Studio render** displays the exact same live CAD meshes and units (Z-up, mm converted to m) using procedural grain-aligned wood textures, matte/satin/gloss painted finishes, metallic hardware, translucent keep-outs/glazing, procedural `RoomEnvironment` IBL lighting, soft shadows, grounded contact shading, and `AgXToneMapping`. Use **Hero** alongside **Iso**, **Front**, **Right**, and **Top**, and click **Export PNG** (**PNG 1080p** in Zen Designer) for a local `1920×1080` PNG still independent of window size. Stock Blender remains optional for path-traced hero renders.

For reproducible headless captures (still PNGs and folding-table WebM clips), run:

```sh
.cad/venv/bin/python -Es -m workshop.app.studio_capture --out out/studio-eval
```

Keep outputs under ignored `out/` folders so local captures stay out of Git.

| Renderer | Visual role | Typical timing | Dependencies | When to use |
| --- | --- | --- | --- | --- |
| **Technical WebGL 1.0** | Crisp CAD inspection with edges, picking, cutaway, explode, and click-to-measure | ~25–30 ms interactive frame | Built-in browser WebGL 1.0 (2D CPU fallback) | Modeling, gap measurement, clash review, and low-spec devices |
| **Studio render (Three.js `0.174.0`)** | Grain-aligned wood PBR, `RoomEnvironment` IBL, soft shadows, grounded floor, `AgXToneMapping`, and motion playback | ~25–30 ms interactive; ~130–250 ms per `1920×1080` PNG on headless CPU SwiftShader (faster on hardware WebGL); ~14 s per 48-frame `1280×720` WebM | Vendored ~743 KB ES modules under `workshop/app/vendor/` (zero Node, zero CDN) | Shop/catalog stills, folding-table motion clips, and everyday presentation without Blender |
| **Stock Blender Cycles (optional plugin)** | Path-traced global illumination, bounces, reflections, and denoising | Multi-second to multi-minute external renders | Optional `./cad setup --profile render` / `./cad apps render --install` (~400 MiB download, ~6 GiB disk headroom) | Opt-in path-traced hero renders and GPU qualification (`cad lab studio`, `cad hardware-probe`) |

## Zen Visual Designer

`./cad start` opens **Designer** by default. Select **Advanced Studio** to open the engineering views or **Settings** to change workspace preferences and model roles.

1. **Design**: Pick your active engine in the header pill (`Offline`, `OpenCode`, `Codex`, BYO API key, or `Ollama`) and describe what you want to build in plain language across all five supported domains — `wood`, `part`, `custom`, `plan`, and `profile` — for example:
   - `"shelves for 27-gallon black totes with yellow lids"` followed by `"paint it blue"` or `"make it 4 wide and 2 tall"` (`wood`)
   - `"Design an M6 steel mounting plate 100mm wide by 60mm tall and 6mm thick with 4 corner holes"` (`part`)
   - `"Custom 3D electronics enclosure box 120mm wide by 80mm deep by 45mm tall with 3mm walls"` (`custom`)
   - `"Draft a 14 ft by 12 ft workshop studio floor plan with one 36 inch entry door and two windows"` (`plan`)

   Or drop/paste a visual reference directly into the canvas or composer. **New concept** switches domains freely while saved projects remain locked to their existing domain. Drafts stay project-scoped with **New draft** and **Undo/Redo** across **3D Studio** (deterministic offline grounded geometry with recognizable tote/bin props) and **Photoreal** concept generation/editing (`gemini-nano-banana-3` or `gpt-image-2.6-flare` in personal non-`--demo` sessions). Switching concept history cards restores per-concept intake metadata so stale **Confirm dimensions** strips clear automatically. Concept snapshots and session metadata stay in `projects/<name>/concept/` outside dated `out/` folders.
2. **Form · Fit · Function**: Promotes the approved concept into a clash-checked `design.toml` across supported domains (`wood`, `part`, `custom`, `profile`, `plan`) — emitting native `units = "in"` (8-decimal precision for clash-free validation) when Imperial units are active on wood builds — runs a full deterministic build + validation, and surfaces three verification cards (**Form**, **Fit**, **Function**) alongside interactive 3D inspection (**Technical / Studio** PBR render toggle with **Hero** camera and **PNG 1080p** export, `Props` when applicable, `Hardware` when hardware meshes exist, `Measure` in Technical mode, `Cutaway`, and `Explode`). Promoted and reopened `plan` projects render an extruded 3D architectural shell (segmented walls at the standalone `2438.4 mm` / 8 ft assumed wall height, `25 mm` floor slab beneath `Z = 0`, 90°-open door leaves, and centered translucent window glazing) across Stages 1–2 in both **Technical** and **Studio** modes, while preserving Advanced Studio's 2D orthographic SVG view and scaled 2D drafting outputs (`plan.pdf`, `plan.dxf`). Quick finish swatches on woodworking builds update the saved design and sync back to Stage 1's active concept card while preserving saved concept history.
3. **Instructions**: Generates a clean, print-ready build guide listing **What You Need** (stock, finish/material, hardware, tools), verified dimensions and checks when applicable, an orthographic overview (`review.svg` with CSP-safe unit conversion), and numbered assembly steps with **Verify check** callouts.
4. **Build**: Opens the shop-floor **Shop Packet** with interactive checkboxes, Imperial `1/16"` / Metric toggling, cut/panel tables, and live stock recalibration.

For unattended browser QA without `data:`/`blob:` download prompts, follow the [hands-off Zen dogfood playbook](zen-dogfood.md) — prefer the agent's in-app browser when available (launching Studio with `--no-open`), using viewport screenshots plus headless `studio_capture.py`.

### Inspect a first wood draft

For a custom layout, describe the outside dimensions, openings, part counts and actual stock sizes. Include a cut list with the main view when available. Designer can place each part with [wood code mode](wood-program.md) and check its size and contacts against the transcribed rows. Compare those rows to the original sheet. A missing or misread label can still give a consistent draft.

In **Design → Parts**, select a row to highlight its members. Use **Isolate** to examine them and **Show all** to restore the assembly. Check the open spaces, matched blanks, fittings and joints. Some fittings highlight the stock they mount to. Review inferred spacing and proposed fasteners. A color sampled from the main photo is a visual estimate. Verify the species and coating separately.

Give each stock section its own purchase length, for example `Buy 8 ft 2x4s and 10 ft 2x6s`. If a nominal label could match two sections, state the actual dimensions. A longer board in another section cannot satisfy a shortfall. Where the plan gives a fastening pattern, name both members and the number per contact. A connection with an unknown count needs review before buying hardware.

For individual board layouts, choose **Parts → Save layout**. Drop the resulting `.wood.json` file or a single standalone wood program into **Design** for a checked local preview. This uses no provider and creates no project. Keep the reference images and chat separately. To check STEP and stock allocation from the same file, follow the [project preview guide](wood-program.md#preview-and-save-one-project-without-studio).

### From a prompt to a wood packet

In a new **Designer** draft, describe the size, material, door count, hinge side and number of shelves. For example, try “A plywood wall cabinet with one right-hinged door and two adjustable shelves, 26 inches wide by 13 inches deep by 32 inches high.” The single-bay cabinet uses the wood engine's pin-hole and concealed-hinge schedules. Inspect the assumed stock and back thickness. A wall case has no designed attachment to a particular building.

**Activity** shows reported stages. A versioned sketch is a local concept, distinct from a saved, checked project. The canvas displays generated geometry as it becomes available. **Follow stages** changes the camera when you choose a draft assembly group. **Stop following** hands camera control back to you. **Save & build packet** requests the CAD build and checks, then the stock plan. A failed stock plan can leave a valid CAD revision without layouts. The current packet is generated from checked files on demand.

**Try it** uses measured mesh extents for a space comparison. When geometry supports them, sliders show drawer travel up to the box depth, rotation about an assumed door edge, shelf settings at matched pin-hole levels, and declared wing or flip-top rotations. Opening the relevant door or doors unlocks the shelf positions. **Restart** restores the original pose. None of these operations writes a design change. Verify slides and hinge kinematics, supports, sweep clearance and loading separately. The [structural study](simulation-structural.md) requires a different boundary condition from a shelf on pins.

### Motion and live drafts

On a [swinging workbench](furniture.md) with `[cart_motion]`, open **Form · Fit · Function**
and click **Play** below the model. Pause anywhere or drag the angle slider.
The three layout buttons select 0°, 90° and 180°. **Detached** separates the carts
for inspection. Select any layout to reconnect them. **Frame only** hides the
sheet goods. The footprint follows all the wood, excluding fittings and exploded
spacing. The same controls appear in Advanced Studio's Design viewer and the
offline packet's 3D model. Playback is local to the view. It leaves the saved
design, verification results and exports unchanged. For these carts, swatches
preview a finish without rebuilding the frame. **Saved finish** restores the
project colors. Use a new project name when promoting a generated concept
from a design with an explicit frame.

Choose **Together** to swing both carts from 0° to 180°. With two pivots,
**Swing order** can also move either cart first. The slider then measures total
travel from 0° to 360°. The second cart starts when the first reaches 180°.
Changing the order returns to the start. Selecting the 90° layout switches
back to Together. The slider supports quarter-degree steps with the arrow keys.

Open **Collisions → Inspect swing** to see the current pose and a scan of the
selected path. The viewer samples at 0.25° and refines near potential contact.
Select a conflict to isolate the pair at peak overlap. For each clear category
within 25.4 mm, the list shows the closest sampled pair. **Touch** marks flush
contact. The magnified plan follows the current angle. Its blue part is the
second member of the pair. Red indicates overlap and amber indicates a possible
wheel swivel conflict. **Show all parts** restores the assembly. **Detached**
checks the separated pose only. The list still describes the connected swing.

Enter the largest distance from a swivel axis to the outside of its wheel or
brake in mm and press **Test radius**. The trial applies to every wheel and
stays local to this viewer. **Model** restores the saved assumptions. The
results identify hardware stations without geometry. The **Saved pose** badge
refers to the static CAD checks. Test the swing separately.

### Review a native assembly

Run [`cad assembly NAME`](review.md#native-solidcraft-assemblies) locally, optionally with `--all-studies`. The **Engineering** view shows the latest saved SolidCraft inspection for a project with `src/assembly.sc`. Check the version, solid and joint counts, static interferences and results of each sampled study. The panel rechecks the revision, native file and STEP digest before displaying the observations. It never starts a native engine. The separate swing viewer below uses the project's full comparison grid.

### Compare a recorded SolidCraft swing

When the checked revision has a SolidCraft comparison, **Inspect swing** also
shows the number of matching samples. Change the swing order or test a radius
to load the corresponding observations. During playback the readout identifies
the nearest native sample. Use **Snap to sample** or the arrow buttons to move
the 3D model to an exact recorded position. Select a pair and use the arrows
to watch its gap change in isolation. The plan detail follows that pair while
the SolidCraft readout shows the worst swivel gap across the assembly.
**Show all parts** restores the assembly.
**First difference** jumps to the first disagreement. Agreement compares the
overlapping pair IDs at every sample. It can include a conflict reported by both.

Studio reads an optional local `out/solidcraft-comparison.json` after loading the
checked wood mesh. No native process runs in the browser. The file is a record
of observations supplied by the project's comparison script. A matching digest
links it to the revision but does not authenticate its author. Review the
source run before relying on it. Draft geometry has no native comparison.

When a record includes a numeric `engine_version` such as `0.68.0`, Studio
shows the recorded version and checks `assembly_sha256` against the current
[`src/assembly.sc`](review.md#native-solidcraft-assemblies) before displaying results.
Editing that model makes the comparison stale. Regenerate the observations
from the new model before using the comparison again.

The version 1 document has `schema` set to 1, the checked `revision` name,
`record_sha256` for its checks.json, `source_sha256` for its design.toml and
`detector_sha256` for the exact cart-collisions.js used. Other required fields
are `assembly_sha256`, `swivels_sha256`, `engine_sha256`, zero `unchecked` and
`excluded` counts, and a `runs` array. Each run has a `radius` in millimeters,
`first` (the leading pivot ID, or null for simultaneous motion), and ordered
`rows`. Each row holds travel in degrees, signed swivel gap in millimeters
and an array of overlapping pairs. Pair identifiers are two station or piece
IDs in ascending order joined by `|`. The detector's `scan(first, observe)`
callback receives the exact travel and current findings at each sample.
Studio checks that every angle matches and compares the pair sets itself.
All runs together are limited to 2 MB, 24 routes and 50,000 samples.

The screen checks [moving cart envelopes](furniture.md#cart-interference-checks).
Hidden pieces remain in the analysis. A clear sample does not establish clearance
between samples or verify the actual hardware.

Open **Design → Motion & live drafts** to work on a separate versioned concept. Choose a draft or use **New draft** to start with the current static concept, a folding planer table or a linked slide and hinge. Standard Studio MCP clients retain read-only project access. See the [Designer MCP setup and joint format](zen-motion.md) to opt into draft editing.

- **Design** edits the named parameters or the joint definition. The viewport follows the selected draft. Click a component to see its size and driver. Pause **Follow agent** while exploring another pose. Local form edits stay in place if a newer revision arrives.
- **Intake** accepts local drawings, photos, video frames and timestamped captions. Review the source before applying a dimension estimate.
- **Study** checks the travel, including intermediate poses. Select a conflict interval to inspect the affected parts or use **Show closest approach** for the tool envelope.
- **Build** stages a checked version. Inspect the results and instructions before using **Save as new project**. Only an explicit local save creates a project. The existing master stays separate.

### Universal Visual Intake (Drop Anything → Build)

In Zen Stage 1, you can start directly from visual references alongside or without a text prompt.

**Multiple views.** Paste several pictures at once, paste them one at a time, drop a group, or select multiple files with **Attach**. The tray holds up to 12 references per build with a combined limit of 12 MiB. Switch the main view by selecting a thumbnail, remove any one with ×, or use **Clear all**. The main view supplies calibration and offline drawing callouts. Your notes and the selected domain apply to the whole set.

**Build from N** creates one concept. Zen keeps each original locally, creates a numbered overview for **Show N views**, and uses that overview for any selected vision provider. Each tile has its own scale. Verify each view against the original before using dimensions. Pasting alone never calls a model. If a vision engine is configured, select **Vision → Offline only** to keep this build local without changing the workspace settings. In **Motion & live drafts → Intake**, selecting or pasting several pictures attaches them together as one local draft revision.

- **Attach, drop, or paste (`<= 12 MiB`)**: Drag and drop a `PNG`, `JPG`, `WebP`, `SVG`, or `PDF` onto the preview canvas or composer, click **Attach**, or press `Ctrl+V` (`Cmd+V`) inside the prompt box to paste a clipboard image or screenshot (YouTube workshop frames, object photos, hand sketches, or McMaster-Carr-style PDF/image drawings). Uploads go to `POST /api/intake` using the same loopback `Bearer` or `--serve` session/CSRF boundaries; reference files stay private in `.cad/intake/` (copied into `projects/<name>/references/capture/` on promote) or stay in session memory/temp storage in `--demo`.
- **Start modes (`Standard 3D CAD` vs. `Photoreal First`)**: Choose whether intake lands immediately in grounded **3D Studio** geometry (`3d`) or opens with a **Photoreal** studio concept render (`photoreal`, defaulting from `designer.default_start_mode` in **Settings → Workspace**). In Photoreal mode, choose **Build 3D from this** (`action = "build_from_photoreal"`) anytime to extract geometry and switch into 3D Studio.
- **Domain routing & 2-point scale calibration**: Leave **Domain** on `Auto-detect` or override to `Woodworking`, `Mechanical Part`, `Custom 3D`, or `Floor Plan`. For raster drawings and photos, click **Calibrate scale** to pick two points on the image and enter a known distance in `in` or `mm` (converted to `span_mm`); PDF blueprints extract text and dimension callouts automatically.
- **Confirm dimensions** shows the source of each value. **Measured** covers printed callouts, calibration and confirmed inputs. **Estimated** marks inferred proportions. **Revised** means chat changed a dimension in the model. Hover for evidence and choose **Show original reference** to compare the drawing. Check every estimate before choosing **Apply dims**. The editor keeps the original precision of unchanged dimensions even when it displays rounded inches.
- **From drawing to Build Along**. For a single cabinet, check the shelf count, hinge side as viewed from the front, sheet thickness and back thickness. Try the door and shelf controls when the model has matching machining operations. Compare the original, chat and manual versions in concept history during the session. Choose **Save & build packet** to build the selected version and attach its source. In **Shop Packet**, select a piece or bore and ask about its schedule. **Play build** follows the cut plan, machining operations and assembly poses. Playback leaves the checklist for you to complete.
- **Fit limits**. The design depth includes the cabinet door. The motion view also counts illustrated hardware such as a projecting pull. A concealed hinge cup follows its door and uses the scheduled bore diameter and depth. The hinge linkage, mounting details and load capacity still need independent checks.
- **Vision & Blueprint Reading (`design_vision`)**: Open **Settings → Model roles** and choose **Offline capture** (default, including `--demo`), **Codex**, **OpenCode**, **Google Gemini**, **OpenAI**, **Anthropic** or **Local Ollama**. An online read sends a rendered page or numbered image sheet along with drawing hints, extracted text and your prompt to the selected provider. Verify dimensions against the original before use.
  - **Codex** requires a ChatGPT sign-in. **OpenCode** requires an ACP connection that advertises image input. Load the models in **Settings → Subscriptions**, then select an image-capable model in **Model roles**. Both routes bypass the Studio key store. OpenCode uses the provider configured for that model, whose usage limits and charges may apply. A failed subscription read stops the request. Photoreal image generation has a separate provider and may incur separate charges.
  - **Gemini Helium** is available for vision and both chat roles. Direct Gemini requests use [`gemini-helium`](https://docs.cloud.google.com/gemini/platform/models/guides/gemini-helium). Studio also accepts `gemini-4-helium` for direct Gemini. OpenCode model IDs are used as listed.

Under **Settings → Workspace**, **Load subscription models at startup** opts into model discovery for the configured chat, CAD and vision subscriptions. This setting defaults to off. Discovery skips demo sessions and cached lists. It sends no prompts or drawings and leaves each selected model in place.

### Read a woodworking packet with Codex

Start a **New draft**, choose Codex for **Vision & Blueprint Reading**, then attach one PDF. **Wood packet · all pages** sends a numbered overview and extracted text from all pages to Codex when you choose **Build**. Leave it unchecked for the usual single-page read. Packet mode accepts up to nine pages, 24,000 bytes of extracted text and 64 pieces. Use one rectangular-stock furniture assembly per draft. For a set, the review and quantities cover one item.

Expand **Check cut rows** and compare the quantities, stock sizes, units and rough lengths with the original. Studio checks the proposed pieces against the extracted rows and rejects duplicate IDs, overlapping blanks and a mismatched overall envelope. A consistent interpretation can still misread a drawing. The model notes are unverified. Confirm all placement assumptions and check the final assembly against the source.

**Save & build packet** creates an explicit wood project with the source PDF attached. Use Design or Build Along for questions about saved pieces. Edit individual boards in the project master. Overall resizing through Designer is unavailable for explicit boards. The local cut planner uses configured stock lengths and trim. The resulting layout and assembly groups can differ from the PDF. The pocket-hole markers use the jig defaults. Review straight holes, recesses, edge treatments, fittings and actual clearances separately.

Build Along shows joinery advisories from the checked revision on the relevant pieces during preparation and fitting. Review the full shop packet for project-wide warnings.

## Studio Home, machine badges & built-in agent

At the top of **Projects**, the Studio Header Strip pairs two passive panels with your project grid, while the left-rail station indicator links directly to **Fleet**:

- **This computer (machine-adaptation badges)**: displays the station summary (matching `./cad status`) and status badges (`Ready`, `Adapted`, `Optional`, `Check`) across **Core CAD**, **BIM & Architecture**, **Simulation**, **Rendering**, **Manufacturing**, **Enclosure Editing**, and **AI Agent**. Station capability probing runs outside the main session lock so project thumbnails and 3D models open immediately without waiting. Choose **Inspect capabilities** (or click the left-rail station button) to open **Fleet** for full hardware and resource checks. **Engineering** and **Manufacturing** also display a compact workflow banner showing how this computer runs the active area alongside the exact CLI command.
- **Build something new (Home Studio Agent)**: select **Offline commands** (default), **Subscription AI Engines** (**OpenCode ACP**, **Codex**), a BYO-key cloud provider (**OpenAI**, **Google Gemini**, **Anthropic**, **OpenRouter**), or **Local Ollama** (`127.0.0.1:11434` with an installed `model:tag`). Try starter prompts such as `Design an M6 mounting plate`, `Build a garage workbench`, `Draft a metric floor plan`, or `What can this computer do?`. When the assistant proposes a new starter template (`create_project`), it renders a proposal card showing the template, hardware, or units—nothing is created on disk until you explicitly choose **Create & build**.

## Work areas

On desktop, use **Collapse sidebar** beside the page name to make more room for your work. Hover over an icon or focus it with the keyboard to see its label. **Expand sidebar** restores the full menu. The browser remembers the layout for this Studio address. On tablets, use the navigation menu and press Escape to dismiss it. On phones, swipe across the row of navigation buttons.

With the machine skill enabled, type `machine recommend render` in the Workshop assistant, or substitute `preview`, `build`, `simulation`, `manufacturing` or `inference`. These exact requests run deterministically offline even with a cloud provider or Ollama model selected, and are excluded from subsequent model history. Use **Fleet → Machine capabilities** for per-job estimates and the [machine guide](capabilities.md) for the verification rules.

| Area | What you can do |
|---|---|
| Designer | Walk through the 4-stage **Zen Visual Designer** (`Design`, `Form · Fit · Function`, `Instructions`, `Build`) with conversational 3D/photoreal concept iteration, 3-pillar verification, print-ready build guides, and an **Advanced Studio** toggle. |
| Projects | Inspect machine-adaptation badges, start templates with the Studio Home agent, search by name, filter by type and see recent activity. Start a part, custom solid, profile, plan, building, architecture, cabinet or wood project. A stale or unbuilt design must be rebuilt before inspection. |
| Mesh assemblies | Open a [prepared set of STL parts](#build-a-mesh-assembly) from Projects. Build the assembly, inspect the fit coupon and save individual print files. |
| Design | Inspect nominal WebGL CAD meshes (with automatic 2D CPU fallback, cutaway, explode, keep-outs/hardware, click-to-select, and 3D Measure) or toggle **Studio render** (offline Three.js PBR with `1920×1080` PNG export), inspect a 2D plan, run fast geometry-only parameter previews, and discuss the saved revision with Offline commands, Local Ollama or a BYO-key AI provider. Appearance colors are illustrative. |
| Shop Packet | View inline `review.svg`, parameter and stock chips, sortable/filterable Cut List, Panels, Hardware & Bores, and Keep-outs schedules with live `mm`/`in` (`1/16"`) toggling, persistent per-revision shop checklists, **Print Shop Packet**, and allowlisted HTML downloads (`assembly.html`, `cutting.html`, `labels.html`, `shop-packet.html`, `model.html`). |
| Drawings | Switch from the review drawing to any generated PDF, move between sheets and zoom. Download the original PDF to print at actual size and check the scale bar. Screen pixels do not establish printed scale. |
| History | Compare an earlier build against the latest. Review the exact volume comparison for supported mechanical designs and changed features or door routes where available. |
| Materials | Search the catalog, inspect lots and quote history, generate cut plans and estimate project demand. Cabinet, building and wood jobs need a current cut plan. A priced subtotal excludes unpriced lines. Stock and quotes are read-only here. Use the [catalog commands](catalog.md) to record actual movements. |
| Manufacturing | Review the station manufacturing mode banner, select a compatible process, create example settings once, review and edit the displayed project TOML path, then reselect the process to read it back. Prepare and verify a package. Downloads are rechecked against the job digest. No equipment commands are sent. |
| Engineering | Review the station simulation mode banner, revalidate CAD, inspect assumptions, read an [independent design review](#inspect-an-independent-design-review) and run a compatible screening calculation. **Verify latest** checks for changed study evidence. Use the [simulation CLI](simulation.md) for optional native solves. A successful file check does not establish physical performance. |
| Skills | Enable or disable built-in guidance for this browser session. Inspect the actual guide text. Selection changes assistant context only. It grants no extra permissions. |
| Benchmarks | Download the [challenge pack](benchmarks.md), score agent submissions, review drawings, replay evidence and compare trial results. Inspect [software stack inventory, incumbent comparisons and adoption/skill readiness](#inspect-the-software-stack-and-candidate-benchmarks). Save JSON reports before stopping the server. Use [Vision comparison](#compare-vision-reports-offline) for separate drawing qualification results. |
| Fleet | Use **Inspect hardware** for CPU, memory, GPU, driver and [verified renderer](hardware.md) details. Use **Check availability** to plan a job and **Refresh queue** to monitor [local jobs](jobs.md). Run a local acceptance check, save its portable JSON, and import reports from other installations. Compare version, Python, dependency lock, engine fingerprint and measured results. Recheck each computer after updates. |
| Settings | In a personal session, configure per-role model routing (**Visual Design**, **CAD Edits**, **Enclosure edits**, **Photoreal Image**, **Vision & Blueprint Reading**), **Workspace Preferences** (units, imperial precision, Designer start mode/finish/props, wood stock/kerf/trim, default printer profile, viewer overlays/camera), discover/probe **Subscription AI Engines** (**OpenCode ACP**, **Codex**), and [manage local BYO API keys](#manage-api-keys) one provider at a time. |

The [manufacturing](manufacturing.md), [engineering](simulation.md) and [catalog](catalog-project.md) guides describe the data required for a real project. Verify physical fit, material properties, stock, loading, machine setup and professional requirements independently.

## Build a mesh assembly

For a prepared local set, open **Projects → the assembly card → Build assembly**. If the status already reads **Current**, choose **Validate**. The app reopens the saved 3MF, checks the transforms and compares it with the source meshes. **Lids off** hides lids and **Exploded** separates components for inspection. Click an entry in **Parts** to see the original print orientation. The **Assembled** button returns to the complete model.

**Exports** provides the multi-object 3MF for inspection, the print-oriented STLs for slicing and a JSON check report. Fit coupons remain separate from the assembled model. Check clearances, printer settings and physical fit before committing to a full print. Validation covers mesh integrity, individual bed bounds and overall dimensions. It cannot establish interference clearance or physical performance.

### Prepare local inputs

Use a separate `projects/NAME/src/` folder containing a data-only `assembly.json` and the listed millimeter binary STLs. Leave `design.toml` absent. Refresh the workspace after preparing inputs. The Custom template creates a different single-solid design. This workflow is available in the app only. Preserve the whole project folder for backup, including editable design sources and the source license. For ordinary assemblies, regenerate STLs in the original modeling tool and update the manifest after a source change.

The manifest contains the project `name`, display `title`, source commit `revision` (40 lowercase hex digits), two usable bed dimensions `bed_mm`, three assembled dimensions `size_mm` and a `parts` array. Use a combined minimum corner at the origin. Supply 1–32 parts with at most 150,000 triangles in total. Each part needs the following fields.

| Field | Meaning |
|---|---|
| `file`, `label`, `sha256` | Unique local filename ending in `.stl`, a unique display name and the lowercase SHA-256 of the original file |
| `role` | `base`, `panel`, `lid` or `coupon` |
| `axes` | Three signed source axes in output XYZ order. Use `[1,2,3]` for identity. Rotations only. |
| `offset`, `explode` | XYZ translations in mm after rotation. The second vector applies only to the exploded preview. |

Each build creates a new timestamped directory under `out/`. The app can retriangulate a straight edge by splitting an adjacent face at an existing collinear vertex. It records the split count and both file hashes in `checks.json`. Source files stay unchanged. Mesh builds do not execute project scripts.

### Edit enclosure

Prepared two-bay OpenSCAD assemblies have an **Edit enclosure** panel beside the 3D view. Select **20 mm taller → Preview change** for a local example. To use AI, choose a planner in **Edit with**, describe a supported change, then select **Review AI request**. Inspect the proposed dimensions and 3D geometry before saving. [Enclosure editing](enclosure-editing.md) covers the compiler, consent, limits, warnings and restore workflow.

### Enclosure planner defaults

In a personal workspace, open **Settings → Model roles → Enclosure edits**. Choose a provider and model, then click **Save default**. For Local Ollama, enter the full installed `name:tag`. The list shows the request formats supported by the enclosure editor. Saving a choice does not check account access, download a model or authorize a request.

Open **Design** on a [prepared enclosure](enclosure-editing.md) to use the saved planner. Changes under **Edit with** affect only the open editor. Reopening Design loads the workspace default. If a saved CLI is unavailable, choose an available planner explicitly. Review the destination, model and exact prompt for each request. Approving a new design version is a separate step. The demo uses offline commands.

**Offline commands** keeps the last saved model for each provider. **Reset to offline** clears the enclosure choices and leaves API keys and other model roles intact. The enclosure role is independent of **CAD Edits & Engineering Q&A**.

The CLI and Studio use the same `ai_roles.enclosure_edit` entry in the active workspace settings. Use `.\cad.cmd` in Windows PowerShell. These examples show how to inspect, select, return to offline commands and reset the role.

```sh
./cad ai settings --json
./cad ai settings --provider openai --model gpt-5-nano
./cad settings get ai_roles.enclosure_edit --json
./cad ai settings --provider offline
./cad ai settings --reset
```

## Manage API keys

Start `./cad app --open` or `.\cad.cmd app --open` on Windows. Open **Settings → API keys**, choose **Add key** beside the correct provider, paste the key into the masked field and choose **Save key**. The demo cannot access the credential store. Keep your session link private. Someone with access to the running session can replace, test or remove saved keys.

**Saved** confirms local storage only. Choose **Test** to send the saved key in an HTTPS header to the displayed provider. Each test makes one read-only request. No projects, prompts or images are sent. The app discards the provider response after checking its shape and shows the result until you leave or refresh the page. A successful check does not establish available credit, generation permissions or access to any particular model. Permission restrictions and network errors can prevent verification even with a valid key.

| Provider | CLI name | Access check |
|---|---|---|
| OpenAI | `openai` | [List models](https://developers.openai.com/api/reference/resources/models/methods/list/) |
| Google Gemini | `gemini` | [List models](https://aistudio.google.com/api-reference/models/list-models) |
| OpenRouter | `openrouter` | [Get current API key information](https://openrouter.ai/docs/api/api-reference/api-keys/get-current-api-key) |
| Anthropic | `anthropic` | [List models](https://platform.claude.com/docs/en/api/models/list) |

One key per provider is shared across CAD Workshop workspaces and checkouts under the same OS login. Windows uses Credential Manager, macOS uses Keychain and Linux needs an unlocked Secret Service session with `/usr/bin/secret-tool` (Debian or Ubuntu package `libsecret-tools`). If secure storage is unavailable the operation stops. CAD Workshop never writes these keys to project files, browser storage, benchmark reports or Git. Use a trusted computer and browser. Other programs running under your account may have access to your credential store.

Use **Replace** to overwrite the saved value or **Remove** to delete the local copy. Revoke compromised credentials separately with the provider. The app never displays the stored value. Decline browser password-saving prompts if offered.

The equivalent terminal commands use a hidden interactive prompt for `set`. Substitute any CLI name from the table. Never pass the key on the command line or in chat.

```text
cad ai keys list
cad ai keys set gemini
cad ai keys test gemini
cad ai keys remove gemini
```

The test command returns a nonzero exit status when access could not be verified. Saving a key grants no permission to run models. Confirmed enclosure requests use the selected provider's saved key. [Authorized synthetic Gemini trials](gemini.md) prefer a nonempty `GEMINI_API_KEY` in the trial process. **Test** always checks the saved value. Codex CLI sign-in, the local assistant, agent tools and cloud budgets are unchanged.

## Compare vision reports offline

Open **Benchmarks → Vision comparison → Load vision report** and select a local qualification `report.json` up to 1 MiB. The application replays the evidence offline and displays only the recomputed summary. It makes no provider calls and keeps the report out of the six-challenge benchmark session. Keep the original file outside the checkout. Reload the file after leaving or refreshing this view.

Compare scored attempts, correct fields, unknown readings, missed defects and false positives alongside median response time, peak process memory and cost. **Unavailable** means the evidence was insufficient to report a metric. Check failed attempts and partial memory coverage. Expand **Paired fields against Codex** when available to see which jointly scored fields improved or regressed. These comparisons are experimental. Replay cannot establish authorship or authorize spending, adoption or engineering changes.

Use `cad ai qualify pack --output NEW_DIRECTORY` to prepare the public drawing cases. Use `cad ai qualify run FOLDER --output NEW_DIRECTORY` to score collected attempts. Choose separate new output directories outside the checkout. Keep participant answers and evaluator controls separate.

## Inspect the software stack and candidate benchmarks

Open **Benchmarks** to switch between four sub-tabs (see [the benchmark guide](benchmarks.md#software-stack-and-candidate-registry) for CLI parity, gate rules and privacy guarantees):

- **Agent & Vision** — Run the six-challenge CAD agent benchmark and inspect offline vision qualification reports.
- **Stack Inventory** — Browse installed and optional components across nine capability slots with pinned versions, licenses, purposes and linked skills. The Assemblies slot shows SolidCraft separately from the B-Rep part engine. Filter by slot without launching native or candidate apps.
- **Comparisons** — Compare recorded candidates against the incumbent for a selected slot. Select **Trial template** to download a starter JSON payload (`stack-trial-<slot>.json`) matching the `cad stack record` schema, or choose **Load trial JSON** (up to 64 KiB) to validate and record a candidate trial in the local ledger. Select **Verify ledger** to replay the SHA-256 hash chain and check SQLite integrity.
- **Adoption & Skills** — Review each candidate's deterministic gate status, checklist, reasons and suggested companion skill. Enter a non-empty rationale and check **Skill reviewed** before selecting **Adopt** on a `comparable` or `superior_candidate` entry, or select **Reject** with a rationale to finalize a rejection.

Under **Adoption & Skills → Engine checks**, **Test SolidCraft CLI** and **Test Sculta 3D** run the registered local engines on a synthetic four-hole plate. The check records a result in the current workspace without changing the active stage. **Analytical reference only** means OpenSCAD did not produce a comparison mesh. Use **Start Shadow** to compare actual builds, **Move to Canary** after a passing result, and **Promote** only after three consecutive passes and review. **Rollback** restores the original engine. See the [rollout guide](benchmarks.md#staged-slot-rollouts-strangler-mode) for the supported part families and enclosure templates.

Adoption and rejection decisions are recorded in the local ledger only (`--demo` uses throwaway temporary storage). They never install candidates, execute candidate binaries or modify `pyproject.toml`, `uv.lock` or `setup/apps.toml`.

## Inspect an independent design review

Select a built project and open **Engineering → Independent design review → Inspect review**. The panel reads the saved review and local provider availability on demand. It never runs a model, sends a design, changes a budget or edits a project. Provider detection alone cannot establish access. Demo sessions skip discovery and personal review storage.

For a current review, compare each reading in millimeters with the saved CAD measurements. A **conflict** means a reading differs from its comparison target and may reflect an intentional change. **Unknown** means the reviewer could not establish a reading. Disagreements highlight fields with differing readings or findings across reports. Treat evidence as untrusted text. Agreement alone cannot approve a design. A single build supplies only a transcription check.

If a review is stale, the panel hides the old observations. Refresh the workspace after outside changes. To plan another review, run `cad ai providers` and `cad ai plan --project NAME` in the checkout. For a manual handoff, use `cad ai prepare --project NAME --output NEW_DIR` with a new private folder outside the checkout. Keep the measurements local. The optional [MCP summary](review.md#optional-independent-review-summary) exposes only state and counts.

## Check whether a job will fit

Open **Fleet → Machine capabilities**. Choose a task and enter any known RAM, VRAM and disk estimates for **one job** in whole MiB (1 GiB = 1024 MiB). Leave unknown estimates blank. Choose **Check availability** to sample this computer and see the suggested number of parallel jobs. Changing an input clears the previous advice.

- **Ready** means the checks passed for the supplied estimates. A sample reserves no resources. Check again if the workload changes.
- **Wait** means a limit was reached. Review the reasons before starting or retrying a job.
- **Needs review** calls out missing information or a check you need to perform. Unknown measurements stay separate from measured zeroes.

**Render history** shows saved probes and comparisons. A negative change means the edit, save and render cycle took less time than the CPU control. Historical results cannot enable acceleration. Expand **Software inventory** for detected tools or **Repeat this check from the command line** to reproduce the request. Use `cad machine refresh` to update a stale local record and [verify rendering separately](hardware.md).

Even in demo mode the hardware and availability checks read this computer. They launch no jobs, change no machine settings and add no device details to portable installation reports.

## Monitor the local queue

Open **Fleet → Local job queue** and choose **Refresh queue** to see counts by status and up to 50 recent jobs for the active workspace. Refresh again for a new snapshot. The demo leaves the personal queue unopened. Job details stay out of portable installation reports.

Review the project, task, reason, approved renderer, estimated memory and disk needs, and elapsed time. The estimates are in MiB. A dash indicates an unrecorded value. The approved renderer describes the plan. **Verified** shows the renderer recorded in a completion receipt. A retry gets a separate job ID. Select **Retry of** links to locate earlier attempts in the table.

The monitor is read-only. Use `cad jobs list` to review the queue from the terminal. Follow the [job guide](jobs.md) to start work, cancel a job or retry a failed attempt. Before retrying, check the failure reason and review available resources with `cad jobs plan`. Use `cad jobs retry ID --cpu` only for an intended CPU render retry.

## Assistant and privacy

### Connect Studio chat to Codex

Open a personal Studio session with `cad start`. In **Settings → Subscriptions**, load the models available through your local Codex ChatGPT sign-in. In **Model roles**, choose Codex and a listed model for each chat you use.

| Role | Where it applies |
| --- | --- |
| Visual Design & Ideation | Designer prompts and revisions. A faster conversational model suits frequent changes. |
| CAD Edits & Engineering Q&A | Project chat, Design and Build Along. Choose a model suited to interpreting dimensions and proposing edits. |

**Build Along** opens under **Shop Packet** and the **Build** tab. Select a piece or a face operation, then ask a question. For example, “Which face is this bore on, and how far is its center from the edge?” **Review prompt** shows the selected piece, current step and available operation details before sending. Each piece keeps its own conversation while the guide is open. Use **Open in Design** to preview edits and review them before saving.

If a checked wood model falls outside Designer's draft limits, **Open Design chat** takes you to the saved project. Its Build tab remains available. Demo sessions and standalone HTML packets keep subscription chat off. The [paper template](templates.md#print-one-piece-from-studio) downloads locally without a model request.

### Choose what to send

The default **Offline commands** mode runs locally without sending data to any model. On **Projects**, it can propose vetted starter templates (`create_project`) that require an explicit **Create & build** click. In **Design**, it supports dimension lookups, review findings, revision history, enabled skill guidance, single or multi-parameter edits (`set width to 88`, `make width 10 mm wider`), and `machine recommend` queries. Type `help` for examples. Questions refer to the saved revision. Proposed parameter edits only populate the preview—you decide whether to save.

For open-ended conversation on **Projects**, **Design**, or **Zen Designer**, select **Subscription AI Engines** (**OpenCode ACP** or **Codex App Server**, which run inside empty read-only temporary sandboxes, refuse all reverse tool/filesystem/permission requests, support live **Stop** cancellation, and stay disabled in `--demo` — see the [Studio agent plan](studio-agent-plan.md)), a **BYO-key cloud provider** (**OpenAI**, **Google Gemini**, **Anthropic**, or **OpenRouter** using a key saved in **Settings → API keys**), or **Local Ollama** (`127.0.0.1:11434`, verified `model:tag`; you can also pass `--model MODEL` on launch to default to Ollama). Before sending to an unconsented provider (or whenever **Review prompt** is checked), the Studio opens **Review AI request** showing the provider, model, context summary (`mode`, project, skills, history turns, prompt byte size), and a collapsible prompt preview:

- Choose **Cancel** to discard the request without calling the provider, or **Send to &lt;Provider&gt;** to execute one bounded request (with no retries, no provider fallback, and OpenRouter pinned to a single vendor with data collection denied).
- Optionally select **Allow for this session** to allow further requests for that provider and scope (Studio Home or the current project) without re-prompting during the active server session; check **Review prompt** anytime to inspect the next request before sending.
- Cloud API keys are disabled in `--demo` sessions. Local Ollama requests verify the local model digest and refuse `:cloud` / remote tags, though sending design context still shares the saved revision's kind, measurements, parameters, assumptions, findings, and enabled skill summaries with the configured service. The app never auto-saves edits, never auto-creates projects, and never passes model replies to shell tools. A response may be incorrect.

The app binds to IPv4 loopback only, on an automatically selected port unless you pass `--port`. Use it on a trusted computer with trusted projects. Keep the session URL private. Anyone with that link and access to the running local service can edit projects. Never forward the port or share the link. The URL fragment becomes a per-tab credential and is removed from the address bar. The browser keeps the active selection and enabled skills in session storage. Chat and imported fleet reports stay in page memory until reload. Closing the tab does not stop the server.

## Self-hosting (`--serve`) & headless credentials

By default (`./cad start` without `--serve`), CAD Workshop stays strictly bound to `127.0.0.1` with an ephemeral fragment token. To host Studio for a LAN, Tailscale tailnet, or VPS behind a reverse proxy, opt into `--serve`:

- **Configure owner auth**: run `./cad auth set-passphrase` (or configure `--trusted-proxy` IP/CIDR allowlists). Startup refuses non-loopback `--serve` if neither a passphrase nor a trusted proxy is configured.
- **Launch `--serve`**: run `./cad start --serve --bind 0.0.0.0 --port 8765 --public-origin https://cad.example.com --no-open` (plus repeatable `--trusted-proxy` and `--auth-header`, defaulting to `Tailscale-User-Login`).
- **Sessions & multi-device sync**: passphrase logins at `/login` (`POST /auth/login`) issue `HttpOnly; SameSite=Lax` cookies (`Secure` over HTTPS or trusted `X-Forwarded-Proto: https`), reverse-proxy `Host`/`Origin`/`X-Forwarded-*` checks stay restricted to configured proxies and `--public-origin`, mutating endpoints acquire per-project write locks, and connected browsers receive live SSE updates over `/events` (with a **Sign out** control and live-sync badge in the header).
- **Headless API key vault**: on headless Linux/Docker hosts without OS Keychain / Credential Manager, BYO keys remain fail-closed unless you opt into `CAD_VAULT_PASSPHRASE` (encrypted `.cad/vault.enc.json` at mode `0600`) or explicitly set `CAD_ALLOW_ENV_KEYS=1`. See [the deployment guide](../deploy/README.md).

## Workspace settings & live sync

Workspace preferences and model role assignments are stored in `.cad/settings.json` inside the active personal workspace (in `--demo`, changes stay in session memory and never touch `.cad/settings.json` on disk):

- **Studio UI**: open **Settings** from the Zen header or Studio sidebar. Use **Subscriptions** to load models and **API keys** to manage credentials. Use **Model roles** (**Visual Design & Ideation**, **CAD Edits & Engineering Q&A**, **Enclosure edits**, **Photoreal Concept Images**, **Vision & Blueprint Reading**) and **Workspace** (display units, `1/8"` / `1/16"` / `1/32"` imperial precision, Designer start mode, default finish, prop visibility, woodworking stock preset/kerf/trim, default printer profile, and 3D viewport overlays/camera).
- **CLI**: inspect and update the same schema from the terminal:

```text
cad settings list [--category CAT] [--json]
cad settings get KEY [--json]
cad settings set KEY VALUE [--json]
cad settings reset [KEY ...] [--category CAT] [--json]
```

- **MCP (`cad mcp --studio`)**: exposes read-only `list_settings` by default; pass `--allow-settings` (or `--allow-actions`) to enable `set_settings` (with `dry_run` preview) and `reset_settings`.
- **Live SSE sync**: both local loopback sessions (authenticated `GET /events` via `Authorization: Bearer`) and `--serve` sessions watch `.cad/settings.json` and push `settings_changed` events immediately so Studio tabs update live without losing unsaved chat drafts.
