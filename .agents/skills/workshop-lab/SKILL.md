---
name: workshop-lab
description: Discover hardware and releases, verify stock Blender devices, run isolated candidate trials and report measured differences.
---

# Workshop lab

Read [the lab guide](../../../docs/lab.md) and the [tool review skill](../workshop-tool-review/SKILL.md). For a GPU Orb use the [runbook](../../../docs/orb.md). Work in a fresh checkout. Keep logs, downloaded binaries, trial files and credentials local.

## Stock devices

For [queued renders](../../../docs/jobs.md), check the approved and recorded backend on the job receipt. A CPU retry has its own job ID. Preserve the original failure and verify the later CPU output separately.

Use the [machine skill](../workshop-machine/SKILL.md) to check `cad machine recommend render` and `cad machine benchmarks`. Current synthetic measurements can inform resource estimates. Only a verified device check can enable acceleration. For a previous stock campaign use `cad machine record FOLDER` to replay local evidence before using its measurements.

Read the [station guide](../../../docs/hardware.md). Run `cad hardware-info` locally. Verify Blender with `cad hardware-probe` before recommending acceleration. Use `--save` for a requested automatic selection. Check both path tracing reports, Windows discrete GPU counters and CPU reference images. Keep EEVEE Vulkan separate from Cycles. Recheck after a driver or executable change.

Use `cad lab devices --device HIP --repeats 3 --output "../device trial"` with the requested accelerator and an unused external folder. Run serially, then replay with `cad lab devices-report "../device trial" --json`. Check all pairs, both views, recovery, peak memory and flags. Name the four-thread CPU control. Report missing counters and failures. Use only trusted stock Blender with these commands.

## Reproducible timing

Record cold launch, warm repeats and full export plus readback separately. On Windows, WSL startup can dominate the first OpenSCAD call. Check the actual backend on every run and separate analytical checks, fallback runs and geometry retries. A concurrent stress run can reveal lost writes, but use an idle station for timing comparisons.

## Candidate comparisons

1. Separate discovery from execution. Use public metadata only with explicit network intent. Never execute a fetched installer, load a discovered skill or change a version pin from a search result.
2. Check the exact renderer build, station isolation and available hardware. Use the synthetic kit with the pinned checksum and release signature. No account credentials or private files in the workers. Keep each MCP session isolated. Never pass an arbitrary script, path or scene to the candidate.
3. Use the same scenes, Cycles settings, backend and repeat count for both arms. Run the whole campaign serially, without competing jobs. Preserve failures. Treat a device mismatch, missing evidence or CPU fallback as a failed GPU trial.
4. Replay the measurements. Inspect the two images, dimensions, component IDs, materials, recovery and peak memory. Report the first preview and repeat edit separately. Disclose engine versions, sample size and untested platforms. Never extrapolate token savings from a render benchmark.
5. Keep stock Blender as the default. Review the operator card before proposing changes. Technical success cannot authorize adoption. For a real design use `cad lab studio` with the local stock bridge only.
