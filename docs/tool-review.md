# Trying a new tool

Use `cad vet` to compare a specific build of a CAD application, converter, model, skill or MCP integration with the current workflow. Keep the working installation pinned while testing. On Windows use `.\cad.cmd` for `./cad`.

For isolated renderer comparisons, use the [engineering lab](lab.md). It uses the same operator review criteria and adds paired images, CAD mesh checks, timing and memory. A renderer trial has its own `cad lab report` command and candidate card.

## Define a small trial

Write down what would justify a change, such as keeping every dimension while reducing drawing cleanup. Identify the incumbent, target operating systems, source release and expected permissions. Keep an evaluator copy of the issued kit and all results outside source control. Use a new output directory each time.

| Track | Give the candidate | Return from each clean attempt |
|---|---|---|
| step | Synthetic drilled plate in model.step | Solid count, envelope, volume, bore count, diameter and pitches |
| dxf | Small floor plan in plan.dxf | Drawing units, wall spans, native dimensions, swing arcs and D1 width |
| benchmark | The six briefs in challenges.zip | Raw submission.json with a unique trial ID |

Use one track per kit. Run multiple tracks when the workflow spans several capabilities. A successful import test covers the reported properties only. Inspect saved files, drawings, editability and export round trips separately where relevant.

## Prepare the kit

Use a regular local file for the artifact. Prefer a complete release archive. For a composite workflow pin all dependencies and hash a reviewed bundle or lock manifest. Record what the hash covers. Check the publisher, license, signatures or independent checksums and advisories before running any software.

```sh
./cad vet init Reader --version 1.2 --track step --artifact reader.zip --output out/reader
```

Workshop hashes the artifact and generates files. It never executes a candidate or provides a sandbox. On an authorized disposable station, remove account sessions, secrets and private data, deny network access, and limit filesystem access to the fixtures. Disable machine control. For an MCP trial restrict the server to the specific actions under test. Decline the trial if these conditions cannot be established safely.

## Measure and check

For STEP and DXF start with the issued observations.json. Make separate copies named one.json and two.json. Preserve both hashes, specify different trial names and fill every measurement using actual observations from independent runs. Use millimeters for lengths and cubic millimeters for volume. Count model-space DIMENSION entities and door swing arcs. For DXF record the actual unit conversion, even when wrong.

```sh
./cad vet check out/reader/candidate.json one.json two.json --artifact reader.zip --output out/review
```

Workshop checks the issued fixture and rebuilds the expected measurements locally. The limits are 0.001 mm for lengths and 0.01 mm³ for volume. Counts and the unit conversion must match exactly. These limits test file interpretation. They do not describe manufacturing accuracy.

For a model, skill or integration, collect the [benchmark submissions](benchmarks.md) with the same time budget, retry rules, tools and permissions. Enter the candidate's exact agent, model and skill labels under participant in candidate.json. Use an actual, distinct incumbent submission as the baseline. Keep the evaluator and controls away from the candidate.

```sh
./cad vet init Assistant --version 2.0 --track benchmark --artifact assistant.zip --output out/assistant
./cad vet check out/assistant/candidate.json run-a.json run-b.json --baseline incumbent.json --artifact assistant.zip --output out/comparison
```

This track rebuilds raw answers. Each candidate run must pass all six cases without losing previous checks. A high average cannot make up for a regression. Keep failed attempts. If only one attempt is available, a passing result remains pending. The command accepts up to eight attempts.

## Make the decision

Complete candidate.json on the evaluator side. Add a public HTTPS release URL without parameters, license, intended scope, rollback plan and evidence references. Use the questions in READ-ME.md. For every review flag record true only with supporting evidence, false for a failed requirement or null when unknown. These statements are operator attestations. Hashes identify bytes and cannot authenticate responses or prove that a tool ran in isolation.

Open index.html and keep decision.json with the kit. Add `--json` for automation. Reject incomplete or malformed input if the command fails without a decision.

| Status | Exit | Action |
|---|---|---|
| blocked | 1 | Resolve failed checks, policy failures, regressions or expiry before reconsideration. |
| pending | 2 | Gather missing evidence or repeat in a fresh process. |
| ready_for_review | 0 | Request independent review. No software, privileges or defaults change. |

The review window lasts 90 days from issue. Reissue on a new artifact, changed permissions, new workflow or changed measurement protocol. Check the review date before relying on an old report. For a promising tool, run a limited pilot on each target platform, measure effort and failure rates on fresh examples, verify rollback and review a separate change to the pins. Keep the prior installation available until approved.
