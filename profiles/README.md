# Device profiles

Run `cad workspace show` to identify the active [personal workspace](../docs/workspaces.md). Project, local printer and ledger paths refer to that workspace. Keep private data and paths out of the public repository, logs, messages and pull requests.

Store portable reviewed printer and drawing presets here only after removing network addresses, account details, tokens and machine paths. Record the printer, nozzle, material and slicer version together. Keep machine-specific settings outside Git. The desktop software profiles are defined in `setup/apps.toml`.

## FDM planning profiles

Copy [print/generic-pla.toml](print/generic-pla.toml) to `profiles/local/my-printer.toml`, creating the local folder if needed. Replace the example values with verified machine settings. Use `cad build NAME --profile my-printer`. Local profiles stay outside Git. Shared profiles belong under `profiles/print/` and must have distinct names.

These files constrain the geometry and create a checklist. They do not configure a slicer or contain printer connection information. See [calibration and physical inspection](../docs/mechanical.md#calibrate-on-a-real-printer).
