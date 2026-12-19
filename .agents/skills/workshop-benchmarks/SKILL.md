---
name: workshop-benchmarks
description: Prepare the common CAD challenge pack, evaluate supplied trial JSON, inspect drawings and compare agent, skill or engine regressions.
---

# CAD agent benchmarks

For [live qualification](../../../docs/provider-qualification.md), use `cad ai qualify pack` to issue three fixed PNG and prompt pairs. Keep controls separate. Use a fresh session for every reading. Specify the authorized client, preserve unsuccessful attempts and measure wall time consistently. Never substitute a web mode for an API model in a report. Bind disputed citations to the trial hash and recheck with `cad ai qualify verify FILE`. A blocked report can replay successfully.

For a [drawing trial](../../../docs/drawing-benchmark.md), give only the generated `drawings.zip` to each clean participant. Use `cad ai drawings run FILE`, `verify REPORT` and `compare BASELINE CANDIDATE` with the same command prefix. Keep original responses alongside any correction and preserve unknown costs. A control or mock is never a participant.

For software-component benchmark tracking and adoption readiness, use `cad stack` (including `--mode adapter` for neutral-exchange companion engines) and **Benchmarks → Stack Inventory / Comparisons / Adoption & Skills** as described in [the benchmark guide](../../../docs/benchmarks.md#software-stack-and-candidate-registry). Record staged rollout parity proofs for dual-engine slots with `cad stack rollout prove brep_kernel --backend solidcraft --json` and `cad stack rollout prove mesh_compiler --backend sculta --json`.

For an engine trial, confirm `cad workspace show` points to a disposable workspace. The Studio **Engine checks** buttons and CLI `prove` commands save evidence there. Check both the exit code and `passed`. Report `comparison_basis` separately for direct and analytical comparisons. Count distinct family, fastener, fit and stage combinations separately from repeats. Include a known defect such as a shifted hole pattern with unchanged volume and verify the check catches it.

Use [the benchmark guide](../../../docs/benchmarks.md) for independent, reproducible trials. Separate the evaluator from the participant. Keep project data, prompts and pricing local.

1. As evaluator, run `cad benchmark reference` and check all six cases. Give each participant the same synthetic `cad benchmark pack` ZIP, tool access and budget. Keep solutions, prior results and evaluator files out of their context. Never submit work to a provider without permission.
2. As participant, follow the supplied BRIEF.md. Work only in disposable projects. Return the completed JSON, including failed cases. Record the exact model and skill revision and use null for unmeasured time or cost. Do not inspect the grader or answer keys during a trial.
3. Evaluate with `cad benchmark run FILE`. Retain the original submission. Check the observed and expected measurements for each failed case. Record all attempts and review blind drawings independently. Never invent ratings, operating costs or model runs.
4. Use `cad benchmark verify REPORT` to replay evidence and `cad benchmark compare BASELINE CANDIDATE --fail-on-regression` to identify lost checks. Distinguish an engine change from a model change. Report incomplete data, failed checks and external review still needed. Keep the baseline until improvement is verified on the same protocol.
