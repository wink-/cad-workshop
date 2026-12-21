# Machine capability store

Use [independent review](independent-review.md) to plan a private measurement check or public drawing trial. Inventory now includes the separate `gemini_api` executable. Run `cad machine refresh` after upgrading or changing tools. `cad ai providers` checks the candidate pin without executing it. Provider budgets and observations stay in their own private database.

The [foreground queue](jobs.md) applies the same resource checks at dispatch. The planner remains advisory outside the queue. The queue uses its own private database and cannot submit work to cloud services.

Each checkout keeps a private record of the computer running CAD Workshop. The CLI, [Fleet panel](app.md), built-in assistant and [opt-in MCP tools](review.md#optional-machine-access) use the same planning code. No account, model service, network request or additional package is required.

## First check

The core installer runs `cad doctor --refresh-machine`. On an existing checkout, run the following from its root. Use `./cad` on Linux and macOS and `.\cad.cmd` in Windows PowerShell.

```powershell
.\cad.cmd machine refresh
.\cad.cmd machine capabilities
.\cad.cmd machine recommend render --ram-mib 4096 --vram-mib 2048 --disk-mib 512
```

The numbers are example per-job estimates in MiB. Omit any you do not know. The planner gives a status, reasons, suggested job limit, renderer where relevant and next steps. It never launches a job, installs an app, changes the active renderer, modifies a design or reserves resources.

| Command | What it does |
| --- | --- |
| `machine refresh` | Run the existing doctor checks, including the CAD reference round trip. Refresh the snapshot and current probe summaries. Inspect `cad doctor` if this exits nonzero. |
| `machine inventory` | Discover hardware, runtimes, installed programs, available workflows and model metadata. Update the snapshot if anything changed. Add `--models` to display private local model tags in this CLI response only. |
| `machine capabilities` | Check current renderer proof and preference, core verification, completed simulation examples and failed operations. |
| `machine resources` | Sample CPU, RAM, GPU, checkout disk and temporary disk availability now. |
| `machine recommend TASK` | Combine current observations, matching tests and optional per-job estimates. |
| `machine benchmarks` | Read up to 32 recent stock probe and campaign measurements, including failed or historical records. |
| `machine limitations` | Inspect missing checks, recent failures, restrictions and recovery guidance. |
| `machine record FOLDER` | Replay the original external stock campaign before recording its summary. A blocked campaign returns a nonzero exit status. |
| `machine report` | Print a portable, restricted summary. Add `--save` for a new file in `.cad/reports/`. |

Prefix each command with the launcher. All of these actions produce JSON and accept `--json`. Existing `machine show`, `configure` and `reset` still handle local preferences. Resetting preferences keeps measurement history.

## Read three kinds of evidence

1. **Inventory** describes installed software, CPU, instruction sets usable by the pinned NumPy runtime, GPU, drivers, total memory and estimated disk class. Supported formats and workflows describe the workshop. A command on PATH or a solver beside FreeCAD is a discovery only. Use `cad doctor` to verify the selected FreeCAD version and `cad print-profiles` for the existing profile library. Local printer names, calibration values and private project contents stay outside the store.
2. **Checks** record what actually ran. `reference` covers the built-in CAD round trip. `runtime` covers the environment, pins and lock. `tested_studies` identifies completed synthetic examples by study and method. The [renderer checks](hardware.md) require real stock renders and device evidence. `current` refers to the saved render check matching this station. Inspect `verified`, `failed` and `vulkan_verified` separately. A current check may contain failed trials. A default CPU selection alone gives no performance assurance.
3. **Resources** are live and never cached in SQLite. CPU and GPU utilization are short system-wide samples. GPU activity reflects the busiest visible engine on Windows or the busiest available device counter on Linux. Free VRAM is an estimate. Windows subtracts dedicated allocation from a single identifiable capacity. Linux uses available DRM or NVIDIA counters. Ambiguous or unavailable measurements, including macOS GPU counters, can return `null`. Unified memory remains system RAM. Check the actual project destination separately if it is on another volume.

The machine tools do not start CAD applications, solvers or inference services to answer a read. Optional native diagnostics such as Vulkan enumeration may take several seconds. Ollama detection inspects local manifest metadata only. Declared model weight sizes cannot predict runtime memory, context cost or whether all blobs are present. A missing, oversized or unreadable catalog can return unknown. Private tags are excluded from the database, MCP responses and the app.

## Interpret the plan

- **ready** means the observed checks and supplied estimates permit the suggestion. Recheck before a large job. **check** indicates a missing measurement, required review or unresolved failure. **wait** means zero suggested jobs until resources are available.
- Supply `--ram-mib`, `--vram-mib` and `--disk-mib` as positive whole MiB per job. The planner leaves 10% of reported free capacity as headroom. It compares disk demand against both checkout and temporary space. A RAM use sample of 90% or CPU use of 95% prompts a wait. GPU work also waits at 95% observed GPU use. These are conservative scheduling heuristics.
- **build** can suggest multiple independent jobs when RAM per job is supplied. The estimate also accounts for idle physical cores and any supplied disk and GPU requirements. Start with one job for an unknown workload. Keep one writer per project.
- **render** uses the current [stock Cycles policy](hardware.md). Choose `cad machine configure --renderer CPU` to require CPU. A saved `cad hardware-probe --save` selects automatic mode. An interrupted saved retest clears the old qualification. **preview** can suggest EEVEE Vulkan only after a successful preview check and in automatic mode. Studio renders continue to use Cycles. A failed GPU trial cannot count as CPU success. `cad machine recommend render` / `preview` applies to optional stock Blender Cycles/EEVEE jobs; built-in browser Studio render (`./cad app` / `./cad start`) is always `ready` without Blender.
- **simulation** reports completed examples. Use `cad example simulation --study structural --native` to exercise the local Gmsh and CalculiX pair. Example completion cannot set a safe upper size for another study. Preserve the requested mesh, loads, tolerances and acceptance checks.
- **manufacturing** requires an independent review of process, material and machine. **inference** requires an explicit model choice and memory budget. The planner never sends CAD data, starts services or controls equipment.

### Measurement history

A saved probe and a new `cad lab devices` run update private history automatically. To replay an earlier campaign, use `cad machine record "../device trial"`. The import uses the existing offline evidence verifier, checks the manifest again and compares CPU, adapters, drivers, RAM, Blender digest and worker scripts. New campaigns also record the OS release. Repeated imports of identical evidence are idempotent. Keep the entire external folder, including failures. Hashes detect changes but do not establish who created the evidence. Only import trusted local trials.

Only the latest matching campaign for the selected backend guides render advice. Timings are medians of passing pairs. Negative iteration change means a shorter edit, save and warm render than the four-thread CPU control. Memory fields are the highest observed process RSS and dedicated GPU allocation across passing pairs for that backend. With no supplied VRAM estimate the planner can use the measured peak as a hint. Large scenes can need substantially more. A failed campaign prompts review. No history row can enable acceleration. Baku stays in the [isolated synthetic lab](lab.md).

## Storage, invalidation and recovery

The ignored `.cad/capabilities.sqlite3` contains a versioned station snapshot, compact measurements and operation outcomes. Stock studio outcomes retain only a station digest, timestamp, backend and success flag. Simulation recording uses synthetic examples only. No file paths, project names, render images, prompts or raw logs are stored. Keep this database private. The existing `.cad/machine.json` and `.cad/render.json` remain authoritative for preferences and device qualification.

Inventory is discovered live. Changes to hardware, OS, application metadata, package versions or lock invalidate matching station checks. Blender is hashed. Other native programs use location, size and modification time. A new tool install and saved probe refresh the inventory. Read-only requests leave a missing, stale or unavailable store untouched. Run `cad machine refresh` after software or driver changes and repeat the stock device test if needed. Restart the app and MCP clients after changing environment overrides.

If a store is unreadable, close all clients and keep the original database and any SQLite sidecars together on private storage before starting fresh. Check for linked files and incompatible versions. Use a separate checkout on each computer. Do not copy a capability database or renderer settings between computers. The portable report contains only fixed capability labels, example identifiers and verification flags. It cannot configure another computer. Review it before sharing. Existing fleet reports remain separate.
