# Edit an enclosure in the app

Open `cad app --open` from the installed workshop. On Windows use `.\cad.cmd app --open`. Choose a prepared enclosure in **Projects**. Its **Design** page shows the saved assembly, a version number, **Edit enclosure** and the parts list. On narrow screens scroll below the model.

For a shortcut straight to **Design**, run `cad app --open --project NAME` with the local project folder name. The project name stays out of the session URL. If the project is unavailable, the app opens Projects.

## Try one local change

1. Leave **Edit with** on **Offline commands**. Select **20 mm taller** or type a command. Click **Preview change**. A rebuild can take a few minutes.
2. Switch between **Saved** and **Preview**. Inspect the changed values, affected parts, warnings and model. Try **Lids off** or select a part to inspect its print orientation.
3. To adjust the proposal, enter a follow-up such as `5 mm shorter` and select **Revise preview**. Follow-ups use the preview values. The app regenerates the cumulative changes from the saved version. An unsuccessful request leaves the last good preview available.
4. **Reject** discards the preview. **Approve** saves a new version of the exact reviewed build. **Validate** reopens it. **Exports** includes the editable OpenSCAD source, individual print STLs, an assembled inspection 3MF and a check report.
5. To undo a saved change, open **Version history** in the edit panel. Select an earlier version, preview and approve it. This adds a version. The original is always v0.

Open **Available changes and limits** for project-specific ranges. Examples include `set lid thickness to 7 mm`, `add 1 vent`, `9 vents`, `round the outside corners`, `add lid grips` and `move the power switch to the rear`. The first vent request adds one to the count. The second sets an absolute count. Separate commands with “and”. A change to lid cap thickness alone preserves the base height. Power connectors tied to a board cannot move with the switch. Keep cutouts, wiring, vent spacing and screw engagement under review.

## Choose an AI planner

Save a default under [Settings → Model roles → Enclosure edits](app.md#enclosure-planner-defaults), or choose a provider and model under **Edit with** for the open editor. Enter a request like “Give me one extra slot above the processor and round the outside corners to 2 mm.” Choose **Review AI request**. Check the destination, model and full Workshop prompt. **Cancel** stops here. **Send once** or **Run once locally** authorizes one planning turn. Review the resulting local preview separately. Never type keys, personal data or private notes into the request.

| Planner | Requirements and scope |
|---|---|
| Offline commands | No model or inference account. Fixed grammar, local geometry only. |
| OpenAI, Google Gemini, Anthropic, OpenRouter | [Save the selected key](app.md#manage-api-keys) on this computer. Each confirmed request can incur charges. For OpenRouter the selected model determines the displayed upstream provider, either OpenAI or Anthropic. Routing fallback is disabled. A key access check does not verify model access. |
| Codex CLI | Installed CLI 0.177.4 with a ChatGPT login. A single ephemeral turn runs in a temporary directory with tools disabled. The CLI adds system context, which can include the temporary directory path, and may consume subscription limits. Global Codex instruction files block this mode. |
| Local Ollama | Installed CLI, running trusted local-only server, accessible local weights and an explicit model tag. Check the service's network and retention settings. Workshop downloads no model. |

The app constructs a prompt from the typed request and the supported control names, descriptions, current values and limits. It attaches no files, project names, renderings or chat history. Typed text and dimensions can identify a design. Check the provider's privacy terms before sharing. The demo has no AI editing. The model list describes supported request formats. Verify account access separately. The app does not retry a failed plan, switch providers, or authorize a separate trial. Synthetic benchmark budgets do not cover interactive edits. See the [planner evaluation](opencode-planner.md).

The model can propose absolute numeric values only. The app rejects invalid JSON, duplicate fields, unsupported controls, out-of-range values, insufficient base height and inadequate material between vents. Only numeric literals enter the prepared template. Model text never becomes CAD code. Check for misinterpreted requests before approving.

## What the checks cover

The isolated compiler rebuilds the affected components. The app checks mesh connectivity and orientation, positive volume, individual bed bounds, expected component dimensions, assembled bounds, lid placement, unchanged reference coupon and 3MF round-trip. It samples vertical rays through the processor slots and compares horizontal sections of the assembly. New increases above the overlap tolerance block a generated edit. A restore shows the saved intersections. Existing overlaps can indicate real interference. Investigate before printing.

These samples can miss contact between planes. They cannot establish full clearance, connector access, thermal performance, print quality or hardware fit. Verify the slicer setup, material, tolerances, test coupon and physical assembly independently. A successful preview is not engineering approval.

## Prepare and transport a project

Start with [a built mesh assembly](app.md#build-a-mesh-assembly) and install the [isolated OpenSCAD compiler](scad-runtime.md). Regular mesh assemblies remain viewable without it. This editor supports an explicitly prepared family of two-bay assemblies. A mesh alone cannot supply parametric intent.

Place a reviewed, private `edit-profile.json` beside `src/assembly.json`. Use the following fields.

| Fields | Meaning |
|---|---|
| `master`, `source_sha`, `manifest_sha` | Basename of the self-contained original SCAD file and SHA-256 hashes of the original master and assembly manifest |
| `selectors` | Seven distinct values of the SCAD variable `part`, in manifest order. Coupon, two bases, two front panels, two lids. The last lid contains the adjustable grille. |
| `template` | Self-contained reviewed source with numeric placeholders such as `@height_mm@`. Bind each control to its intended feature. No imports or external assets. |
| `defaults`, `limits` | Original numeric values and inclusive low/high pairs for the same keys. Require `height_mm`, `lid_mm`, `vent_count`, `vent_width_mm`. Optional controls are `corner_mm`, `grip_mm`, `rear_switch` and `gland_x_mm`. |
| `min_base_mm`, `min_web_mm` | Reviewed lower bounds on base height and material between slots |
| `vent_origin`, `vent_span_mm` | First slot's left X edge and interior Y sample in lid print coordinates, plus the distance from first to last left edge |
| `pipe_template` (optional) | Reviewed Sculta-Pipe source per selector, using the same `@name@` placeholders as `template`. Only used when the `mesh_compiler` rollout is in `shadow`, `canary` or `promoted` (see [staged slot rollouts](benchmarks.md#staged-slot-rollouts-strangler-mode) and the [Sculta skill](../.agents/skills/workshop-stack-sculta/SKILL.md)). Excluded from the profile fingerprint, so adding it does not invalidate saved versions. |

Check the dependencies in [enclosure.py](../workshop/app/enclosure.py) against the actual source. Bases grow along print Z, front panels along print Y and inverted lids sit at the assembled height. Verify the default geometry and affected selectors before enabling a profile. Keep profiles with their project. Never commit private profiles or their masters.

Back up the **entire project directory**. v0 uses the original files. Approved versions are under `revisions/NNNNNN/NAME/` with their own `src/` and `out/`. The adjacent `record.json` pins the parent, source and build hashes, numeric values, planner and checks. A restore also identifies its source version. The app selects the latest contiguous version. Do not renumber these folders or replace the original inputs. If a version fails validation, preserve the files and inspect a known-good backup in a separate location.

One session holds one current preview and one pending model confirmation. A new preview supersedes the old token. Confirmations expire after five minutes and are consumed before generation. Previews and prompts are absent from the version history. Closing a tab does not stop the local service. Stop the server to clear its remaining in-memory state.

## Troubleshooting

| What you see | What to do |
|---|---|
| **Build assembly** | Build the source meshes and check for **Current** before editing. If a build fails, inspect the manifest, file hashes and print orientation. |
| **Parts** with no edit panel | Check for the prepared profile and matching source master in the selected project's `src/` folder. A fresh checkout contains no personal designs. |
| **Isolated OpenSCAD unavailable** | Check the [compiler installation](scad-runtime.md#prepare-a-station) on this machine. Saved assemblies can still be viewed and exported. |
| A provider request fails | Check the selected account, key or local model. Try a supported offline command to test geometry generation independently. A new model attempt requires fresh confirmation. |
| The design changed during a preview | Refresh the workspace and review the latest saved version before repeating the edit. A stale approval cannot replace it. |
