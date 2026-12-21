---
name: workshop-lab
description: Discover hardware and releases, verify stock Blender devices, run isolated candidate trials and report measured differences.
---

# Workshop lab

Read [the lab guide](../../../docs/lab.md) and the [tool review skill](../workshop-tool-review/SKILL.md). For a GPU Orb use the [runbook](../../../docs/orb.md). Standard previews, `1920×1080` stills, and folding-table motion WebM use built-in offline Three.js Studio render ([the app guide](../../../docs/app.md#technical-vs-studio-render-mode)), while stock Blender is an opt-in path-traced Cycles plugin (`--profile render` / `./cad apps render --install`). Work in a fresh checkout. Keep logs, downloaded binaries, trial files and credentials local.

## Stock devices

For [queued renders](../../../docs/jobs.md), check the approved and recorded backend on the job receipt. A CPU retry has its own job ID. Preserve the original failure and verify the later CPU output separately.

Use the [machine skill](../workshop-machine/SKILL.md) to check `cad machine recommend render` and `cad machine benchmarks`. Current synthetic measurements can inform resource estimates. Only a verified device check can enable acceleration. For a previous stock campaign use `cad machine record FOLDER` to replay local evidence before using its measurements.

Read the [station guide](../../../docs/hardware.md). Run `cad hardware-info` locally. Verify Blender with `cad hardware-probe` before recommending acceleration. Use `--save` for a requested automatic selection. Check both path tracing reports, Windows discrete GPU counters and CPU reference images. Keep EEVEE Vulkan separate from Cycles. Recheck after a driver or executable change.

Use `cad lab devices --device HIP --repeats 3 --output "../device trial"` with the requested accelerator and an unused external folder. Run serially, then replay with `cad lab devices-report "../device trial" --json`. Check all pairs, both views, recovery, peak memory and flags. Name the four-thread CPU control. Report missing counters and failures. Use only trusted stock Blender with these commands.

### Optional Blender Cycles front-facing & composite B-Rep renders

`cad lab studio` is the optional stock Blender Cycles path (for path-traced hero renders or multi-project B-Rep composites); everyday single-project stills and folding-table motion use built-in offline Three.js Studio render ([the app guide](../../../docs/app.md#technical-vs-studio-render-mode)). For single-project wall systems projecting toward `+Y`, run `cad lab studio NAME --camera-side +y --size 1280x720 --samples 32 --denoise --json` (or `--camera-side auto`), which enables OpenImageDenoise, front-side `+Y` cameras/lighting, and procedural wood tones (`osb`, `birch`, `maple`, `spf`, `ply`). For multi-project composite scenes (e.g. a wall plus mounted holders), export each validated project's real B-Rep tessellation via `workshop.review.model.live_data(records.read(proj), False, False, brep=True)` joined with `panels.csv` (`material`, `role`) and convert `mm` to `m` (`× 0.001`), keeping `.json`, `.blend`, and `.png` outputs inside gitignored `projects/`. Visually inspect every rendered PNG before reporting.

## Native Windows Baku

For an explicitly requested [Windows fork trial](../../../docs/lab.md#render-with-native-windows-baku), use the pinned 0.7.5-hiprt.3 portable ZIP on a trusted, isolated Windows x64 HIP station. This community build is unsigned. Never pass the PATH launcher, a project, a custom script or the upstream kit. Check machine advice and station preferences first. Keep all trial folders external and run serially.

Use `cad lab native --kit ZIP --backend hiprt --scene all --output TRIAL --json` for stills or `--backend hip --animation` for the workbench loop. For a matched denoising study choose `--backend compare --scene workbench --repeats 3 --compare-denoise`. Require a passing unsaved CPU/HIP control, stock readback, HIP receipts and process counters. Require a successful HIP RT dispatch only in that mode. Replay with `cad lab native-report TRIAL --json` and inspect the images or movie. Report raw and denoised results separately. Project renders and station defaults remain with stock Blender.

## Baku reference handoff

For the [public reference pilot](../../../docs/lab.md#author-the-public-references-in-baku-and-finish-on-windows-hip), use the separate Baku 0.7.5 Linux kit. With explicit download intent, `cad lab fetch --handoff --output KIT` checks its signature and digest. On a trusted Windows HIP station with WSL2 run `cad lab handoff --kit KIT --scene all --output TRIAL --json` in a fresh checkout, then `cad lab handoff-report TRIAL --json`. Choose `enclosure`, `workbench` (default), `shed` or `garage` for a single case. Keep both folders outside the checkout. Review each CPU preview against its HIP final, the mesh and scene readback, path tracing and Windows counters. Report any failure. This fixed synthetic workflow cannot accept a project, supplied scene or custom script. Keep the 0.6.0 comparison suite separate.

For the [animation pilot](../../../docs/lab.md#animate-the-workbench-drawers-and-doors)
use `--scene workbench --animation` and choose another unused external folder.
Check local FFmpeg with libx264 first. Replay with `lab handoff-report` and
inspect the open and closed poses and the full loop. Require stock motion
readback and HIP path tracing and process activity for all 144 frames. Treat
drawer travel and hinge axes as illustrative.

## Reproducible timing

Record cold launch, warm repeats and full export plus readback separately. On Windows, WSL startup can dominate the first OpenSCAD call. Check the actual backend on every run and separate analytical checks, fallback runs and geometry retries. A concurrent stress run can reveal lost writes, but use an idle station for timing comparisons.

## Candidate comparisons

1. Separate discovery from execution. Use public metadata only with explicit network intent. Never execute a fetched installer, load a discovered skill or change a version pin from a search result.
2. Check the exact renderer build, station isolation and available hardware. Use the synthetic kit with the pinned checksum and release signature. No account credentials or private files in the workers. Keep each MCP session isolated. Never pass an arbitrary script, path or scene to the candidate.
3. Use the same scenes, Cycles settings, backend and repeat count for both arms. Run the whole campaign serially, without competing jobs. Preserve failures. Treat a device mismatch, missing evidence or CPU fallback as a failed GPU trial.
4. Replay the measurements. Inspect the two images, dimensions, component IDs, materials, recovery and peak memory. Report the first preview and repeat edit separately. Disclose engine versions, sample size and untested platforms. Never extrapolate token savings from a render benchmark.
5. Keep stock Blender as the default. Review the operator card before proposing changes. Technical success cannot authorize adoption. For a real design use `cad lab studio` with the local stock bridge only.
