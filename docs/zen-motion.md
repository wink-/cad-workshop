# Zen live drafts and motion studies

In **Design → Motion & live drafts**, start a separate concept, choose a live draft or import the current Zen concept. A local Studio session and a Designer MCP process use the same workspace. Run `cad workspace show` from the checkout that launched Studio to check it. A demo session uses temporary storage.

## Enable draft editing

Generate an opt-in local client configuration with the launcher for your system.

```powershell
.\cad.cmd mcp --studio --allow-designer --config
```

```sh
./cad mcp --studio --allow-designer --config
```

Keep this configuration private. Restart the client with the generated arguments to enable the 12 tools below. A project-scoped session cannot enable these tools. Plain `--studio` keeps its existing permissions. This option allows access to the workspace's live drafts, their evidence summaries, and local CAD builds. It grants no provider, machine, settings-write or master-approval access.

| Tool | Purpose |
| --- | --- |
| `designer_list` | List drafts by most recent activity. |
| `designer_create` | Supply a new `name` and `kind`. Use `wood`, `part`, `profile`, `custom`, `plan`, `folding` or `assembly`. |
| `designer_status` | Get the latest digest, editable definition, evidence and up to 30 history entries for a name. |
| `designer_intake` | Attach a primary `data_url` with `filename`, `mime_type` and optional frame time in `seconds`. Use `additional_references` to attach more views in the same revision. |
| `designer_video` | Send a timestamped `transcript` and optional YouTube `url`. Review the returned dimension IDs, actions and joint hints. |
| `designer_revise` | Edit a static prompt, specification or dimensions, replace an assembly definition, change folding parameters, or map field names to candidate IDs in `bindings`. |
| `designer_restore` | Restore a previous `revision` digest as a new revision. |
| `designer_preview` | Get a preview summary. Set `geometry` to true to include static meshes or sampled transforms within the MCP response size limit. |
| `designer_pose` | Set `position` from 0 to 1 for the selected live assembly. |
| `designer_study` | Check 2–1,001 evenly spaced positions using `samples`. |
| `designer_promote` | Prepare an isolated candidate, run checks and return the report. |
| `designer_instructions` | Read the guide for the prepared revision. |

Except for list, create and status, send `name` and the latest `digest` on every call. Take the new digest from each edit response. If another editor has changed the draft, inspect the new status before reapplying an edit. Changes invalidate the attached build. Moving the slider leaves the geometry revision intact.

## Attach several views

In **Intake**, paste or select the views together. For MCP, send the primary file at the top level and an array of objects with `filename`, `mime_type` and `data_url` under `additional_references`. Each draft holds up to 12 references. A single upload can contain at most 12 MiB of decoded files. The response includes the new draft digest and the uploaded `intake_ids` in order.

The motion workspace processes references offline. Set `adopt` to true only when you want the offline interpretation to replace a static concept. For a linkage, use the evidence to revise parameters. To use a configured vision model, start in [Zen Visual Designer](app.md#zen-visual-designer) and import the resulting static concept into a draft.

## Work from video

1. Create a draft and open **Intake**. Attach photos or select a local MP4 or WebM and pause on a useful frame. **Attach current frame** records the still and its playback time. The full video stays in the browser.
2. For YouTube, paste the source URL and timestamped text from **Show transcript**, or import a TXT, SRT or VTT file. An agent can supply exported captions through `designer_video`. Studio processes the supplied text offline. The URL identifies the source and provides links to timestamps. It does not trigger a download or transcription.
3. Review the snippets under **Video evidence**. Captions may contain misheard numbers, repeated values and unrelated construction steps. A shared unit in a size pair is labeled as inferred. With a local clip loaded, selecting a candidate seeks the player to its timestamp when possible.
4. Select the target parameter and use **Apply as estimate**. To do the same over MCP, send a binding such as `{"arm":"d1"}` under `bindings` after checking that candidate. The folding example uses inches. Static length keys ending in `_mm` use millimeters. Estimates retain their source evidence. Verify actual stock and tool dimensions separately.

## Define an assembly

Choose **Linked slide and hinge** for an editable example. Adjust the drive fields or expand **Joints & bodies** to edit JSON. Pass the same definition in `spec` on creation or `assembly` on revision. All rest positions use world coordinates in millimeters with Z up. A single normalized input drives the joint tree. Put parents before children. The root is `ground`.

```json
{
  "joints": [
    {"id": "carriage", "type": "slider", "travel": [200, 0, 0]},
    {"id": "leaf", "type": "hinge", "parent": "carriage", "pivot": [0, 0, 20], "degrees": 90}
  ],
  "parts": [
    {"id": "base", "joint": "carriage", "center": [50, 0, 10], "size": [100, 60, 20]},
    {"id": "panel", "joint": "leaf", "center": [70, 0, 25], "size": [140, 40, 10]}
  ],
  "floor": 0
}
```

- A `fixed` joint follows its parent. A `slider` adds its travel vector in the parent's frame.
- A `hinge` rotates in XZ about a Y-axis pin. Positive angles turn +X toward +Z. A `parallel` joint also takes a `follower` point. Its follower moves around the pivot while the body retains the parent's orientation.
- Optional `constraints` entries such as `{"a":"tray","b":"rail","point":[10,0,50]}` compare two transformed copies of a joint point. Both joint IDs must exist. These checks detect an open linkage. They do not solve for missing drives.
- Parts are boxes or Y-axis wheels. Optional `holes` entries are local X and Z offsets from the body center and a through diameter. Mark a tool envelope with `"role":"prop"`. Use up to 48 joints, 96 bodies, 64 closure checks and 32 mesh groups for export.

## Review a folding table

The **Folding planer table** example keeps an orange tool envelope fixed on shelf 2 as three platforms travel from tower to table. The parameters are examples. The folding leg length follows the pivot, worktop and caster datums. Click a part to inspect its driver and dimensions.

Use **Study → Check travel**. Select a conflict to jump to it. Red marks show the reported intervals. **Show closest approach** uses the smallest signed separating-axis margin between a tool and a moving body. A negative result indicates overlap. The study samples oriented boxes, bounds wheels conservatively and treats bores as solid. Surface contact is permitted. It checks floor penetration and loop closure. Thin conflicts can fall between samples. The viewport interpolates poses for playback.

Switch between **Technical** and **Studio render** in the viewport toolbar to inspect the same folding linkage with PBR materials (birch decks, warm frame members, darker linkage rails, metal mounts, rubber wheels, and satin orange tool envelope), `RoomEnvironment` IBL lighting, soft shadows, and swept-bounds framing. Choose **0.5×**, **1×**, or **2×** playback speed with fixed-step deterministic time stepping (`1/60 s`). Clash checks remain authoritative in both modes—reported conflicts keep high-contrast red highlighting in **Studio render** without hiding or altering geometry. In **Studio render**, click **Export PNG** for an offline `1920×1080` still or **Export WebM** for a local folding/unfolding video (`MediaRecorder` where supported by the browser). For reproducible headless frame captures (matching SHA-256 across repeated captures of the same pose), run `.cad/venv/bin/python -Es -m workshop.app.studio_capture --out out/studio-eval` on a machine with local Chrome or Edge.

**Build → Prepare CAD** repeats the study at 901 positions. A failed study blocks promotion. Zen reopens start, middle and end STEP exports, compares solid count, overall size and volume, then validates the rest-pose mesh assembly. **Review instructions** opens the checks for this draft. **Save as new project** requires local confirmation and an unused project name. The saved assembly includes `src/mechanism.json`, the draft snapshot, capture references and `out/motion/` with the checked poses and study. The mesh review bounds are virtual.

Check physical dimensions, fasteners, tool retention, stops, locking, strength and stability before considering fabrication. No motion study here establishes load capacity or safe operation.
