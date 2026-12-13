# FreeCAD 26.3 and NativeIFC

CAD Workshop v0.18.0 uses [FreeCAD 26.3](https://github.com/FreeCAD/FreeCAD/releases/tag/26.3) for BIM and desktop CAD. FreeCAD identifies this build as 26.3.0. The workshop core still builds STEP, IFC, DXF and PDF files on computers without desktop applications.

## Set up a BIM computer

Run the commands from the installed workshop directory. Replace `./cad` with `.\cad.cmd` on Windows. For an older deployment, run `./cad update --check` and `./cad update` first. If the old checkout requires the workstation profile and has an older FreeCAD, first record `./cad machine show`, use `./cad machine configure --core-only` for the update, then restore the intended profiles below.

```sh
./cad apps bim
./cad apps bim --install
./cad doctor --profile bim
./cad bim-check --json
./cad freecad --path
./cad freecad
```

The first command previews the choice. Installation downloads the official archive for this computer, verifies its SHA-256 against [apps.toml](../setup/apps.toml), extracts it in a temporary directory and checks its matching command-line executable before publishing it under `.cad/apps/freecad-26.3`. The Linux AppImage is extracted so FUSE is unnecessary. macOS mounts a read-only DMG and copies its app bundle. Windows uses the x64 portable archive with 7-Zip or the system tar tool. If Windows cannot unpack the archive, install 7-Zip and put its command on PATH. Use a short checkout path on Windows. Allow several GB of free space per checkout.

The installer preserves other FreeCAD installations and reuses an existing, detected 26.3. Launch the selected application with `cad freecad`. The operating system's shortcuts and file associations are unchanged. For an offline install, set `CAD_FREECAD_ARCHIVE` to the absolute path of the matching official archive. The same digest check applies.

Discovery prefers `CAD_FREECAD`, then a machine override, the managed copy and finally normal system discovery. Point an override at the desktop executable with its matching FreeCADCmd or the extracted AppRun on Linux. An incompatible explicit override must be corrected. To resume discovery, unset the environment variable and run `./cad machine configure --clear-app freecad`. An existing incomplete managed installation is never overwritten.

## Make the version mandatory

- `./cad machine configure --require bim` requires FreeCAD alone. The `workstation` profile also requires Git and Codex.
- Each use of `--require` replaces the profile list. Repeat it for profiles you want to keep, for example `./cad machine configure --require workstation --require print`.
- Run `./cad fleet check --save station`. The report records the FreeCAD version without its path. A required missing or incompatible FreeCAD fails acceptance. Use a distinct report name per check. Run `cad bim-check` separately for geometry.
- Before rolling back to a version older than v0.10.1, remove the new `bim` requirement with `--core-only` or restore your earlier profile list. The earlier software does not recognize this profile. Reapply it when you return.

## Check a handoff

`./cad bim-check` builds the garage and courtyard in temporary directories. For an existing architectural project, run `./cad bim-check NAME` after building. The check validates the latest revision first and stops on stale source or changed exports.

A separate FreeCADCmd process runs the bundled BIM NativeIFC module on a copy. It loads all children as Part shapes, verifies their identities, containing storeys, levels, materials, solidity, bounds and volume, then saves a second IFC. The workshop independently reopens it, checking IFC4 units, identities, placements, bodies, terrain and the embedded source against the original. Expect 181 verified garage solids on two levels and 49 studio solids on one. An incomplete run, missing body or mismatched result fails even if FreeCAD exits successfully.

Keep FreeCAD's bundled Python and IfcOpenShell separate from the workshop environment. The [desktop handoff](architecture-ifc.md#check-a-desktop-handoff) opens an independent working IFC beside a checked issue. Its edits stay in that copy. Keep the design file authoritative. Use `cad import-ifc NEW edited.ifc --reference-only` to inspect changes made outside the workshop.

Native IFC embeds all of design.toml, including comments and any site coordinates. Keep the working copy private. These checks verify data exchange. Structural analysis, construction approval and code review remain separate.
