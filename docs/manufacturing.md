# Manufacturing preparation

Run `./cad example manufacturing` from the workshop root. On Windows use `.\cad.cmd`. Open the returned `index.html` locally. Choose a process, enlarge the drawing, and inspect the files, checks, assumptions and settings. Each sample includes its own verified ZIP. The example creates temporary projects and leaves existing designs alone.

## Select a process

| Process | CAD source | Main outputs |
| --- | --- | --- |
| [fdm](manufacturing-fdm.md) | part, profile, custom | Six orientation scores, estimated support and filament, bed-positioned 3MF |
| [multimaterial](manufacturing-multimaterial.md) | part, profile, custom | Two registered bodies split at one height, colored 3MF assembly and material schedule |
| [cnc](manufacturing-cnc.md) | flat part or convex profile | Stock, fixture and backing STEP, setup DXF, feature and operation schedule |
| [laser](manufacturing-laser.md) | part or profile | Nominal and compensated DXFs, sheet layouts, cut lengths and placement tables |
| [sheetmetal](manufacturing-sheetmetal.md) | four-hole plate | One or two 90° flanges, allowance and deduction, cut DXF, bend drawing, flat and folded solids |
| [router](manufacturing-router.md) | convex profile or flat part | Bushing-compensated pocket guide, registration holes, STEP, DXF and 1:1 PDF |
| [drawing](manufacturing-drawing.md) | catalog part | Dimensioned views and sections, inspection limits, vector PDF, 1:1 DXF and CSVs |

Select just one with `./cad example manufacturing --process sheetmetal`. The example settings are assumptions. A particular shape, size or stock choice may be incompatible with a process. Read its guide before preparing a real job.

## Prepare a private job

For a new exercise, choose a fresh name. For an existing project review the current design and build profile first.

```sh
./cad new part bracket --type plate --hardware M4
./cad build bracket
./cad validate bracket
./cad manufacture bracket --process drawing --init
```

Inspect `projects/bracket/src/manufacturing/drawing.toml`. Replace example materials and tolerances with the actual requirements. The master geometry stays in `design.toml`. Each process has independent settings. Run `--init` once per process. It refuses to overwrite existing settings.

```sh
./cad manufacture bracket --process drawing --pack --json
./cad manufacture bracket --process drawing --check --pack --json
```

The first command prepares a new directory under `projects/bracket/out/mfg-drawing-…Z/`. Omit `--pack` on both commands to keep only the report and files. The default process is `fdm`. Read all warnings even when the status is successful. A failed attempt leaves previously published jobs untouched.

- Changing CAD inputs or the printer profile requires a fresh CAD build. A rebuild has a new revision ID. Generate the associated jobs again.
- Editing only process settings requires a new run of that process. A checked job matches the exact input bytes. A check compares the newest job of that type to the validated current CAD revision and verifies its files and any package. It does not repeat fabrication calculations.
- The [source backup](fleet.md) includes editable settings under `src/`. Keep the generated ZIP separately to preserve an issued manufacturing job. Printer settings in `profiles/local/` belong to the individual station.

## Printer calibration library

Run `./cad print-profiles --json` to inspect shared and local profiles. Use the profile ID to examine one record. To start a profile, replace the sample names with your actual printer and material.

```sh
./cad print-profiles bench-pla --init --printer "Bench printer" --material PLA
./cad print-profiles bench-pla --json
```

The first command creates `profiles/local/bench-pla.toml` using `generic-pla` as a template. Supply `--base ID` to copy different initial settings. Every new template resets the hole adjustment to zero. Review actual usable bed dimensions, margins, nozzle, width, layer height, perimeter count and minimum layers before use. These values are geometry checks and planning inputs. Confirm separate slicer settings on the machine.

Follow [coupon calibration](mechanical.md#calibrate-on-a-real-printer) with five measured, cooled bore diameters. Use `cad calibrate` with `--save NEW-ID` to create a separate local profile. The library records time, coupon revision, mesh digest, modeled and measured diameters, correction and profile fingerprints. If the saved settings change, the library flags the record for review. Earlier records have limited provenance. A recorded coupon still needs another physical confirmation. Recheck before changing filament, nozzle, orientation or slicer settings.

## Packages and handoff

`--pack` includes `package.zip` and prints its SHA-256. To check a transferred ZIP without extracting it, use an independently received digest.

```sh
./cad verify-manufacturing PATH --sha256 DIGEST --json
```

Review the digest and expected project before extracting trusted files into a new folder. Without a trusted digest the command checks internal consistency only. It checks the allowed member names, sizes, hashes, revision identity and calculation status. It cannot establish who created a file or whether equipment settings are appropriate.

- `index.html`, `preview.svg`, CSVs and process files provide the offline review. Use the full-scale DXF or specified PDF for dimensions. Screen previews have no physical scale.
- `cad/model.step` is the nominal source solid. `cad/print.3mf` is the checked print geometry, including any applicable printer correction. Flat part and profile packages include `cad/nominal.dxf` or the laser job's root `nominal.dxf`. A custom solid has no implied flat pattern. Use the route-specific output for its stated purpose.
- `source.json` identifies the CAD build, hashes, workshop version and UTC preparation time. `cad/checks.json` is the full CAD validation record, including hashes for other original exports. `results.json` records measurements, checks and limits. Root `checks.json` covers the manufacturing files.
- `design.toml` and `settings.toml` contain complete input text, including comments. The records can identify a printer and material. Keep the package private unless sharing is authorized.

No command in this workflow generates machine programs, sends jobs or starts equipment. Confirm physical fit, stock, tooling, material compatibility and workholding separately.
