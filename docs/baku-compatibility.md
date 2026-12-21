# Baku compatibility review

**Stock Blender remains the project renderer.** The [synthetic lab](lab.md) supports three separately pinned Baku workflows. Only the community Windows fork below was exercised on native Windows HIP. The upstream Windows builds were reviewed from source and release metadata.

## Native Windows 0.7.5-hiprt.3 (current pin)

The lab currently pins the [0.7.5-hiprt.3 community release](https://github.com/wink-/baku/releases/tag/v0.7.5-hiprt.3)
(single dual-mode portable ZIP, SHA-256 `cab2a285d7311628d898ea75e7bed99e0b9396785d1611ee7cd1ef92fff99a04`).
On 20 December 2026, a single-round matched `workbench` comparison (`--backend compare --repeats 1 --compare-denoise`)
passed end-to-end and offline replay (`max_vertex_error_mm: 0.000119 mm`, `60` parts, `58,016` triangles).
Both `1-hiprt` frames logged `BAKU_HIPRT_DISPATCH gfx1032 491520` while `1-hip` omitted it; both logged the
harmless CUEW warning on AMD.

| Renderer | Denoising on | Denoising off | Paired denoise cost | Change vs stock (on / off) | GPU on / off | Peak VRAM on / off | Min SSIM vs stock (on / off) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stock Blender 5.3.1 | 30.97 s | 10.37 s | 20.60 s | — | 26.1% / 79.9% | 1,286 / 1,207 MiB | — |
| Baku HIP | 37.06 s | 11.16 s | 25.90 s | +19.67% / +7.67% | 25.9% / 85.3% | 1,376 / 1,296 MiB | 0.999975 / 0.999970 |
| Baku HIP RT | 36.85 s | 10.50 s | 26.35 s | +18.99% / +1.28% | 22.4% / 79.2% | 1,355 / 1,276 MiB | 0.999996 / 0.999998 |

Raw GPU ray-tracing times matched Stock Blender closely (`+1.28%` for HIP RT, max MAE `0.0002` raw / `0.0005` denoised).
Because this check used a single round (`n = 1`), the higher denoised times (`25.90–26.35 s` denoise cost vs. `17.54–17.66 s`
in the earlier three-round `0.7.5-hiprt.1` run) should be re-measured with `--repeats 3` before drawing speed conclusions.

## Native Windows 0.7.5-hiprt.1 (previous baseline)

The [community release](https://github.com/wink-/baku/releases/tag/v0.7.5-hiprt.1)
includes a modified Blender 5.3.0 library, Radeon kernels and a trace of the first
successful HIP RT dispatch on a queue. See its [sources and notices](https://github.com/wink-/baku/blob/v0.7.5-hiprt.1/WINDOWS-SOURCES.md).
The GPL-3.0-or-later package is distributed separately. The unchanged CLI version
alone cannot distinguish this build from upstream. The [native runner](lab.md#render-with-native-windows-baku)
checks the local portable ZIP against an independent pin. The fork is unsigned.

In the original single-pass Windows comparison, the same five Baku-authored files
opened in the fork and stock Blender 5.3.1. All 304 native-to-stock image comparisons
passed before encoding. The minimum luminance SSIM was 0.999970. Both native runs
showed HIP activity, and only HIP RT logged hardware dispatch. Stock Blender logged
a HIP RT layout and CPU denoising. These timings include PNG writes.

| Workload | Stock HIP | Native HIP | Native HIP RT |
| --- | ---: | ---: | ---: |
| Eight 1080p stills, 64 samples | 145.08 s | 109.74 s | 109.42 s |
| 144 workbench frames at 720p, 24 samples | 499.43 s | 475.10 s | 475.32 s |

The two native totals differed by less than 0.3% on each workload. The comparison
used different engine patch versions. It cannot isolate traversal speed or predict
the result for a different scene or device.

### Workbench repeatability and denoising

The [three-round trial](lab.md#repeatability-and-denoising) used one newly authored
workbench and 18 fresh sessions. Each session rendered Hero and Detail, for 36 PNGs.
Times below are medians for both views together. GPU means reflect the busiest
queue of the renderer process over the full requests, including CPU waits.

| Renderer | Denoising on | Denoising off | Median paired cost | GPU on / off |
| --- | ---: | ---: | ---: | ---: |
| Stock Blender 5.3.1 | 35.68 s | 10.47 s | 25.21 s | 22.9% / 79.0% |
| Baku HIP | 28.41 s | 10.89 s | 17.54 s | 32.7% / 87.0% |
| Baku HIP RT | 27.61 s | 9.95 s | 17.66 s | 29.5% / 82.6% |

All 24 comparisons with stock passed at the same settings, with minimum SSIM
0.999970. The 24 comparisons with round one reached at least 0.999999.
Disabling denoising changed the image, with minimum SSIM 0.918172 compared
with the denoised version. Retain denoising for final images. The measured
time difference includes associated work and does not establish which device
ran Baku's denoiser. The [CUDA loader](https://github.com/blender/blender/blob/main/intern/cycles/device/cuda/device.cpp#L22-L56)
reported a CUEW warning on this station. HIP receipts, process counters and
the mode-specific HIP RT traces passed.

The integrated command also completed separate runs of all eight HIP RT stills
(108.87 s total) and 144 HIP animation frames (473.09 s total, 963 MiB peak).
Offline replay passed for both runs. A separate regression check compared
the new PNGs against the original stock renders after verifying identical
mesh and plan hashes. These were independently authored scene files.
All 152 comparisons passed, with minimum SSIM 0.999993 for stills and
0.999972 for motion. The earlier stock timings are not paired with these runs.

## 0.7.5 reference handoff

The [reference pilot](lab.md#author-the-public-references-in-baku-and-finish-on-windows-hip) uses the signed Linux 0.7.5 archive in WSL2 for authoring and CPU previews of the enclosure, workbench, shed and garage. Only the workbench defines a motion preset. Windows stock Blender handles HIP rendering. The [Windows 0.7.5 build](https://github.com/anomalyco/baku/blob/v0.7.5/tools/build-blender.ps1#L330-L342) still disables Cycles HIP. The [0.7.5 render API](https://github.com/anomalyco/baku/blob/v0.7.5/crates/ba-spec/src/specs/render.rs#L205-L213) now accepts GPU or AUTO for EEVEE. Neither native Windows Baku nor WSL GPU rendering participates in the handoff.

### Reference results

On 19 December 2026 the signed Linux Baku 0.7.5 kit with Blender 5.3.0
authored these public examples. Stock Blender 5.3.1 on Windows reopened
the unchanged scene files. Both 1920 × 1080 views of each scene passed
the Cycles HIP path-tracing and per-process GPU checks at 64 samples.
The CPU handled denoising. The complete suite also passed offline replay.

| Public example | CAD components | Triangles | Hero SSIM | Detail SSIM |
| --- | ---: | ---: | ---: | ---: |
| Electronics enclosure | 1 | 3,424 | 0.9935 | 0.9915 |
| Workbench | 60 | 58,016 | 0.9861 | 0.9875 |
| Shed framing | 160 | 1,920 | 0.9830 | 0.9866 |
| Two-level garage | 181 | 2,700 | 0.9930 | 0.9927 |

The largest vertex coordinate error was 0.000477 mm rounded up, below
the 0.01 mm limit. SSIM compares each final view reduced to the 640 × 360
Baku CPU preview size. These observations cover visual continuity and geometry.
They do not establish comparative authoring speed or fabrication readiness.

The earlier workbench animation pilot rendered and decoded 144 frames with
HIP path tracing verified per frame. After generalizing the authoring driver,
stock Blender evaluated the motion again for all 144 frames. The maximum
moving corner error was under 0.00037 mm. This regression checked the saved
animation without rerendering the movie. The four-scene run covered stills.
Real projects and default selection remain outside this qualification.

## 0.6.0 matched benchmark

On 13 December 2026, the latest [release v0.6.0](https://github.com/anomalyco/baku/releases/tag/v0.6.0) and the default branch `dev` both pointed to [93ff7c7](https://github.com/anomalyco/baku/commit/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389). The [release workflow](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/.github/workflows/release.yml#L188-L227) uses the Windows scripts below.

| Build | What the source enables | Workshop coverage |
| --- | --- | --- |
| Windows x64 | [Cycles CPU, CUDA and OptiX, with HIP and oneAPI disabled](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/tools/build-blender.ps1#L60-L71). EEVEE uses Vulkan. [Kernel packaging](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/tools/build-blender.ps1#L109-L131) selects NVIDIA kernels only. | No Windows Baku runner. An AMD driver update cannot enable a backend excluded at build time. |
| Linux x86-64 | [Cycles HIP, CUDA and OptiX](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/tools/build-blender.sh#L56-L69) with [precompiled kernels from Blender 5.3.0](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/tools/build-blender.sh#L176-L189). HIP ray tracing is disabled. | The [pinned kit](../workshop/lab/release.py) and [isolated runner](../workshop/lab/station.py) support CPU and dedicated NVIDIA trials. An AMD trial needs separate device isolation and telemetry. |
| macOS arm64 | [Metal for graphics and Cycles](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/tools/build-blender.sh#L39-L53). | No macOS Baku runner. |

## What to test next

### Windows AMD preview

Evaluate EEVEE against stock EEVEE in a separate Vulkan trial. Match camera, materials, lighting and engine settings. The [render API](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/crates/ba-spec/src/specs/render.rs#L150-L158) requires `AUTO` for EEVEE. The [frame receipt](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/crates/ba-spec/src/specs/render.rs#L275-L281) reports only `GPU` for this engine.

Check the Vulkan adapter and output for each view. Independently sample [render worker](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/README.md#L60-L77) memory and GPU activity. Baku's [NVML memory probe](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/crates/ba-supervisor/src/vram.rs#L8-L16) leaves AMD memory unverified. Reject software adapters, missing evidence and fallback. Keep EEVEE results separate from Cycles timings.

### Cycles HIP

Compare both renderers on Linux HIP once the lab can restrict AMD device access and independently measure worker activity. Baku links its own [patched Blender library](https://github.com/anomalyco/baku/blob/93ff7c7338a24fa2cdbdff9d1f82cae4c77a0389/tools/windows.md#L21-L31). Setting `BA_STOCK_BLENDER` selects the stock comparison executable and cannot add HIP to that library. Treat a custom Windows build with HIP kernels as a new candidate.

## Isolation and review

Keep the signed Linux verification and isolation requirements for the [CPU](lab.md) and [NVIDIA](orb.md) comparisons. The unsigned Windows fork requires a specifically authorized trial on a trusted, isolated Windows station. It runs with ordinary user permissions. A digest cannot establish publisher identity. Keep failed attempts and record startup, file opening and warm edits separately. Follow the [independent review process](tool-review.md) before changing defaults.
