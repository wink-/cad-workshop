# Fleet setup and recovery

The installer updates this checkout's [machine capability store](capabilities.md). See `cad machine recommend build` for local scheduling advice. Keep private inventory and evidence separate from portable fleet reports. A portable report cannot activate a renderer on a second machine.

Use a separate Git checkout on each computer. Keep each checkout in a writable local directory. The public repository distributes the software. Keep your designs in a [personal workspace](workspaces.md). Each design has its own local folder and optional separate Git history. Machine settings, printer corrections, project files, backups and comparison reports stay out of the workshop repository.

Personal catalog records, inventory and prices are station-local. Use the [separate catalog backup and restore procedure](catalog.md#transfer-or-recover-a-station) for a private transfer. Fleet fingerprints cover built-in records and exclude private balances.

## First deployment

Use Git to clone [the public workshop](https://github.com/wink-/cad-workshop). You need internet for a fresh install and sufficient local space for Python, the CAD libraries and the download cache. Keep the three deployment files together. From the extracted deployment kit, run one command for your platform. Replace the destination with your preferred path.

**Windows x64 in PowerShell**

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\deploy.ps1 -Destination "$HOME\cad-workshop"
```

**Linux x64 or macOS on Intel or Apple Silicon**

```bash
bash deploy.sh "$HOME/cad-workshop"
```

These commands create a new checkout at the kit's tagged release. With an existing checkout at that path, the kit upgrades to the latest numbered release. Use a new checkout when switching from an installation with an unrelated Git history. For a downloaded Windows script, follow the [script trust instructions](deployment.md#installation-details) on the specific reviewed file. Do not change system-wide policy. For a source-only ZIP, use the original installer inside the extracted directory. Switching releases requires Git history.

The scripts live in `setup/` in the repository. When running from that directory in a checkout, point the deployment command at the desired destination explicitly. Use trusted checkouts and mirrors only. The updater runs code from the selected source. It checks the tag and manifest version but does not authenticate a release signature.

## Choose what this computer needs

Use `./cad` from the checkout root. In Windows PowerShell use `.\cad.cmd`. The core can generate and verify every reference design without separate native apps. Configure only the capabilities that this machine must have.

| Use | Example |
|---|---|
| Core only, inches | `./cad machine configure --core-only --units in` |
| Drafting, metric | `./cad machine configure --units mm --require draft` |
| CAD and slicing | `./cad machine configure --require workstation --require print` |
| [FreeCAD 26.3 and NativeIFC](freecad.md) | `./cad apps bim --install`, then `./cad bim-check` and `./cad machine configure --require bim` |
| Rendering | `./cad machine configure --require render` |
| Check stock Blender devices and use the fastest verified option | [`./cad hardware-probe --save`](hardware.md) |
| Return project rendering to CPU | `./cad machine configure --renderer CPU` |
| Printer calibration | `./cad machine configure --printer shop-pla` after saving that profile |
| Custom app location | `./cad machine configure --app "freecad=/opt/FreeCAD/bin/FreeCAD"` |
| Resume normal app discovery | `./cad machine configure --clear-app freecad` |

Settings live in `.cad/machine.json`. Unspecified fields retain their values. Each use of `--require` replaces the required list with all profiles on that command. Use `--core-only` to clear the list. `cad machine show` includes local paths. `cad machine reset` returns to core defaults and preserves printer files and projects. Environment variables such as `CAD_FREECAD` take precedence over local app paths.

A profile requirement affects verification, including verification during updates. Preview missing native packages with `./cad apps workstation print`. Only add `--install` when you want the native installers to run. After installation, restart the terminal and check `./cad doctor`. Discovery checks executable availability. Confirm desktop versions and plugin compatibility separately.

Station units apply to new plans, buildings and wood projects. Explicit command flags and copied plan units win. Each existing design keeps its declared units. Part geometry uses millimeters. The printer default applies to new part builds and can be overridden with `--profile`. Validation uses the settings recorded in that revision. Keep actual printer profiles and measured corrections in `profiles/local/` on the appropriate machine. The generic PLA example remains the reference for fleet comparisons.

## Verify and compare

```bash
./cad fleet check --save laptop
./cad fleet check --json
./cad fleet compare .cad/reports/laptop.json /path/to/other-report.json
```

Use a fresh portable name for each saved report. `--save` writes a new `.cad/reports/NAME.json` without overwriting prior results. Move the report to your review machine through a trusted channel. No command sends it automatically. Report paths are relative to the checkout root unless absolute. Add `--json` to compare for automated checks.

The fleet check runs doctor, including an offline check against the full dependency lock. It uses temporary projects to reopen exported geometry. The expected measurements live in [reference.json](../setup/reference.json).

| Reference | Acceptance measurements |
|---|---|
| Exchange pilot | 1,828.8 mm opening in STEP and DXF, 36.576 mm opening in 3MF |
| M4 spacer | 4.5 mm bore with the generic profile |
| Garden studio | 382.5556 ft² net, 18 CAD dimensions and a 25.4 mm PDF bar |
| Workshop shed | 9 envelope solids, 160 framing members, 4 sheets and 26.174927 m² of roof |

Comparison requires passing checks, the same release, engine fingerprint, dependency lock, Python version and measurements. The fingerprint covers shared generator and setup files, templates, catalogs, sample code, shared printer profiles, launchers and agent instructions. It normalizes line endings. Different operating systems, local defaults and optional app selections are expected. A missing required tool, mismatched geometry or dependency drift fails verification. The report includes OS, architecture, profile requirements, app availability and versions of the core runtime. It omits hostnames, user paths, project data and printer names. Keep detailed doctor output local.

## Update and recover

Try a new release on one computer. For older required workstation profiles or a rollback across v0.10.1, follow the [FreeCAD profile transition](freecad.md#make-the-version-mandatory). Stop active builds first. Keep Git work clean and save work before switching. A deployed release is a detached checkout, so use a separate branch or development clone for source edits.

```bash
./cad update --check
./cad update
./cad fleet check --save after-update
./cad rollback --check
./cad rollback --offline
```

- `update` looks up numeric vX.Y.Z tags at the official origin or an explicitly configured local mirror, selects the newest stable version and requires a fast-forward history. Use `--to v0.14.5` to select a particular update. `--check` may fetch a tag. It leaves the active version and installation unchanged.
- `rollback` selects the previous successful checkpoint. On a fresh installation with no checkpoint use an explicit older release, for example `./cad rollback --to v0.4.0`. A successful switch saves the version you just left, making the switch reversible. Each version uses its own lockfile and installer. If the version is already current, update rechecks setup.
- `--offline` uses locally available tags and cached packages only. Cache each target on that OS and architecture before disconnecting. The source tree, Git bundle and project backups exclude dependency downloads.
- Dirty or divergent checkouts, incomplete Git operations and releases that track private directories stop the switch. The updater never resets or stashes your work. A failed install attempts to restore the previous commit and its environment from cache. A failure still returns nonzero even when restoration succeeds.
- After an interruption, inspect the checkout and run `./cad recover`. If the older version has no fleet CLI or the environment is broken, use `bash .cad/recover.sh` or `.\.cad\recover.cmd` at the checkout root. Add `--offline` if needed. These launchers are created during a switch and use the original base Python runtime. With no unfinished operation they switch back to the saved checkpoint. Keep that Python installation available. If it was removed, run the current setup script to recreate Python before using the recovery command. Leave checkpoint files in place until recovery succeeds.
- Projects stay in place across a switch. An earlier generator may be unable to interpret a newer design. Use the matching release and restore a separate copy for tests. Avoid sharing a live virtual environment between machines.

## Private project sync

Start with an **empty private GitHub repository per project**, separate from the workshop. Use Git and an authenticated GitHub CLI with access to that repository on each computer. GitHub transfers check the exact repository name and PRIVATE visibility on every operation. Check your Git credentials separately. A missing visibility check fails closed. Alternatively, supply an absolute path to a dedicated bare Git repository on private storage that both machines can reach. You control the storage permissions and backups for that option. Create one with `git init --bare -b main /private/storage/cabin.git`.

Use the same project name on every machine. On the first computer, after creating a local project named cabin, substitute the real destination in the following commands.

```bash
./cad sync init cabin --remote OWNER/cabin
./cad sync status cabin
./cad sync push cabin -m "Initial reviewed layout"
```

Initialization sets up a nested project repository. It does not send the source. Push commits the current brief and design, including subsequent changes to already tracked sources. Only use it after reviewing the changes. Add a native master explicitly with `--include "src/cabin.FCStd"` on a push. Repeat the option to select other reviewed source files. A tracked file's deletion will also be committed. Use `git -C projects/cabin diff` and `cad sync status cabin` to review it first. Generated outputs, references, local profiles, project agent instructions and unrelated files are excluded. The managed Git author is CAD Workshop with a local placeholder address. GitHub authenticates using your normal Git credentials.

On the second computer use the following commands with an unused local project name.

```bash
./cad sync clone cabin --remote OWNER/cabin
./cad build cabin
./cad validate cabin
```

Run `./cad sync pull cabin` before editing. Pull requires a clean tracked project and uses fast-forward only. Push stops on incoming changes. Use one editor at a time for binary masters. On divergence, back up the local sources and review the two histories before resolving anything. Never force a push to clear a conflict. Existing independently managed Git repositories remain under their original workflow. A change on one computer stays local until an explicit push.

## Local backups

```bash
./cad backup cabin
./cad backup cabin --references
./cad restore /path/to/cabin-TIMESTAMP.zip
```

Each backup snapshots the current design, brief, project AGENTS.md if present and all portable files under src, including uncommitted work. References are opt-in. The command rejects linked paths, hidden entries inside those trees and incompatible filenames. It rereads the archive and checks every SHA-256 digest. The resulting ZIP in `.cad/backups/` is **unencrypted**. Keep a second copy on separate private storage. Git history, generated outputs, application settings and printer profiles are outside the snapshot.

Restore validates every entry and creates an independent local project under its original name. It refuses to overwrite an existing project. Test recovery in a second checkout, run build and validate there, and inspect the resulting drawings before relying on a backup. Only restore archives you trust. Checksums catch accidental changes and cannot authenticate an archive's author.
