# Engineering lab

Compare the existing Blender handoff with Baku as a separately installed, opt-in renderer. CAD and BIM masters remain authoritative. Stock Blender remains the default. The check uses actual renders and reopened scenes. No model provider is involved.

## Choose a verified device

Use [hardware-aware rendering](hardware.md) for native stock Blender device checks and CPU versus GPU campaigns. Keep the output outside the checkout. These trials never invoke a candidate. Read the [Baku build review](baku-compatibility.md) before proposing another platform.

## Render a project locally

Build and validate the project. Run `./cad lab studio NAME` for two stock Blender renders, an editable studio.blend scene and checks.json. The default is CPU until a station saves a passing, faster device check. Use `--assembly` for a checked assembly or `--framing` for structural members of a building. Use an unused `--output` directory for an explicit destination. By default the output goes under the project's out directory. The command respects intent.json and verifies the source revision again before publishing. It never sends a project to Baku. Material colors and lighting are illustrative. Keep the renders and scene private. This workflow requires a 3D model.

## Discover and monitor

The lab is offline unless a network action such as scan --online or fetch is requested. Discovery reads only public GitHub metadata. Baku is always watched. Add up to eleven other public repositories with --watch and choose one GitHub topic for the ten most recently updated matches. Verify licenses and publisher identity independently.

```sh
./cad lab scan --online --topic blender-mcp --output out/radar-one
./cad lab scan --online --topic blender-mcp --previous out/radar-one/scan.json --output out/radar-two
./cad lab scan --snapshot out/radar-two/scan.json --previous out/radar-one/scan.json --output out/offline
```

Scan returns 0 on success, 1 for incomplete discovery and 2 when a watched version, digest or newly discovered repository warrants review. See changes.json. API errors remain visible. No discovered text or installer is executed. Pin changes require a separate code review.

For a recurring local watch, schedule `bash setup/monitor-tools.sh` from this checkout with an existing scheduler, for example weekly. The script keeps independent reports and the last complete snapshot under out/tool-radar. Use one consistent topic and watch list per checkout. It does not set up a background job or send messages.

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
