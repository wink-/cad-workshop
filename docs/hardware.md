# Hardware-aware rendering

Built-in offline Three.js **Studio render** ([Technical vs. Studio render mode](app.md#technical-vs-studio-render-mode)) covers previews, `1920×1080` stills, and folding-table WebM clips on every station without Blender or hardware probes. This page applies only when opting into the optional stock Blender Cycles plugin (`./cad setup --profile render` or `./cad apps render --install`) for path-traced hero renders and GPU qualification.

The [machine capability store](capabilities.md) uses these checks to advise agents. A saved probe updates private measurements. New stock device campaigns record their replayed summary automatically. Their files remain outside the checkout. Use `cad machine recommend render` before starting work.

Use the same stock Blender installation for the CPU control, accelerator tests and project renders. Only the renderer changes. Editable masters, design validation, printer settings and simulation results remain independent.

## Set up a station

From the checkout, use `./cad` on macOS and Linux or `.\cad.cmd` in Windows PowerShell. Run the [core installer](deployment.md) first. Use `cad apps render` for the native package preview. If Blender is missing, `cad apps render --install` installs it through the configured package manager. Use a trusted installation. Do not set `CAD_BLENDER` to a candidate build.

```powershell
.\cad.cmd hardware-info --json
.\cad.cmd hardware-probe --save
.\cad.cmd machine show
.\cad.cmd hardware-info --json
```

`hardware-info` reads local hardware and checks the last saved result. It never launches Blender. **Fleet → Inspect hardware** in the local app shows these same details on demand. Keep inventories, local paths and diagnostics private. The portable fleet report excludes device details.

`hardware-probe` enumerates engines and Cycles devices with factory preferences, generates the Phase 18 enclosure, then runs two real renders per available backend. A CPU control is mandatory. The probe also checks EEVEE on Vulkan separately on Windows and Linux. Use an unused `--output` directory outside the checkout or accept a timestamped folder under `CAD Workshop Evidence` in your home directory. Each attempt retains local evidence. The probe returns nonzero for failed Cycles trials. An unavailable EEVEE preview does not block Cycles.

Only `--save` changes the station choice. The fastest passing Cycles backend by combined time to first preview and one saved edit wins, with CPU winning ties. This is one synthetic workload. Compare all four scenes before relying on that choice for larger work. The probe never writes Blender preferences. An interrupted saved recheck disables automatic acceleration. Check `current` and each test's `ok` separately. An unverified station defaults to CPU.

- `cad machine configure --renderer CPU` disables acceleration.
- `cad machine configure --renderer auto` reuses a current saved test. It cannot force an untested backend.
- `cad machine configure --app blender=ABSOLUTE_PATH` chooses a particular trusted executable. Environment overrides take precedence. Run the probe again after changing it.
- `cad machine reset` restores CPU mode alongside the ordinary machine defaults. The optional ignored `.cad/render.json` keeps the policy and compact check results separate from the earlier machine schema. Do not copy it between computers.

A change to the reported processors, adapters, driver information, OS version, Blender path, executable digest or render protocol invalidates the saved choice. Rerun the probe after driver or software updates, especially where the OS omits driver details. Hardware discovery is best effort. Missing data stays unknown. A failed project render never publishes an unchecked image. Recheck the station or explicitly choose CPU and retry.

## What counts as acceleration

| Facility | Evidence |
| --- | --- |
| CPU, HIP, CUDA, OptiX, Metal, oneAPI | Cycles device enumeration followed by both camera views. Each view needs a completed sample report and one matching path tracing device. Mixed devices, missing diagnostics and fallback fail. Only one GPU per backend is currently supported. |
| Windows HIP, CUDA and OptiX | Each view also needs positive per-process 3D or compute activity and dedicated memory on Windows performance counters. A disabled counter provider or a render too short to sample can block qualification. |
| EEVEE Vulkan | A separate stock factory scene must render a nonblank PNG and identify a hardware Vulkan context. Device enumeration alone never qualifies it. This check does not participate in Cycles selection. |
| Workbench | Reported when registered. No performance or acceleration claim. |
| Baku | The [synthetic lab](lab.md) supports the signed Linux kits and a separately pinned, unsigned [Windows HIP fork](lab.md#render-with-native-windows-baku). Neither can qualify a project renderer. See the [build review](baku-compatibility.md). |

Device labels in preferences show intent. The path tracing report identifies the renderer that executed the work. CPU kernel initialization can appear in an accelerated process. A CPU path tracing record in either GPU view fails the trial. A build with a different diagnostic format may need an updated parser before it can qualify. Use recent stock Blender with Cycles debug reports. Test each OS and GPU combination locally.

Windows uses CIM and the matching 64-bit adapter memory registry value. Linux uses procfs, PCI and driver information where available. macOS reports unified RAM separately and estimates available RAM from free and inactive pages. Optional tools include `vulkaninfo`, Linux `lspci` and `nvidia-smi`. They are never installed by inspection. The locked Python environment now declares its existing psutil 7.2.2 dependency directly for process and system memory sampling.

## Reproduce the comparison

Choose a new external folder. Close other compute-intensive workloads and run the campaign serially. These commands work offline after installation.

```powershell
.\cad.cmd lab devices --device HIP --repeats 3 --output "../device trial"
.\cad.cmd lab devices-report "../device trial" --output "../device replay" --json
```

Replace HIP with CUDA, OPTIX, METAL or ONEAPI as appropriate. An unavailable accelerator cannot qualify. The campaign itself never changes the saved station choice.

1. Rebuild the printed enclosure, workbench assembly, shed framing and two-level garage through the checked Phase 18 fixtures. Freeze a single stock Blender file per case. Every trial opens a copy with the same digest, cameras, lights, materials, Cycles seed 18, four threads, four bounces, 640 × 400 output, 24 samples, no adaptive sampling and no denoising.
2. Alternate the first arm by scene and round. Each arm uses a fresh factory process. Measure startup to bridge readiness, file opening, first render, camera edit, save, warm render and recovery separately. Preview includes startup, opening and first render. Iteration includes editing, saving and warm rendering. The first render is cold within its process. OS and driver caches are left intact.
3. After the saved edit, disturb the camera and attempt an invalid camera lookup. Require rejection, restore the saved view, reopen, then compare metric units, component IDs, materials, mesh counts and bounds within 0.01 mm. Require both images to be nonblank and distinct, with matched luminance SSIM at least 0.95 and mean absolute channel error at most 8 / 255.
4. Sample system RAM in use and Blender resident memory at 50 ms intervals, using the Windows working set high-water mark where available. GPU counters use roughly 30 ms intervals entirely within a render. Windows records the busiest eligible engine and peak dedicated allocation for the Blender process. Linux uses DRM client counters when available. Unsupported counters, including macOS and some Linux drivers, remain null. Peak activity is not average utilization. Other programs affect system RAM.
5. Open `review/index.html` and `review/results.json`. Medians use passing pairs only. Paired change is the median of individual percentage changes relative to CPU. Exit 1 flags failed or incomplete campaigns. Keep the whole directory, including partial attempts. Replay checks file hashes, ordering, devices, images and measurements without executing a renderer. Hashes detect accidental changes and do not authenticate a forged manifest.

These preview timings apply to this four-thread protocol. Do not extrapolate to an all-core CPU, a production render, or another computer. Visual similarity does not certify CAD accuracy or structural performance.

## Project rendering and isolation

`cad lab studio NAME` uses the checked stock path and verifies the saved revision before publishing. Windows and macOS run the trusted desktop executable with factory startup, automatic scripts disabled and a temporary profile. Linux project renders keep bubblewrap isolation. The Linux-only `--blender-dir` override uses CPU. Missing sandbox prerequisites or GPU device access fail closed. Native device tests use only built-in synthetic scenes and ordinary local process permissions. They provide no sandbox for untrusted software. Never point them at Baku or an unreviewed binary.
