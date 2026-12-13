---
name: workshop-lab
description: Discover CAD tool releases, run isolated Blender and Baku trials, and report verified visual and timing differences.
---

# Workshop lab

Read [the lab guide](../../../docs/lab.md) and the [tool review skill](../workshop-tool-review/SKILL.md). For a GPU Orb use the [runbook](../../../docs/orb.md). Work in a fresh checkout. Keep logs, downloaded binaries, trial files and credentials local.

1. Separate discovery from execution. Use public metadata only with explicit network intent. Never execute a fetched installer, load a discovered skill or change a version pin from a search result.
2. Check the exact renderer build, station isolation and available hardware. Use the synthetic kit with the pinned checksum and release signature. No account credentials or private files in the workers. Keep each MCP session isolated. Never pass an arbitrary script, path or scene to the candidate.
3. Use the same scenes, Cycles settings, backend and repeat count for both arms. Run the whole campaign serially, without competing jobs. Preserve failures. Treat a device mismatch, missing evidence or CPU fallback as a failed GPU trial.
4. Replay the measurements. Inspect the two images, dimensions, component IDs, materials, recovery and peak memory. Report the first preview and repeat edit separately. Disclose engine versions, sample size and untested platforms. Never extrapolate token savings from a render benchmark.
5. Keep stock Blender as the default. Review the operator card before proposing changes. Technical success cannot authorize adoption. For a real design use `cad lab studio` with the local stock bridge only.
