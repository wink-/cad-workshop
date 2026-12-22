# Design review, agent skills and MCP

From the workshop root use `./cad` on macOS or Linux and `.\cad.cmd` in Windows PowerShell. The following examples use new local project names. Choose unused names. The workshop works offline after installation, including the comparison sheets and 3D viewer.

## Try a comparison

```sh
./cad new part fixture --type plate --hardware M4
./cad build fixture
./cad validate fixture
./cad review fixture --json
```

Edit `projects/fixture/design.toml` and change only `pitch_x_mm` from 60 to 54. Then run

```sh
./cad build fixture
./cad validate fixture
./cad revisions fixture
./cad compare fixture
```

Open the printed HTML path. Toggle **Before**, **After** and **Overlay**. Orange marks old locations and teal marks new ones. Each bore moved 3 mm toward the middle. The nominal STEP comparison should find about 248.39 mm³ added and just as much removed. Both parts have the same volume. The overlay shows bore circles and overall bounds. The two expandable review drawings show the actual outlines.

To test a fixed interface, try `./cad compare fixture --lock pitch_x_mm`. This deliberately returns a nonzero status and reports LOCK_CHANGED. Lock names come from the baseline review’s metrics or features. Repeat `--lock` for multiple requirements. Locks are exact comparisons of the reported values for this invocation. Use the dedicated tolerance checks for physical measurements. A bore number refers to its schedule position. Confirm correspondence after a generator or pattern change.

- `cad review NAME` uses the latest revision. Use `--revision ID` to inspect an earlier one.
- `cad compare NAME` uses the latest two builds. Choose explicit IDs with `--base ID --target ID`. An ID is the timestamped folder name from `cad revisions NAME`, independent of the printed sheet revision.
- `--json` returns machine-readable results. Comparison JSON mode leaves the filesystem alone unless `--html` is included. HTML sheets are single files under the project's ignored out folder. They contain dimensions, drawings and room names. Keep them private.
- Review checks all exported file hashes against the recorded manifest. The newest build must also match the current design. An older record is a historical snapshot. Use `cad validate NAME` to reopen and measure current geometry. Hashes detect file changes against a trusted local record. They cannot authenticate an edited manifest.
- Compare nominal STEP in the common project frame. The printer profile and compensated diameters appear separately. Changing only the profile must not move nominal bores. The radial clearance metric uses the lower accepted bore diameter and nominal shank. Check the actual hardware.
- Some changes, such as a title or an explicit dimension witness, may appear only in changed input sections or the drawings. Check the brief and the complete exports before approval.

## Doors, rooms and framing

```sh
./cad new plan studio
./cad build studio
./cad review studio --strict
```

Door paths use the actual wall thickness and uncut room boundaries. An exterior door connects a room to the outside. Each interior door adds a link. Windows never count as doors. Look for the route through D1 and D3 to Office. Remove the D3 row, rebuild and run `./cad compare studio`. The lost path is reported even though the room area stays fixed. Build and validation show warnings so that a partial plan can still be drawn. With `--strict`, review and comparison return a nonzero status for warnings. A deliberately sealed room can be acknowledged for a single review with `./cad review studio --strict --allow-sealed Office`. The room remains in the result. Recheck duplicate room names and automatically assigned labels after edits.

Door connectivity checks only topological access. Obstructions, clear widths, accessibility, code and fire safety require separate review.

For a shed, run `./cad new building shop` and `./cad build shop`. Change D1's offset from 22.25 to 50.25 in the inch starter. Rebuild and run `./cad compare shop`. Expect one fewer stud, 159 cuts and revised base plates. Changed cuts are grouped by wall or host, opening and role. Repeated pieces are counted. The rows show section size, long and short lengths, and end angles. The takeoff includes net and allowance values. Identical cuts that moved are still interchangeable in the cut count. Check their positions in components.csv and the framing view. Use `--lock opening.D1` when a door must remain fixed.

Building models are conceptual. Confirm stock, loads, framing details, foundations, connections and permits independently.

## Native SolidCraft assemblies

Use a checked Workshop project and a trusted, self-contained SolidCraft model in `src/assembly.sc`. The native file defines the assembly and its joints. Workshop continues to build everyday parts with build123d. Check that the native geometry represents the intended design. The revision hashes identify the files used together and cannot establish dimensional agreement between independently authored masters.

```sh
./cad stack rollout status --slot assembly --probe
./cad example assembly --json
./cad assembly NAME
./cad assembly NAME --study "Open" --samples 181 --json
./cad assembly NAME --all-studies --json
```

The [disposable example](../examples/assembly/swing.json) checks a lever and stop without opening a project. Expect 13 clear samples in Swing and an intentional collision at steps 15–21 of Overtravel. It passes only when both results match.

The first project inspection lists saved studies and checks every body at the saved pose. Each run writes a new local inspection with a static 3D viewer, `assembly.step` and `inspection.json`. The report includes the engine version and binary hash, native source hash, checked revision, joints, static interferences and any requested study results. Workshop reopens the STEP with OpenCascade and verifies solid validity, count, bounds and volumes. Static clashes appear in red. Check the motion results for colliding occurrence pairs and their step ranges.

Use a study's exact name. The default is one sample per step including both endpoints. Select 2–1,000 samples explicitly for longer studies. A collision returns a failing exit status and a report. An unchecked, truncated or stopped run cannot pass. A clear sampled study can miss contact between samples. For fine or uneven sampling, compare explicit `motion.play` steps and complete `inspect.interference` queries against the independent detector. See [Studio swing comparisons](app.md#compare-a-recorded-solidcraft-swing).

Discovery checks `CAD_WORKSHOP_SOLIDCRAFT_ASSEMBLY_CLI`, then `CAD_WORKSHOP_SOLIDCRAFT_CLI`, then the local `.cad/assembly/solidcraft-cli` (`.exe` on Windows), then normal CLI discovery. Use an absolute path for an override. A missing explicit selection fails closed. A portable CLI in this checkout is optional. Verify its release digest before use and keep it outside Git. No SolidCraft installation is required for parts.

Use `--engine solidcraft` for `src/assembly.sc` or `--engine build123d` for `src/assembly.toml` when both exist. Requesting motion selects SolidCraft. A project with only the TOML source keeps the component workflow below.

## Assembly and fastener checks

Use a fresh default plate for this exercise. Create the assembly definition with the following commands.

**macOS or Linux**

```sh
./cad new part joint --type plate --hardware M4
./cad build joint
mkdir -p projects/joint/src
cp -n examples/assembly/assembly.toml projects/joint/src/assembly.toml
./cad assembly joint
```

**Windows PowerShell**

```powershell
.\cad.cmd new part joint --type plate --hardware M4
.\cad.cmd build joint
New-Item -ItemType Directory -Force projects/joint/src
[System.IO.File]::Copy("$PWD/examples/assembly/assembly.toml", "$PWD/projects/joint/src/assembly.toml", $false)
.\cad.cmd assembly joint
```

The upper plate face is at Z = 5 mm. The 0.8 mm washer seats a 12 mm screw at 5.8 mm. Check inspection.json beside the viewer or run `cad assembly joint --json`. Expect a 0.25 mm nominal plate-to-screw gap, contact through the washer, and one connected group. Shift the bolt 2 mm in X and recheck for a CLASH. The CLI writes the overlay viewer even when the check reports an interference. The source remains unchanged.

- Keep the editable definition in `src/assembly.toml`. Use 2–64 `[[items]]` with unique portable IDs, a `source` and `at_mm = [x,y,z]`. At least one item must use `source = "model"` for the latest nominal part. Other choices are IDs from `cad components` or trusted single-solid files such as `supplier.step` directly under src. Use lowercase portable file stems. The optional `rotation_deg = [x,y,z]` uses build123d Rot about the local origin before translation. Place each component explicitly.
- Bearings and washers start at the lower face, centered on the Z axis. Screws start under the head with the shank extending in negative Z. Set `length_mm` for screws. An optional `driver_mm` diameter and `driver_reach_mm` length specify a straight tool cylinder above the head. Obstructing solid volume raises DRIVER_BLOCKED.
- Provide `stack_mm`, `min_engagement_mm` and `depth_mm` together for a blind hole. The comparison uses under-head length less the declared stack. It flags too little engagement or reaching the bottom. Measure the usable thread depth and include washers in the stack. Missing inputs stay unverified. The sample assumes a mating block below the plate. It does not model the block.
- To set a gap append a new `[[gaps]]` table with `a = "plate"`, `b = "bolt"` and `min_mm = 0.2` on separate lines. Every pair gets an overlap and shortest-distance check. Solid overlap above 0.000001 mm³ or violation of a required gap causes failure. Contact within 0.001 mm connects components in the diagnostic graph. Disconnected groups are advisory. Review intentional fits, thread form, actual dimensions and loads separately.
- Each invocation snapshots its results under out and records hashes for assembly inputs. A part comparison covers the part revisions only. Rerun assembly review after any mating or placement change. Keep the definition and permitted supplier files in local backups. Sync each reviewed src file explicitly if desired.

## Visual and live inspection

Run `cad inspect NAME` for a part or building envelope. For full building detail open model.html from a building build. Select a member, drag to orbit and scroll to zoom. Choose an X, Y or Z cut and move the slider to expose the interior. The orange line shows where the cut crosses triangles. Explode separates items for inspection. Use Reset view to return to assembled coordinates. The drawing and numeric checks govern dimensions. The display is a tessellation and the exploded positions are illustrative.

FreeCAD and Blender integration is optional and one-way. Run `cad live NAME` for a part or building, `cad live NAME --assembly` for the checked stack, or `cad live NAME --framing` for a building frame. The command refreshes the ignored `out/live.json` file, even for a stack that needs review. Use trusted local files only. The watcher reads this one file on each publication. No network listener or app installation is needed.

Open the Python console in the chosen native application. Adapt these absolute paths to the checkout and the reported snapshot. Forward slashes also work on Windows.

```python
import runpy
bridge = runpy.run_path("/path/to/cad-workshop/integrations/live.py")
snapshot = "/path/to/cad-workshop/projects/joint/out/live.json"
stop = bridge["watch"](snapshot)
```

Publish again with `cad live` after each intended refresh. The watcher polls once a second. Each refresh creates a fresh FreeCAD document of native solids or a new Blender scene of meshes converted to meters. Previous documents and scenes remain open. Use `stop()` before changing projects or closing the console. For a single import call `bridge["show"](snapshot)` instead of starting the watcher. Native edits stay in the desktop application. Source edits belong in the project.

## Agent setup

The four [repository skills](../.agents/skills) cover parts, plans, buildings and review. In clients with repository skill discovery open the checkout and use the relevant skill. Otherwise point the agent at AGENTS.md and the appropriate SKILL.md. Keep the shared source under version control. Grok Build can use its extra skills paths setting. A client without direct checkout access can use the read-only interface below.

Run `./cad mcp studio --config` or `.\cad.cmd mcp studio --config` on each machine. It prints the absolute executable and argument array for a local stdio client. Merge the single server entry into the client's local configuration. For a client that uses TOML, copy command and args into its server table. Do not commit these machine paths. Generate a fresh configuration if the folder moves. Disable or remove the entry to revoke the connection.

| Tool | Inputs and result |
|---|---|
| list_revisions | Returns the selected project's IDs only |
| describe_revision | Takes revision and returns the checked source and record SHA-256 hashes |
| review_revision | Takes revision and record_sha256 and returns measurements, assumptions and findings |
| compare_revisions | Takes base, target, base_sha256 and target_sha256 using the corresponding record hashes |
| get_preview | Optional. Takes revision and record_sha256 and returns the checked SVG as text |

The server uses newline-delimited JSON-RPC over stdio. It opens no ports. It cannot browse other projects, write files through tools, execute arbitrary code, sync, buy items or operate printers. It rejects linked inputs and stale record hashes. The revision tools read generated reports and geometry. The assembly and live commands are CLI-only. MCP excludes drawings unless the operator supplies `--allow-preview` when generating the configuration. Even numeric tool results can expose private measurements and labels to a model provider. Choose the agent and project deliberately. An agent's independent shell or file permissions remain separate from MCP.

## Optional independent review summary

Generate a client entry with `cad mcp NAME --allow-ai-review --config` and reconnect to add `ai_review_summary` alongside the ordinary project review tools. This option is independent of preview, machine, job and catalog access. Remove the flag, regenerate the entry and reconnect to revoke it.

Call the tool with `{}`. The configured project and workspace determine the scope. The result contains only `state`, `attempts`, `disagreements`, `conflicts` and `unknowns`. Only a `current` review supplies counts. For `missing`, `stale` or `unavailable`, zero counts give no evidence of agreement. Inspect readings and evidence in the [local application](app.md#inspect-an-independent-design-review). Reopen the current CAD exports to validate measurements.

The summary excludes project and reviewer identifiers, provider text, measurements, paths and budgets. The tool cannot start a review, contact a provider, approve changes or modify a budget.

## Optional job status

Generate a client entry with `cad mcp NAME --allow-jobs --config` to enable `list_jobs` alongside the normal project review tools. Pass an empty object. It returns counts and up to 50 recent [local job](jobs.md) summaries for the configured project. It excludes file locations, input hashes, renderer details, resource estimates and other projects. This option is independent of machine, catalog and preview access. Regenerate without the flag and reconnect to revoke it. MCP cannot create, dispatch, retry or cancel jobs.

## Optional machine access

To share station summaries with a trusted client, run `./cad mcp studio --allow-machine --config` or `.\cad.cmd mcp studio --allow-machine --config`. Replace `studio` with a project already approved for review. **The connection still includes the four project review tools.** Preview and [catalog access](catalog-mcp.md) each require their own flag. Replace the local server entry and reconnect. To revoke machine access, regenerate without `--allow-machine` and reconnect.

| Machine tool | Inputs and result |
|---|---|
| `machine_inventory` | Empty object. Hardware and software inventory |
| `machine_capabilities` | Empty object. Capabilities and verification status |
| `machine_resources` | Empty object. Resource availability for planning |
| `machine_benchmarks` | Empty object. Saved benchmark summaries |
| `machine_limitations` | Empty object. Known limits and missing checks |
| `machine_recommend` | Required `task` and optional per-job resource estimates. Returns planning guidance |

For example, pass this object to `machine_recommend` for a render estimated to need 4 GiB of RAM, 2 GiB of GPU memory and 512 MiB of disk space per job.

```json
{"task":"render","ram_mib":4096,"vram_mib":2048,"disk_mib":512}
```

Choose `render`, `preview`, `build`, `simulation`, `manufacturing` or `inference`. Supply estimates as whole MiB from 1 to 2,147,483,647. Omit unknown estimates. Extra arguments are rejected. Review the reported limitations before relying on a recommendation. Resource availability can change between calls.

Machine tools read summaries only. They accept no paths, commands or project selectors. They cannot run a render or benchmark, change settings, reserve resources or approve a design. The server withholds raw logs, local paths and private settings and rejects machine responses above 64 KiB. Station details may still identify a computer to the connected model provider. Keep them private.

## Custom parts, cabinets and wood

The same revision, lock, inspection and read-only MCP commands work with these projects. For a custom enclosure, try `--lock parameters.wall` and inspect the named features and through-bores. For a cabinet, compare panel records, shelf heights and clear width. Wood revisions run `wood_dfm_findings()` during `cad review` to emit six advisory manufacturability checks: `NARROW_POCKET_HOLE_PAIR`, `UNFASTENED_WOOD_PART`, `DOUBLE_FRONT_HANDLE_BOLT`, `SCREW_ON_GLUE_SEAM`, `POCKET_SCREW_TIP_COLLISION`, and `TRAPPED_CROSS_GRAIN_PANEL` (see [woodworking DFM checks](wood.md#woodshop-dfm-checks) for thresholds and remedies). For an independent multi-model review packet and visual sheets (`cad ai board`), see [independent review](independent-review.md). The STEP overlay shows projected edges, including hidden edges, in a common coordinate system. Inspect the 3D file to resolve ambiguous overlaps. See [experiments and handoff](studio.md) for side-by-side options and local archives.
