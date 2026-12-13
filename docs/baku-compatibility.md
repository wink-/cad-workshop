# Baku compatibility review

**Keep Baku experimental.** For Windows AMD project renders, use stock Blender Cycles with a verified HIP device or CPU. Baku runs only in the [synthetic lab](lab.md). The Windows release was inspected through public metadata and source only. Its binaries, signatures, performance and device use remain untested here.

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

Before any new platform trial, require a reviewed artifact pin and signature verification, a disposable offline worker limited to synthetic inputs and private scratch space, and separate sessions. Keep failed attempts and record startup through the first image as well as warm edits. Retain the current isolated [CPU](lab.md) and [NVIDIA](orb.md) comparisons and follow the [independent review process](tool-review.md) before changing defaults.
