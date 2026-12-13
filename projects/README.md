# Local designs

Run `cad workspace show` to identify the active [personal workspace](../docs/workspaces.md). Project, local printer and ledger paths refer to that workspace. Keep private data and paths out of the public repository, logs, messages and pull requests.

Run `./cad new part spacer`, `./cad new building garden-shed` or `./cad new plan kitchen` from the workshop root. On Windows use `.\cad.cmd`. Each command creates a new folder containing a brief, a parameter file and source and reference folders. See the [parts guide](../docs/mechanical.md) for the build and calibration workflow.

Designs here are ignored by the workshop repository. To synchronize a design, initialize its own private Git repository inside the project folder and clone that repository under `projects/` on each computer. Exclude generated outputs and personal files from the design repository. A backup of this workshop alone does not include those designs.

For floor plans, edit the generated wall, room and opening tables in `design.toml`. See the [drafting guide](../docs/drafting.md). The working files and generated sheets remain local.

For buildings, use the [building guide](../docs/buildings.md) to start a shed or copy an existing plan. Edit the building project's own design.toml to keep all views and estimates coordinated. A copied plan is independent of its source.

The [fleet guide](../docs/fleet.md#private-project-sync) describes managed sync for new project repositories. The source and brief are the default transfer set. Select additional CAD masters under src explicitly. Use `cad backup NAME` for a checked, local source archive even before connecting a remote. Keep independent private copies and test restoration.
