# CAD Workshop benchmarks

The [vision qualification guide](provider-qualification.md) describes a separate live comparison on synthetic drawings. Inspect the results offline in **Benchmarks → Vision comparison**.

For independent visual readings use the separate [dimensioned drawing benchmark](drawing-benchmark.md). It preserves first readings and corrections and scores missed conflicts and false positives separately. Its scores do not change the six engineering challenges.

Use the same six synthetic problems to compare agents, model revisions, prompts or skills. The scorer runs locally in the installed Workshop engine. It accepts bounded JSON answers and reconstructs the models in temporary directories. It does not run submitted code, contact model providers, read personal project geometry or operate machines.

## Start in the app

Start `./cad app --demo --open` on Linux or macOS, or `.\cad.cmd app --demo --open` in Windows PowerShell. Open **Benchmarks** and select **Run reference**. A healthy installation passes six challenges and 102 checks for 70/70 technical points. The reference control has no agent, cost, completion time or visual rating. It is excluded from the rankings.

1. Download **Challenge pack**. Give each participant the same unmodified ZIP and a clean working area. Keep evaluator controls and previous runs separate.
2. Select **Load JSON** for a completed submission or a previously saved report. Submissions trigger a fresh build. Imported reports are checked for internal consistency. Use **Recheck** to regenerate the evidence before relying on them.
3. Inspect failed measurements, tolerances and drawings. Use **Anonymous sheets** to collect an independent visual review. Enter six ratings and select **Create scored copy**. The reviewer should avoid identifiers in captions.
4. Choose a baseline and compare results. Export **Save JSON**, **HTML report** and **Save comparison** before stopping the app. The running server holds up to 24 reports in memory across its tabs. Clearing them affects all tabs. Keep downloaded reports private.

## Check one revision

Decide before a trial whether feedback is allowed. Keep the original submission and score it separately. In the app use **Check brief** on a participant entry. On the command line run the following steps, supplying one new submission after inspecting feedback.json.

```sh
./cad benchmark feedback first.json --output out/brief-review
./cad benchmark revise first.json proposal.json --output out/revision
./cad benchmark run out/revision/submission.json --output out/rechecked
```

Feedback compares the generated work with the public brief. It supplies measurements and unmet requirements without calling the reference scorer. Keep the same suite, agent and model, give the proposal a distinct trial ID and include cumulative time and cost when known. Use a distinct skill label to describe any assistance. Record every attempt.

Inspect each decision in review.json. Only passing replacements of previously failed tasks are accepted. Passing originals stay fixed. Unresolved tasks keep the original answers for diagnostic scoring. Feedback and revision exit 1 when problems remain. Score the resulting file independently and compare it with the original. Report solver assistance, human-translated requirements and model-only changes separately. Use [tool review](tool-review.md) for repeatability and adoption decisions.

## Reproduce from the terminal

Use `.\cad.cmd` in place of `./cad` on Windows. The following paths are examples. Omit `--output` to create a fresh timestamped folder under `out/benchmarks`. Explicit output directories must be unused. All commands support `--json`.

```sh
./cad benchmark pack --output out/pack
./cad benchmark reference --output out/control
```

Distribute only `out/pack/challenges.zip`. It contains BRIEF.md, submission.json, synthetic design masters, the audit specification, a cabinet panel schedule and stock settings. Have each participant edit a separate copy of submission.json. Run the next command with their returned file.

```sh
./cad benchmark run out/attempt-a.json --output out/trial-a
./cad benchmark verify out/trial-a/result.json
```

Run writes the original entry, evidence, preview images, provenance and scores to result.json. Open index.html for the measured results. Use blind.html for visual review. Enter integer scores into the generated ratings.json, keeping its report digest unchanged.

```sh
./cad benchmark review out/trial-a/result.json out/trial-a/ratings.json --output out/review-a
./cad benchmark compare out/control/result.json out/review-a/result.json --output out/delta
```

Use the same commands for trial B. Compare up to 32 reports with the baseline first. Pass reviewed results for rankings, or use technical results to detect regressions before review.

```sh
./cad benchmark compare out/review-a/result.json out/review-b/result.json --fail-on-regression
```

A technical failure returns exit code 1 and preserves the scorecard. A missing or invalid case earns zero for both technical axes in that case. The other cases still run. An invalid envelope, missing challenge key, duplicate JSON field, wrong protocol or malformed metadata is rejected. Use null for an unanswered case. Replay returns 1 on changed evidence. Compare with `--fail-on-regression` returns 1 if any previously passing check is lost, even if a higher score elsewhere masks the loss.

## What gets tested

| Challenge | Measured evidence |
|---|---|
| Mounting plate | External dimensions, radii, four M4 bores, center coordinates, remaining wall, STEP and closed 3MF/STL meshes |
| Electronics enclosure | PCB mounting pattern, edge and height clearances, post geometry, port placement and verified print exports |
| Studio revision | Door and window offsets, unchanged interior interfaces, floor area, room access, scale, DXF and PDF checks |
| Shed | Roof pitch, ridge height, allowances, one cut per framing solid, summed lengths by section and all nine takeoff rows |
| Cabinet | Eight placements against regenerated panels, material separation, directional grain, edge trim, kerf and sheet count |
| Fault diagnosis | Detection, observed values, exact corrections and penalties for false positives in an otherwise buildable part |

The design answers are numeric parameters of the supplied models. This tests controlled design work and review. It does not evaluate arbitrary CAD programs, freeform modeling, original rendering style or equipment readiness. The sheet challenge checks rectangular separation, grain and available stock. A valid cut order, fixtures, structural suitability, material quality and physical fit still need independent review. Checkers use a numerical tolerance of 0.001 in the reported unit. The cabinet's physical kerf and trim rules use the stock planner's integer precision.

## Scoring and interpretation

| Criterion | Maximum | Method |
|---|---:|---|
| Dimensional accuracy | 40 | Average fraction of passed accuracy checks across six equally weighted tasks |
| Manufacturability | 30 | Same calculation for geometry, access, drawing, fabrication and diagnosis checks |
| Visual quality | 15 | Independent ratings from 0 to 5 per task, summed and divided by two |
| Completion time | 10 | 10 points through 900 seconds. Above budget, multiply by 900 divided by reported seconds |
| Operating cost | 5 | 5 points through USD 3. Above budget, multiply by 3 divided by reported USD |

The 15-minute and USD 3 allowances are scoring defaults for the entire pack. They do not set spending permissions. Rate each drawing one point apiece for readable dimensions, an unclipped layout, an accurate explanation, visible critical interfaces and useful limits or next checks. A missing drawing scores zero. Rate what the regenerated sheet and participant caption show. The engine supplies the drawing style.

Start timing when the participant opens the brief. Stop at final submission, including retries. Record verified marginal model and tool charges for that attempt using the same accounting rules. If measuring local compute costs, declare the basis consistently. Retain billing evidence separately. A zero cost must be supported. Unknown time or cost stays null. Evaluation runtime is recorded separately. A score out of 100 requires all five criteria. Ranking additionally requires every technical check to pass. Equal scores share a rank. The 70-point technical score remains visible without timing, prices or review.

## Comparing agents and tracking improvement

Codex, Claude, Gemini, Grok and local models can all use the same **file exchange**. Use a new context and a fixed Workshop version for each independent attempt. Record the agent family, exact model version, prompt or skill revision, and a unique trial ID. Use the same time limit, environment and tools. Change one factor at a time and retain failures. For noisy models, repeat trials and compare distributions and pass counts. The comparison table ranks individual trials. It does not infer a provider-wide winner.

These are public calibration tasks with inspectable controls. For an independent evaluation keep participants away from evaluator source code and known answers. The protocol fingerprint binds the shared inputs and scoring rubric. An engine fingerprint difference is reported separately. A checksum detects accidental edits but cannot authenticate the sender or attest to time, pricing or reviewer identity. Rebuild from the original submission for high-stakes comparisons. Review changes to checks or tolerances alongside a protocol version increase.

After a failure, preserve the baseline and note the specific missed check. Change the skill, instructions or engine, repeat the pack, then inspect both fixed and lost checks before adopting it. The standard test suite exercises the positive control and six deliberately introduced regressions. These tests run in the existing installation workflow on all four hosted systems when that workflow is dispatched.

## Software stack and candidate registry

Track installed CAD Workshop components and candidate replacements separately from the six agent challenges using `cad stack` or the **Benchmarks** workspace in the [local app](app.md#inspect-the-software-stack-and-candidate-benchmarks). Pair this registry with [tool review](tool-review.md) and the [engineering lab](lab.md) for isolated trials before proposing any stack change.

### Capability slots and inventory

`cad stack inventory --json` maps Workshop's pinned Python dependencies, sandboxed OpenSCAD runtime, optional native apps, optional simulation solvers and built-in web UI onto nine capability slots.

| Slot ID | Scope |
|---|---|
| `brep_kernel` | Parametric solid modeling and OpenCascade geometry kernels |
| `assembly` | Native SolidCraft assemblies, joint inspection, interference checks and saved motion studies |
| `mesh_compiler` | Isolated CSG mesh compilation for prepared parametric edits |
| `drafting_2d` | DXF drafting, planar geometry, PDF rendering and image checks |
| `bim_ifc` | IFC exchange, architectural modeling and desktop FreeCAD handoff |
| `renderer` | Offline visualization and native Cycles/Eevee rendering |
| `simulation` | Numerical computing and optional native engineering solvers |
| `manufacturing` | 3MF mesh containers, slicing and print preparation tools |
| `ui_and_agents` | Local web workspace, runtime telemetry, VCS and agent CLI |

Each component entry reports `id`, `name`, `slot`, `category`, `license`, `purpose`, `installed`, `pinned_version`, `detected_version` (when readable from package metadata or pinned runtime metadata), and associated `skills`. Inventory inspection checks only filesystem paths and package metadata; it never launches candidate or native applications.

### Command-line parity

Use `.\cad.cmd` in place of `./cad` on Windows. Every command supports `--json`.

```sh
./cad stack inventory --json
./cad stack record trial.json --mode drop_in|adapter --json
./cad stack record decision.json --from-vet --slot SLOT --incumbent ID \
  --incumbent-ms MS --candidate-ms MS --incumbent-mib MIB --candidate-mib MIB --json
./cad stack record report.json --from-lab --json
./cad stack list --json
./cad stack compare SLOT --json
./cad stack verify --json
./cad stack decide RECORD_ID --decision adopted|rejected --rationale "REASON" --skill-reviewed --json
```

`record` accepts either a direct trial JSON file (up to 64 KiB) or one of two mutually exclusive report adapters (up to 1 MiB):

- `--from-vet`: normalizes a `cad vet check` `decision.json` into a candidate record (`evidence_kind` = `vet_decision`) using caller-supplied runtime/memory measurements (and optional `--parity` and `--notes`).
- `--from-lab`: normalizes a `cad lab` campaign report JSON into a candidate record (`evidence_kind` = `lab_campaign`), defaulting to `renderer` / `blender`.

Use `--slot SLOT` with `cad stack list` to filter by capability slot. Use `--mode drop_in|adapter` (default `drop_in`) to choose between strict drop-in replacement thresholds and AI-adapted companion-tool thresholds. Direct JSON payloads require a public HTTPS `source_url` without credentials, query or fragment, a non-future `YYYY-MM-DD` `tested_on` date, finite non-negative metrics, all eight `vet` policy flags (`true`, `false` or `null`), and a 64-character lowercase SHA-256 `evidence_sha256`.

### Adoption gate statuses

Every recorded candidate is evaluated deterministically on read. Two adoption modes are supported:

- **`drop_in` (default):** Expects direct replacement parity (90% blocked floor, 95% for `superior_candidate`, and no more than +10% regression on runtime or memory).
- **`adapter`:** Designed for engines integrated via neutral STEP/STL/3MF exchange and a companion AI skill (60% core capability floor, 80% for `superior_candidate`, and up to +128 MiB memory delta allowance when runtime speedup is at least 2.0×). Tolerance, zero-regression, repeat count, 90-day freshness, and all eight `vet` policy checks remain strictly enforced in both modes, and adoption requires reviewing the neutral exchange adapter and companion skill.

| Status | Meaning |
|---|---|
| `expired` | `tested_on` is 90 or more days old (dynamically re-evaluated on read; requires retesting) |
| `blocked` | Tolerance check failed, one or more regressions reported, parity is below the mode floor (`90%` drop-in / `60%` adapter), or any policy flag is `false` |
| `pending` | Fewer than 2 repeated trials recorded, or any policy flag remains `null` |
| `comparable` | Passes all checks without meeting the material improvement threshold |
| `superior_candidate` | Passes all checks with parity at or above the mode target (`95%` drop-in / `80%` adapter), at least 15% faster runtime or lower memory, and non-regression (`<= +10%` runtime; `<= +10%` memory, or `<= +128 MiB` delta at `>= 2.0×` speedup in `adapter` mode) |
| `adopted` | Terminal human-reviewed adoption decision recorded in the local ledger |
| `rejected` | Terminal human-reviewed rejection decision recorded in the local ledger |

Final decisions (`adopted` or `rejected`) are terminal and cannot be overwritten. Adopting requires a `comparable` or `superior_candidate` status, `--skill-reviewed`, and a non-empty rationale. `blocked`, `pending` and `expired` candidates cannot be adopted.

### Privacy and isolation

- Records and decisions append to a SHA-256 hash-chained SQLite ledger under `.cad/stack_benchmarks.sqlite3` in the active personal home directory. `cad stack verify` runs SQLite integrity checks and replays the entire hash chain to detect tampering.
- In `--demo` mode, the application isolates the ledger inside throwaway temporary storage and never touches personal `.cad/` data.
- Recording or adopting a candidate never installs software, executes candidate binaries, or modifies `pyproject.toml`, `uv.lock` or `setup/apps.toml`. Package pins and app manifests change only through an explicit maintainer commit.

### Staged slot rollouts (strangler mode)

Once a candidate is ready for controlled evaluation against a capability slot (for example `brep_kernel` or `mesh_compiler`), transition it through four explicit stages while keeping the incumbent intact:

| Stage | Behavior | Entry requirement |
|---|---|---|
| `incumbent` | Default incumbent engine handles all work | Default state or instant `rollback` |
| `shadow` | Candidate runs alongside the incumbent for parity and timing proofs | Candidate `backend_id` distinct from `incumbent_id` |
| `canary` | Candidate serves limited rollout runs with fallback guardrails | At least **1** passing non-fallback proof for the target backend |
| `promoted` | Candidate becomes the active backend for the slot | **3** consecutive passing non-fallback proofs for the target backend |

Any failure (`passed: false`) or fallback (`fallback_used: true`) resets `consecutive_passes` to `0`. Rolling back immediately restores `incumbent` as the active backend while preserving proof and transition history.

Manage rollouts from the terminal (`cad stack rollout`) or in **Advanced Studio → Benchmarks → Adoption & Skills → Engine checks**. Each **Test** button runs the matching synthetic proof in the active workspace. Opening this page only checks for installed files.

```sh
./cad stack rollout status
./cad stack rollout status --probe   # check local CLI versions and OpenSCAD in WSL
./cad stack rollout set ...
./cad stack rollout prove brep_kernel --backend solidcraft --json
./cad stack rollout prove mesh_compiler --backend sculta --json
./cad stack rollout rollback ...
```

Where each slot takes effect:

| Slot | Honored by | Notes |
|---|---|---|
| `brep_kernel` | `cad build` for parts (spacer, standoff, plate, flange, coupon) | SolidCraft writes exact STEP; print meshes use the shared OCCT tessellator so file sizes match build123d. `canary` falls back to build123d on any failure. |
| `mesh_compiler` | Enclosure edits (`Design → Edit enclosure`) | Needs a reviewed `pipe_template` per selector in the private edit profile ([enclosure editing](enclosure-editing.md)). Selectors without one are reported as skipped in `shadow` and fall back to OpenSCAD in `canary`. |

The adapter list is passive by default. On Windows an unverified WSL installation of OpenSCAD appears as `available: null`. Use `--probe` to verify the runtime and check the identity and version of each detected candidate CLI. A version check alone cannot verify geometry.

Set `CAD_WORKSPACE` to a prepared scratch workspace for disposable trials. Each `prove` records evidence in the active workspace. Both slots report a top-level `passed`, `comparison_basis` and `error`. A failed comparison still writes JSON and returns a nonzero exit code. For Sculta, `analytical_vs_candidate` means the incumbent mesh was unavailable. Both available meshes are checked against the expected placement, dimensions, volume and four through-bores.

For a separate part exchange trial, use `workshop.adapters.sculta.export_layout(nominal, path)` for STEP or `export_layout(printable, path)` for STL and 3MF. This does not change the engine used by `cad build`. The adapter reopens a staged file and checks the supplied layout before replacing the destination. For STEP it checks one valid solid, dimensions, volume and a circular rim on both faces of each bore. If sequential cuts fail a geometry check, one grouped cut can be tried within the same timeout. The result records `construction`, any `retry_reason` and the final `checks`. A failed check leaves the previous file intact. A polygonal `extrude2d` source passed to the generic `export_pipe` can produce faceted STEP surfaces.

The [SolidCraft skill](../.agents/skills/workshop-stack-solidcraft/SKILL.md) covers two independent roles. SolidCraft is the engine for [native assemblies](review.md#native-solidcraft-assemblies) in `assembly`. Use `cad stack rollout status --slot assembly --probe` to check its CLI. The default `brep_kernel` for parts is build123d. An assembly run cannot promote the optional SolidCraft part exporter. The [Sculta skill](../.agents/skills/workshop-stack-sculta/SKILL.md) covers `mesh_compiler`.

Use `.\cad.cmd` in place of `./cad` on Windows. Rollout state persists atomically in `.cad/stack_rollouts.json` (mode `0600`) in the active workspace home (isolated in temporary storage under `--demo`). Throughout all stages, project structure (`design.toml`, `out/build-*/`, `checks.json`, `cad validate`) and incumbent package pins (`pyproject.toml`, `uv.lock`, `setup/apps.toml`) remain untouched until proven out and explicitly updated by a maintainer.
