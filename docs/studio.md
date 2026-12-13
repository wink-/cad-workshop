# Experiments, dashboards and validated handoff

Run from the checkout with `./cad` on Linux or macOS or `.\cad.cmd` on Windows. All commands below run locally. A new station can run `cad example workshop` to generate a portable five-project example under `out/`. Open the printed `index.html`. Use a browser with WebGL 2 for the interactive views.

## Compare before editing

Start from a built project. For a new bookcase try the following.

```sh
./cad new cabinet bookcase
./cad build bookcase
./cad variants bookcase shelves 2 3 4 5
./cad variants bookcase width_mm 750 800 850 --json
```

Open `index.html` in the printed experiment directory. Compare openings, mass, stock count, utilization and example prices. The stock planner uses the project settings file if present. A stock warning means that the planner could not allocate the requested cuts. Check stock feasibility separately from geometry. Command-line kerf and trim choices from earlier runs do not carry over.

| Starting project | Example after a build | Check |
| --- | --- | --- |
| Catalog plate | `cad variants mount dimensions.pitch_x_mm 54 60 66` | Hole spacing, outside envelope and remaining wall |
| Custom enclosure | `cad variants case parameters.width 92 100 108` | Port, bosses, volume, filament estimate |
| Bookcase | `cad variants bookcase shelves 2 3 4` | Clear heights and sheet use |
| Floor plan | `cad variants studio scale 48 50 64` | Fit at each plotting scale |
| Shed | `cad variants shed building.pitch 4 6 8` | Ridge, roof area, lumber and stock cost |

Each trial changes one existing numeric assignment on its own line, with a plain key at the root or in a named TOML table. Use the original input units. A parameter inside a wall array needs a deliberate design edit. The tool parses the candidate again and checks the complete change before building it in a temporary directory. It keeps accepted TOML and SVG files alongside measurements in `options.json`. It returns a nonzero exit code if any trial fails and leaves the successful trials available. Try up to twelve values at a time.

The editable source stays in place. To adopt a trial, review the candidate against the current master, change only the intended field in `design.toml` and rebuild. Run `cad validate NAME` and `cad compare NAME`. Use `--lock KEY` to check a fixed interface such as `width_mm`, `parameters.wall` or `panel.left`. Find the exact keys with `cad review NAME --json`. Cabinet overlays use the front elevation and custom solids use the top view. Both show projected edges including hidden detail. The volume comparison uses the original STEP geometry.

## Browse a project or a whole station

```sh
./cad cut bookcase
./cad cut bookcase --check
./cad dashboard
./cad dashboard bookcase --portable
```

The ordinary index embeds review drawings and links to the local build folders. Search by name, filter by type and expand each file group. Filter for projects needing attention to find unbuilt designs, changed sources, failed file checks or review warnings. Refresh the index after edits or new builds. Current means that the index checked the core revision files against their recorded hashes and found no active dashboard warnings. Use `cad validate` for geometric reinspection.

The portable form requires explicit project names. It copies the checked core outputs and available matching cut, layout, IFC and miniature outputs into the index folder. It skips mismatched or damaged secondary results and flags them for review. It omits experiment folders, earlier builds, briefs, unlisted sources, reference material and backups. Copy the entire directory to keep the links working. **These files can contain dimensions, layout details, prices, print profiles and source parameters.** Inspect them before sharing. Keep the index private by default.

## Make a single design archive

```sh
./cad validate bookcase
./cad release bookcase --json
```

A release reopens the latest core exports with the project validator and checks that their source and build record remain unchanged. It writes `projects/NAME/releases/NAME-REVISION.zip` once. The output includes `design.toml`, the generator's fixed set of exports, `checks.json` and a manifest with hashes, assumptions, findings, validation environment and time. Archive creation does not contact GitHub. It excludes all separate workflows such as layouts and cut maps. Use a portable dashboard if you need those. For a private working copy including other editable sources use [backup and recovery](fleet.md).

Run `cad verify-release PATH` with the printed path. To check origin against a previously trusted SHA-256 value use `cad verify-release PATH --sha256 DIGEST`. The launcher resolves relative paths from the checkout. Supply an absolute path for an archive elsewhere. Verification checks the file list, design identity and internal hashes without extracting or running anything. The verifier supports the current schema and up to 512 MiB uncompressed. Internal hashes alone cannot identify the sender. Use a trusted channel for the digest. Physical fit, fabrication, loading, code and permit review remain separate.
