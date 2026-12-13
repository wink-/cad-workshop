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
