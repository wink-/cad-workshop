# Independent drawing benchmark

For a matched three-provider comparison use [live vision qualification](provider-qualification.md). The original single-sheet benchmark below remains available for paired readings and correction trials.

Use this offline trial to check whether a reviewer can read a dimensioned PNG, distinguish a printed value from a design target and catch conflicts. The synthetic fixture plate has top and edge views with seven labeled dimensions. Some match their targets. Others deliberately disagree. The [six CAD challenges](benchmarks.md) keep their own tasks, scoring and controls.

## Prepare an independent attempt

Run from the checkout. Windows users can substitute `.\cad.cmd` for `./cad`. Every `cad ai drawings` action runs offline. Keep all evidence in unused directories outside the checkout. Without `--output`, files go to a new timestamped folder under `CAD Workshop Evidence` in your home directory.

```sh
./cad ai drawings pack --output "../drawing pack"
./cad ai drawings reference --output "../drawing control"
```

1. Give each participant the same `drawings.zip` from the pack. It contains `drawing.png`, `prompt.txt`, `targets.json`, a blank `response.json` and a submission template. The case digest binds the exact prompt, targets and image.
2. Keep the source checkout, evaluator control, scores and other attempts out of each participant's context. These public calibration tasks have inspectable answers. Use a clean context and fixed tools and budgets. Generating a pack grants no permission to submit data, use a service or spend funds.
3. Ask for one response object with an `observations` list. Each field must appear exactly once. Use `field`, `observed_mm`, `finding` and `evidence` as shown in the template. Give a plain, single-line citation of 1 to 300 characters for each reading or explain an abstention. Use the printed number even when the design target differs. Never measure the PNG by scale.
4. Assemble `submission.json` on the evaluator side. Keep the suite and case digest unchanged. Supply a distinct `trial` identifier, a `track`, an ordered list of exact model identifiers in `models` and the unaltered first-stage `response`. Preserve failed attempts and raw responses separately.

| Track | First response | Second stage |
| --- | --- | --- |
| `codex` | Codex | Optional follow-up |
| `gemini` | Gemini | Optional follow-up |
| `codex-gemini-review` | Codex | Gemini reviews the first reading against the drawing and returns a complete final reading |
| `gemini-codex-implementation` | Gemini | Codex applies the review to the observation record and returns a complete final reading |
| `local` | Declared local model | Optional follow-up |

For paired tracks, record both model identifiers in execution order and put the complete final response in `correction`, even if unchanged. For a single-model attempt, use one model identifier and leave `correction` null unless the same participant made a second pass. Agree on feedback rules in advance. Keep evaluator answers hidden during corrections. This trial evaluates changes to observations only. It never edits a CAD master or verifies an engineering correction.

Record elapsed `seconds` from opening the prompt to final submission and marginal `cost_usd` across the whole attempt, including reviews and retries. Use null for either unknown value. Zero cost requires evidence. Retain model configuration, billing records, timing method and any human intervention separately.

## Score, replay and compare

```sh
./cad ai drawings run "../attempt A.json" --output "../result A"
./cad ai drawings verify "../result A/result.json"
./cad ai drawings compare "../result A/result.json" "../attempt B.json" --output "../comparison" --fail-on-regression
```

`run` preserves the entry and both scorecards in `result.json`. A failed final reading returns exit code 1 and retains its report. Malformed submissions are rejected, including duplicate JSON keys, inconsistent findings, missing fields, incompatible case digests and entries over 64 KiB. The local `reference` is a scoring control with no model, elapsed time or cost.

- **Dimensional accuracy** compares the observed number to the printed callout. The absolute error must be at most 0.01 mm, inclusive. `dimensional_errors` lists larger errors by field in millimeters. Mean and maximum absolute error use only readings with a number. Both are null if all readings are unknown.
- **Conflict detection** compares the printed callout to its design target using the same tolerance. A reported number must carry `match` or `conflict` consistently with its own distance from the target. A reviewer can identify a conflict yet misread its magnitude. That field still fails. A missed defect includes an abstention on a conflicting callout. A false positive flags a matching callout.
- **Coverage** is the fraction of fields with numeric readings. An unreadable dimension requires `observed_mm` set to null and `finding` set to `unknown`. An abstention fails the field. All seven fields must pass for a passing attempt. Inspect citations independently since the scorer checks their format only.

`verify` regenerates the case and recomputes the report from its entry. A verified failed attempt remains a failure. Digests detect changes against the recorded evidence and cannot establish authorship, timing or charges.

`compare` accepts two to 32 submissions or reports, baseline first. Read `comparison.json` for `correction_changes` within each attempt and `vs_baseline` for fixed and lost fields against the first final response. With `--fail-on-regression`, any lost baseline field returns exit code 1. Compare repeated independent trials and failures before drawing conclusions. A single drawing gives no evidence of broad model superiority, manufacturing readiness or physical fit.
