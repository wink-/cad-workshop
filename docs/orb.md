# Run the GPU comparison on an Amp Orb

Use a disposable Linux x86-64 Orb with exactly one visible NVIDIA GPU. Allow CPU time for Blender, about 5 GB of scratch space plus the Workshop installation, and network access for public downloads during setup only. Leave private projects, .blend files, tokens, account sessions and other GPU jobs off the station. The core setup in .agents/setup installs the locked Workshop environment. The GPU comparison is optional.

## Prompt for Amp

> Use the public wink-/cad-workshop repository at v0.18.0 in a fresh disposable Linux x86-64 Orb with one NVIDIA GPU. Read AGENTS.md, the workshop-lab skill and docs/orb.md. If I attached the reference kit, verify its SHA256SUMS.txt from the extracted directory, then use its workshop directory with fixtures alongside. Verify the checkout or kit version. Report the GPU, driver, VRAM, Blender version and isolation support. Run bash setup/orb.sh CUDA for three alternating paired trials on the four synthetic scenes. Keep the same backend for both engines. Verify the device receipts and activity samples, and flag fallback or incomplete runs. Return orb-evidence.zip, index.html, trials.csv and a short comparison of startup, first preview, edit-save-render time, memory, image differences, geometry and recovery. Preserve failures. Do not use private designs, push changes, weaken isolation or change system defaults. If a prerequisite is missing, report the failing check and keep the available evidence.

## Station requirements

- Use a Linux installation with /usr/bin/python3 (3.10 or newer), Bash, tar, zstd, OpenSSL 3, bubblewrap, working unprivileged user namespaces and NVIDIA driver utilities including nvidia-smi. A Debian or Ubuntu system with merged /usr is the reference layout. A container that forbids nested namespace creation cannot run this benchmark.
- Use an authorized, trusted Blender distribution with Cycles CUDA support. Many distribution packages support only CPU. The test uses /usr/bin/blender by default. For an official standalone distribution set `BLENDER_DIR` to the dedicated extracted folder containing blender and its versioned scripts folder. Mount only that distribution. Select a supported version that can read Blender 4.3 files. Prefer 4.3.2 for consistency with the CPU baseline. Record differences.
- Without an attachment, the repository regenerates the four synthetic scenes using the stock bridge. The optional portable kit includes the exact frozen scenes from the CPU campaign. Keep the directories named workshop and fixtures together. The runner checks the content digest of all eight frozen inputs before opening them.
- The script verifies and temporarily extracts Baku 0.6.0. A predownloaded Linux release directory can be supplied with `BAKU_KIT`. It must contain the matching signed checksums, binary signature and archive. No candidate installer runs.

## Run

From the root of the installed checkout, or from workshop inside the checked kit, run this command.

```sh
bash setup/orb.sh CUDA
```

If both renderers support OptiX and a separate test is desired, run `bash setup/orb.sh OPTIX` in a new campaign. Never pool different backends. The script prints the trial folder under out. When technical checks pass with adoption pending, it reports that decision and exits successfully. A blocked campaign exits nonzero. Keep the results folder and any process.json on failure. A failure during preparation can occur before a review exists.

## Confirm actual use

Check each receipt for both renders. Baku must report the requested backend. Stock Blender selects only the matching GPU and disables the CPU device for Cycles. Each renderer must show positive GPU utilization and allocated memory during each view. The driver measurements cover the entire GPU. Use a dedicated idle station. Very short renders or unavailable counters can leave a run unverified. Do not infer success from an installed driver, a GPU model name or speed alone.

Recheck results with `./cad lab report out/orb-XXXXXXXX/results --output out/rechecked`. Review the status and exit codes in [the lab guide](lab.md). Review diagnostics for local identifiers before sending evidence. Share files through the current task only. Do not publish binaries, scenes, machine paths or runner logs in Git.
