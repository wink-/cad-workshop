# Deployment guide

Use [fleet setup and recovery](fleet.md) for v0.18.0 release management, checks, profiles and project transfers. This page describes the underlying installers.

## Public release

Use a fresh checkout for v0.14.5. Run `cad workspace show` to identify the current data location before importing anything. See [personal workspace setup](workspaces.md). The public CI privacy job checks paths, metadata and secrets on push and pull request. Run the [local checks](../CONTRIBUTING.md) before pushing.

## Machine requirements

| Target | Core setup | Optional desktop packages |
|---|---|---|
| Windows 10/11 x64 | Windows PowerShell 5.1 or PowerShell 7, write access to checkout | WinGet and the selected package installers |
| macOS 12+ Intel or Apple Silicon | Bash, curl, unzip, shasum | Homebrew on a supported macOS release |
| Linux x64 | Bash, curl, unzip, sha256sum, glibc 2.31+, OpenGL and X11 runtime libraries | Debian/Ubuntu (sudo + apt-get) or Arch Linux (sudo + pacman), plus npm for Codex |

Use a native terminal on Apple Silicon. Windows ARM, Linux ARM and Alpine/musl are outside the pinned binary set. On Linux use a current desktop distribution. Minimal images may need additional libraries such as `libgl1`, `libxrender1`, `libxext6`, `libsm6` and `libx11-6`. Use the missing library named by doctor to choose the correct package.

Keep each checkout in a writable local directory. Use shorter paths on Windows. Do not sync a live virtual environment across computers. Each computer should build its own copy. Setup keeps local tooling in `.cad/` and uses uv's normal user cache and managed Python directory. It does not change shell profiles, authenticate to services or upload designs.

## Installation details

Use the [quick start](../README.md) from the repository root. The shell scripts select the operating system and architecture in [uv.csv](../setup/uv.csv). If an exact uv is already on PATH, setup reuses it. Otherwise setup downloads the matching wheel from PyPI, verifies SHA-256, extracts just the executable and runs it. Desktop tools use a separate [manifest](../setup/apps.toml).

- **Windows script trust.** Prefer a Git clone. A ZIP obtained through a browser may mark files as downloaded. Review the installer and verify its origin. If trusted, use `Unblock-File -LiteralPath .\setup\install.ps1` on that file before running the README command. Do not change system-wide policy. If organization policy requires signed scripts, use your administrator's approved process.
- **Core versions.** The Python patch is in `.python-version`. Direct CAD dependencies are pinned in `pyproject.toml`. The complete dependency set and artifact hashes live in `uv.lock`. Setup runs locked and accepts prebuilt wheels only. A stale lock or incompatible machine fails explicitly.
- **Online first run.** Allow PyPI package downloads and uv's managed Python downloads from GitHub releases. Proxy settings and certificates must permit HTTPS. Keep enough room for the runtime, downloaded packages and cache. A few GB of free space is recommended.
- **Offline use.** After setup, `cad` uses the local interpreter directly. Rerun `bash setup/install.sh --offline` or `.\setup\install.ps1 -Offline` with the same Python, uv and package cache available. A source ZIP or a Git bundle alone does not include those downloads.
- **Desktop tools.** Preview with `./cad apps workstation print`. Append `--install` to install missing tools. [FreeCAD 26.3](freecad.md) uses a checksum-verified official archive for the `bim` and `workstation` profiles. Other apps use system package managers. Run `./cad bim-check` to test the native BIM workflow.
- **Linux Codex.** The optional installer uses npm with a user prefix of `~/.local`. Ensure that `~/.local/bin` is on PATH before launching Codex. An existing editor or desktop agent can use the same checkout without the CLI.
- **Discovery.** Use `CAD_FREECAD`, `CAD_CODEX`, `CAD_GIT`, `CAD_PRUSASLICER`, `CAD_LIBRECAD` or `CAD_BLENDER` for an executable outside PATH or standard application locations. Use the complete executable path. Doctor reports presence only. Verify the program opens, record its release and check sign-in, printers and preferences separately.

## Verify and update

1. Run `./cad doctor` or `.\cad.cmd doctor`. Add `--profile workstation --profile print` to require both sets of tools. Missing optional programs do not fail the base check. JSON reports can include personal paths. Review before sharing.
2. Run `./cad example` or `.\cad.cmd example` and inspect both [export sets](../examples/shed/README.md). Compare measured values between machines. File hashes can change because exports contain IDs and timestamps.
3. Run tests from the checkout root.

```bash
.cad/venv/bin/python -Es -m unittest discover -s tests -v
```

```powershell
.\.cad\venv\Scripts\python.exe -Es -m unittest discover -s tests -v
```

The GitHub Actions workflow **Verify CAD installations** runs on demand on Linux, Windows, Apple Silicon and Intel Mac runners. It tests the core setup, repeat installation offline, doctor and the same test suite, including all five mechanical part generators and architectural sheet validation. It does not install GUI apps. Private repository Actions usage may count toward the owner's plan.

4. Record `git rev-parse HEAD` and the desktop versions for each tested machine. For a routine update, preserve local edits, run `cad update --check` and use `cad update`. Try one computer before updating the others. For development on main, use a separate checkout and run setup after a fast-forward pull.
5. To roll back, run `cad rollback` or select an explicit older release with `--to`. For a damaged environment, keep the rest of `.cad` intact, close running programs, rename only the venv folder to a backup and rerun setup. Desktop tools and personal projects are separate. Restore them from their own backups if needed.

## Failure checks

- **Git access.** The public source can be cloned without signing in. Use a separate authenticated private remote for each personal project. Never paste credentials into a command, issue or design.
- **Hash or lock mismatch.** Stop and confirm the checkout and download source. Never disable integrity checks to make a failed install pass.
- **Native import failure.** Read the error from the CAD round trip. Check that your Python matches the pin and the OS has the required system libraries. Installing packages in FreeCAD's Python will not repair the workshop runtime.
- **Missing desktop app.** Check the native manager, relaunch the terminal and use a path override if needed. FreeCAD, Blender and slicers keep their own interpreters and settings.

## Agent-guided setup (`cad setup`)

Fresh installs track `main` until versioned releases are tagged. After running `bash setup/install.sh` (or `.\setup\install.ps1`), run `./cad setup` (or `./cad setup --json`) to generate a passive, privacy-safe recommendation plan tailored to the computer:

- **Hardware & environment checks**: verifies OS/architecture support against `setup/uv.csv`, detects package managers (`winget`, `brew`, or `sudo` + `apt-get`/`pacman`), checks free disk space and RAM, and detects Linux headless environments (no `DISPLAY`/`WAYLAND_DISPLAY`).
- **Profile selection**: excludes both `workstation` (Codex CLI) and `render` (Blender) from default auto-recommendations. Built-in offline Three.js Studio render covers previews, `1920×1080` stills, and motion WebM without desktop installs; user-local `bim` (FreeCAD 26.3) is recommended when RAM/disk allow; `print`, `draft`, and `electronics` are promoted via `--goal` (`--goal print`, `--goal electronics`, `--goal all`, etc.); optional `render` (Blender Cycles) and `workstation` remain opt-in via explicit `--profile`.
- **30-second auto-continue countdown**: `./cad setup --apply` initializes a separate personal workspace if the checkout is still in `local` mode, previews the exact non-interactive commands (`winget` includes `--accept-source-agreements --accept-package-agreements`; `apt-get` includes `-y`; `pacman` includes `-S --needed --noconfirm`), and waits `--countdown 30` seconds so the user can press `n` or `Ctrl+C` to cancel (or `Enter` to continue immediately). Pass `--yes` to skip waiting, `--skip-apps` to configure only the workspace/units, or `--units in|mm` to save default station units. When stdin is not a TTY (scripts, CI, agent shells), `--apply` requires an explicit `--yes` or `--skip-apps` instead of auto-continuing. Installs continue past individual failures and report installed vs failed profiles, so re-running `--apply` resumes; a free-disk preflight aborts before the countdown when free space is below the selected profiles' minimum.
- **Post-checks & agent wiring**: prints follow-up checks (`./cad doctor`, `./cad bim-check`, or `./cad hardware-probe --save` when `--profile render` is explicitly installed) and copy-pasteable plugin/MCP setup commands for detected agent CLIs (`agy`, `claude`, `codex`, and standalone MCP), each tagged connected when the cad-workshop plugin wiring is already present. `cad doctor` reports the same wiring as an optional check.


## Updating to v0.3.0

Run the normal installer online once after updating. Shapely handles planar unions and intersections, ReportLab produces vector sheets and pypdf reopens them to verify scale. All three are pinned with the existing Python runtime. The sheet embeds the Vera fonts distributed with ReportLab. LibreCAD remains optional. Doctor now checks the shed, an M4 spacer and a floor plan.

## Updating to v0.4.0

Phase 4 uses the same pinned dependencies as v0.3.0. Pull the new commit and run the usual installer. A fully cached installation can update offline after the Git pull. Doctor builds the earlier samples and now checks a 16 × 12 ft concept with 160 framing solids and four sheets. Run `./cad example building` for a persistent copy. The [building guide](buildings.md) explains the optional FreeCAD audit and the workflow for existing project briefs.

## Engineering studies

Version 0.11.0 makes the existing SciPy 1.18.1 dependency explicit for numerical studies. Run `./cad example simulation` on a core station. For a BIM station also run `./cad example simulation --study structural --native` to check the selected Gmsh and CalculiX combination. On Windows use `.\cad.cmd`. Other [native solvers](simulation.md#native-software) are separate opt-in installations. Keep their Python and library environments isolated.

## Manufacturing station check

Version 0.12.0 uses the existing pinned core. Run `./cad example manufacturing --json` or `.\cad.cmd example manufacturing --json`. Expect seven checked jobs and seven archive digests. Review the example before preparing private projects. Use the [printer library](manufacturing.md#printer-calibration-library) on each computer and keep calibration local to the actual printer and material.

## Catalog station check

Version 0.14.0 adds the [parts and materials catalog](catalog.md) with SQLite from the pinned Python runtime. Run `./cad catalog check --json` and `./cad example catalog --json`. A new station starts with 148 records, 31 supplier codes, no private lots and no price history. The isolated example has six lots and seven quotes. A catalog is separate from a project. Back it up independently.
