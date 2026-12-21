# Engineering lab

Use the lab to [render with native Windows Baku](#render-with-native-windows-baku), [author public scenes in Baku and render in stock Blender](#author-the-public-references-in-baku-and-finish-on-windows-hip) or [compare two renderers on the same input](#run-a-matched-trial). These workflows have separate release pins. CAD and BIM masters remain authoritative. Stock Blender remains the default for project renders. No model provider is involved.

## Choose a verified device

Use [hardware-aware rendering](hardware.md) for native stock Blender device checks and CPU versus GPU campaigns. Keep the output outside the checkout. These trials never invoke a candidate. Read the [Baku build review](baku-compatibility.md) before proposing another platform.

## Render a project locally

Build and validate the project. Run `./cad lab studio NAME` for two stock Blender renders, an editable studio.blend scene and checks.json. The default is CPU until a station saves a passing, faster device check. Use `--assembly` for a checked assembly or `--framing` for structural members of a building. For local stock Blender renders you can also pass `--size WIDTHxHEIGHT` (256–3840 per axis), `--samples N` (4–256), `--denoise` (Cycles OpenImageDenoise), and `--camera-side -y|+y|auto` (`+y` views the front of wall assemblies projecting toward `+Y`, and `auto` selects `+y` for thin wide wall geometry). Procedural wood tones cover `osb`, `birch`, `maple`, `spf`, and `ply` alongside `oak`, `walnut`, and `cedar`. Use an unused `--output` directory for an explicit destination. By default the output goes under the project's out directory. The command respects intent.json and verifies the source revision again before publishing. It never sends a project to Baku. Material colors and lighting are illustrative. Keep the renders and scene private. This workflow requires a 3D model.

## Discover and monitor

The lab is offline unless a network action such as scan --online or fetch is requested. Discovery reads only public GitHub metadata. Baku is always watched. Add up to eleven other public repositories with --watch and choose one GitHub topic for the ten most recently updated matches. Verify licenses and publisher identity independently.

```sh
./cad lab scan --online --topic blender-mcp --output out/radar-one
./cad lab scan --online --topic blender-mcp --previous out/radar-one/scan.json --output out/radar-two
./cad lab scan --snapshot out/radar-two/scan.json --previous out/radar-one/scan.json --output out/offline
```

Scan returns 0 on success, 1 for incomplete discovery and 2 when a watched version, digest or newly discovered repository warrants review. See changes.json. API errors remain visible. No discovered text or installer is executed. Pin changes require a separate code review.

For a recurring local watch, schedule `bash setup/monitor-tools.sh` from this checkout with an existing scheduler, for example weekly. The script keeps independent reports and the last complete snapshot under out/tool-radar. Use one consistent topic and watch list per checkout. It does not set up a background job or send messages.

## Render with native Windows Baku

This opt-in backend authors, reopens and renders the built-in public examples on Windows x64.
Use a trusted, isolated test station with one Radeon HIP device, stock Blender 5.3
for independent verification and the local [0.7.5-hiprt.3 portable ZIP](https://github.com/wink-/baku/releases/tag/v0.7.5-hiprt.3).
The community build is **unsigned** (self-signed publisher certificate). Use it only for an explicitly authorized synthetic trial.
The [worker](../workshop/lab/native_worker.py) accepts the portable ZIP with SHA-256
`cab2a285d7311628d898ea75e7bed99e0b9396785d1611ee7cd1ef92fff99a04`.
The installer kit, upstream releases, extracted directories and launchers on PATH
are ineligible. The command never downloads, installs or updates software.

Each invocation extracts its own engine. Each session uses a new temporary profile,
short runtime directory, allowlisted environment and stdio connection. Keep the
system temporary path short for Windows sockets. The processes run with the
current user's Windows permissions. Separate profiles do not provide OS-level
filesystem or network isolation. Use an offline test machine without sensitive data.
The command accepts no projects, custom scripts or existing scenes.

Run these examples separately in a fresh checkout. Set `$kit` to the local portable
ZIP. Use a new external destination each time. The memory and disk figures are
planning estimates for one case. Check available resources before larger runs.

```powershell
$kit = "../baku-0.7.5-hiprt.3-windows-x64.zip"
.\cad.cmd hardware-info --json
.\cad.cmd machine recommend render --ram-mib 4096 --vram-mib 2048 --disk-mib 4096 --json
.\cad.cmd lab native --kit $kit --backend hiprt --scene all --output "../native-stills" --json
.\cad.cmd lab native-report "../native-stills" --json
.\cad.cmd lab native --kit $kit --backend hip --animation --output "../native-loop" --json
.\cad.cmd lab native-report "../native-loop" --json
```

- Pick `--scene enclosure`, `workbench` (default), `shed`, `garage` or `all`.
  Stills use Hero and Detail at 1920 × 1080, 64 samples and four threads.
  Only the workbench accepts `--animation`. Its [motion preset](#animate-the-workbench-drawers-and-doors)
  renders all 144 frames at 1280 × 720, 24 samples and 12 threads with persistent data.
  Local FFmpeg with libx264 and OpenCV video decoding are required for motion.
- Select `--backend hip` or `--backend hiprt` explicitly. Both report HIP. The
  worker requests a trace in both modes. Only HIP RT may emit the successful
  closest-hit dispatch marker. The fork logs this once per queue. Each frame
  needs a matching worker PID, HIP receipt, expected camera, samples, dimensions
  and positive per-process 3D or compute activity and dedicated memory.
- Every run respects CPU-only preferences, performs a fresh unsaved stock CPU/HIP
  probe and verifies Baku's editable file in stock Blender. Stock checks the mesh,
  units, materials, cameras, lights and any animation. Only `--backend compare`
  also renders the same file in stock Blender and both native modes.
  The command never changes project rendering, jobs or station choices.

### Repeatability and denoising

```powershell
.\cad.cmd lab native --kit $kit --backend compare --scene workbench --repeats 3 --compare-denoise --output "../denoise-study" --json
.\cad.cmd lab native-report "../denoise-study" --json
```

Choose one to five fresh render sessions per mode and setting. Each case shares
one Baku-authored file across all sessions. The renderer order rotates across
rounds. The still-only `--compare-denoise` option adds paired raw renders by
disabling Cycles denoising in memory. The order of raw and denoised sessions
alternates. The editable scene keeps denoising enabled.

Each repeat is compared with the same mode and setting in round one. In compare
mode each Baku image is also compared with the matching stock PNG in that round.
Both checks require luminance SSIM ≥ 0.95 and mean absolute RGB error ≤ 8/255.
The difference between raw and denoised images is informational. A single run
of one mode checks image validity, scene readback and GPU evidence without
claiming agreement with another renderer. Motion replay decodes the complete
movie, checks local and global errors, verifies visible motion and loop closure.

Inspect `summary.json` for medians, ranges, peak memory and worst similarity,
and `results.json` for per-session measurements. The JSON CLI includes both.
The paired time change is the median percentage change from stock in the same
round and setting. Denoising cost is the median difference between the two
render request totals. It includes any associated work. Times include writing
PNGs and selecting animation frames. Startup and scene opening are recorded
separately. Encoding and validation are excluded. GPU activity uses the busiest
Windows 3D or compute queue sampled for that process, including CPU waits.

Open `<scene>/model/source.blend` for the editable file and
`<scene>/<round>-<mode>/hip/first.png` and `warm.png` for the two views.
Raw diagnostic folders end in `-raw`. Motion writes `workbench.mp4` beside
the run's `hip` folder. Replay verifies the recorded hashes and measurements
without starting a renderer. Keep the entire trial local. A nonzero exit or
missing report means the trial is incomplete or failed. Keep that folder and
retry in a new destination. A digest cannot authenticate the publisher or
authorize adoption. See the [compatibility review](baku-compatibility.md).

## Author the public references in Baku and finish on Windows HIP

This opt-in lab uses [Baku 0.7.5](https://github.com/anomalyco/baku/releases/tag/v0.7.5)
in an isolated WSL worker. Stock Blender on Windows renders the saved file with
Cycles HIP. The command accepts only the four built-in public fixtures. It cannot
load a project, an arbitrary scene or a caller-supplied script. Project rendering and
the older matched comparison retain their existing defaults.

Use a clean checkout, Windows x64 with trusted stock Blender 5.3 and one HIP
device, OpenSSL 3 (including Git for Windows), and a trusted WSL2 Linux x64
distribution. WSL needs merged /usr, working unprivileged bubblewrap namespaces,
Python 3.10+, tar and either zstd or the system apt-helper with zstd support.
Use the default distribution or specify `--wsl-distro NAME`. No Linux Blender,
WSL GPU access, Baku installation or model provider is needed.

Use new folders outside the checkout. Skip the fetch step if you already have
the verified 0.7.5 kit. Only the fetch command contacts GitHub.
It verifies the signed checksum list and the separate handoff archive pin.
The standard `lab fetch` without `--handoff` still selects 0.6.0.

```powershell
.\cad.cmd machine recommend render --ram-mib 4096 --vram-mib 3072 --disk-mib 4096
.\cad.cmd hardware-info --json
.\cad.cmd lab fetch --handoff --output "../workbench-kit"
.\cad.cmd lab handoff --kit "../workbench-kit" --scene all --output "../reference-trial" --json
.\cad.cmd lab handoff-report "../reference-trial" --json
```

Choose `--scene enclosure`, `--scene workbench` (default), `--scene shed`
or `--scene garage` for a single pair. The shed uses the standard framing
starter. The garage includes both levels. The complete run uses one fresh
unsaved CPU/HIP control, then processes the four examples serially in new
workers. Keep each failed attempt and use a new destination for a retry.

1. Workshop checks the example digest, builds and validates the public design,
   strips native solids and converts mesh positions from millimetres to metres.
   The offline worker sees read-only mesh data and fixed drivers, a private
   writable directory and no GPU. Its runtime and temporary extraction live
   on the Linux filesystem.
2. The [planner](../workshop/lab/authoring.py) projects the actual vertices to
   fit the hero camera, adjusts the ground and three area lights to the geometry,
   and specifies finishes and optional rigid motion in `plan.json`. This file is
   generated internally. The [Psychoscript](../integrations/baku_scene.js) builds
   the meshes and studio from an empty scene and saves an editable file.
   Baku reopens it and renders two 640 × 360, 24-sample CPU previews.
   Keep the Hero and Detail views distinct.
3. Windows Blender opens the same bytes with automatic scripts disabled.
   It checks every component ID, vertex coordinate (0.01 mm), triangle index,
   material assignment, camera, lighting setup and wood shader connections
   before the two 1920 × 1080, 64-sample HIP renders.
   The trial respects CPU-only station mode and leaves saved preferences alone.
4. Both views need HIP path-tracing logs, completed samples and positive
   process GPU activity and memory. Fallback fails the check. Final frames
   reduced to preview size must each reach SSIM ≥ 0.95 and mean absolute
   channel error ≤ 8/255. These are visual consistency checks across different
   quality settings. Do not infer relative speed from them.

For each passing case inspect `final/hero.png`, `final/detail.png`,
`final/<scene>.blend`, `final/plan.json` and `final/checks.json`.
With `--scene all` each case sits under its own name in the trial folder.
The suite report requires all four manifests and the same control, executable
and driver digests. Individual case folders also replay independently.
Older workbench trials remain readable. A passing command returns exit code 0
and reports `status` as `passed`. A nonzero exit requires investigation.
Keep the partial folder and inspect the relevant worker, readback, control or
HIP log locally. Replay checks recorded evidence without launching a renderer.
Keep the entire trial private. Hashes alone cannot authenticate a manifest.
A pass covers this synthetic handoff only. Arbitrary project scenes and
renderer adoption require separate review.

### Maintaining the scene builder

The [fixture loader](../workshop/lab/fixtures.py) checks the public input
against its source digest before building it. The planner generates settings
from the checked meshes. The sandbox reads only the fixed drivers and the
staged data. The [stock verifier](../integrations/baku_check.py) reads the saved
scene independently. Keep new settings in the generated plan and extend the
verifier and negative tests together. The source policy permits exactly one
Psychoscript file, `integrations/baku_scene.js`, for this worker.

Run the focused checks from the repository root on Windows with the pinned
environment. They do not need Blender, a GPU or a downloaded Baku kit.

```powershell
.\.cad\venv\Scripts\python.exe -Es setup\test.py tests.test_lab_authoring tests.test_lab_handoff tests.test_lab_native tests.test_lab tests.test_render_devices tests.test_public_release.PublicSourceTests.test_path_policy
```

After changing a driver, rerun the affected native trials. See the
[recorded reference results](baku-compatibility.md#reference-results) for
the scope of the checks and the distinction between still and motion coverage.

### Animate the workbench drawers and doors

Use the same signed 0.7.5 kit and a new external trial folder. This option
also needs local FFmpeg with libx264 and an OpenCV build with video decoding.
Run one job at a time. The resource figures below are planning estimates.

```powershell
.\cad.cmd machine recommend render --ram-mib 4096 --vram-mib 2048 --disk-mib 3072
.\cad.cmd hardware-info --json
.\cad.cmd lab handoff --animation --kit "../workbench-kit" --output "../workbench-motion" --json
.\cad.cmd lab handoff-report "../workbench-motion" --json
```

Baku authors four editable actions on empty objects. The upper drawer opens
350 mm, then slides back to 180 mm to reveal the lower drawer opening 430 mm.
Each door turns out 88° around its outside front edge. Both leaves and drawers
return to their closed positions. This is a motion illustration using generic
hardware. Physical slide limits, hinge offsets, clearances and loads remain
unverified. The public design and its 60 meshes stay unchanged.

1. Baku reopens its saved file and renders the Hero camera at frames 1 and 82.
   Stock Blender checks the same file and evaluates all 144 frames. Each of the
   14 moving parts must follow the expected rigid motion within 0.01 mm at its
   eight bounding box corners. The 46 other boards must stay fixed.
2. After the unsaved CPU and HIP control, Windows Blender renders 1280 × 720
   PNGs at 24 samples using Cycles HIP, persistent data and 12 CPU threads.
   CPU denoising is allowed. Every frame needs a matching frame number, HIP
   path tracing report, sample count and process GPU counters.
3. FFmpeg encodes a silent six-second H.264 MP4 at 24 fps. Replay decodes it,
   checks each frame against its PNG (mean absolute channel error ≤ 8/255
   across the frame and within every 40 × 40 pixel tile),
   checks for visible changes in both bays, compares the first and last
   frames, and applies the same preview thresholds to the closed and open poses.

Inspect `final/workbench.mp4`, `final/workbench.blend`, `final/closed.png`,
`final/open.png` and `final/checks.json`. In Blender, select `Drawer 01`,
`Drawer 02`, `Door left` or `Door right` to edit the corresponding curve.
The saved file retains the Baku settings. The Windows worker selects HIP
for its render process only.

## Run a matched trial

The first supported station is Linux x86-64 with merged /usr, system Python 3.10+, bubblewrap, OpenSSL 3, zstd, tar and stock Blender. The rest of Workshop does not depend on these optional packages. Windows and macOS can use the portable reports. For NVIDIA see [Amp Orb instructions](orb.md).

```sh
./cad lab fetch --output out/baku-kit
./cad lab bench --kit out/baku-kit --device CPU --repeats 3 --output out/cpu
./cad lab report out/cpu --output out/replay
./cad lab compare out/cpu out/repeat --output out/regression
```

For compare, first run another bench with --output out/repeat. Bench and report return 0 for ready_for_review, 1 for blocked or invalid evidence and 2 for pending. A completed benchmark can be pending. Open review/index.html inside the bench directory, or index.html inside a report directory. Keep the whole campaign for replay. Replays verify the recorded hashes, reread images and recompute decisions without launching either renderer. File hashes detect changes against the saved manifest. They cannot authenticate operator claims or prevent a forged manifest. Repeat the experiment if provenance is uncertain.

The [release](https://github.com/anomalyco/baku/releases/tag/v0.6.0) ships [GPL-3.0-or-later software](https://github.com/anomalyco/baku/blob/v0.6.0/LICENSE) separately. The fetcher pins the exact Linux archive digest and the [Ed25519 public key](https://github.com/anomalyco/baku/blob/v0.6.0/.github/release/signing.pub). It verifies the release checksum signature and SHA-256 before launch. It never pipes an installer into a shell or installs a global skill. Each worker has its own network, process and mount namespaces, temporary home and private output folder. Only the required drivers, runtime, system libraries and trial inputs are mounted. GPU mode additionally exposes local NVIDIA devices and driver metadata. Use a disposable, trusted test station. The sandbox reduces exposure. It cannot certify safety.

## What the comparison measures

1. Rebuild four public examples. The normal CAD validation and live mesh bridge generate a printed enclosure, workbench, shed frame and two-level garage. The bridge converts millimeters to meters, retains identifiers, assigns display materials and fits two cameras. Stock Blender creates the shared file once. Common preparation is timed separately.
2. For each scene, launch two fresh isolated workers in alternating order. Each receives a read-only copy of the same .blend file. Keep both workflows warm for the second render. Stock Blender runs the existing Python handoff with a small test driver. Baku runs its packaged Blender through the ba CLI and session-specific stdio MCP. Baku inspections are paged in batches of 32 objects.
3. Measure startup, open, first render, edit, save, second render, recovery, inspection and total process wall time. Both arms change cameras, save, render, disturb the camera and restore. Stock Blender uses file reload. Baku uses a snapshot. Both reopen the saved scene and return measurements. Warm iteration includes the edit, save and repeat render.
4. Check IDs, material names, face and vertex counts, metric units and each bounding coordinate within 0.01 mm. Baku must also preserve the identity transforms used for the world-coordinate meshes. Reject flat or unchanged views. Each matched view must reach 0.95 luminance SSIM with mean absolute channel error at most 8 on an 8-bit scale. Review images visually. These criteria cannot verify topology, structural safety or aesthetic quality.
5. Use passing pairs only for timing and show the failure count. Report medians and the median paired percentage change relative to Blender. Summed process RSS is sampled every 50 ms and can double-count shared memory. Different Blender versions and drivers can influence results. The 24-sample previews do not predict production-resolution timing. Language model cost and token savings are outside this test.

Edit a copy of review/candidate.json with supported attestations from [tool review](tool-review.md). Run report with --review FILE. Negative answers, expired records and failed checks block consideration. Missing evidence and increases over 10% in preview time, warm iteration or peak RSS hold the result for review. Even a fully reviewed candidate requires a maintainer decision. No command changes the default renderer.
