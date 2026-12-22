# Keep projects separate from the application

The application repository is public. It contains the engine, reusable catalogs, example inputs, agent instructions, tests and installers. Keep your real designs and supplier data outside this repository. CAD Workshop works offline after setup.

## Start with a personal folder

Run from the application checkout. Use `.\cad.cmd` in Windows PowerShell.

```sh
./cad workspace show
./cad workspace init
./cad workspace show --json
```

Use `init` once for a new empty workspace. By default this creates `cad-workshop-personal` alongside your checkout. Supply a new folder to choose another location, for example `./cad workspace init "$HOME/My CAD data"`. For an existing initialized folder use `./cad workspace use PATH`. Relative paths are resolved from the application root.

The location printed by `workspace show` is private. Keep the output out of issues and public logs. The marker and pointer files are local state. There is no automatic upload, file transfer or account connection.

| Location | Contents |
| --- | --- |
| Personal folder — `projects/` | Editable inputs, project history, references, builds and checked designs |
| Personal folder — `profiles/local/` | Printer profiles and calibration evidence |
| Personal folder — `.cad/` | Private catalog database, project backups and workspace marker |
| Personal folder — `out/` | Project dashboards, catalog reports and backups, imported reference reports and drawing callouts |
| Application — `.cad/` | Runtime, local tools, machine settings, recovery state, workspace pointer and fleet reports |
| Application — `out/` | Isolated reference examples |

Project paths in other guides are relative to the active data location. Run commands from the application root. Built-in printer profiles, templates and reference data always come from the checkout. Recheck the selected printer and calibration on each physical machine.

## How selection works

An explicit selection is recorded in the checkout's ignored `.cad/workspace.json`. If the selected folder disappears or is invalid, repair the selection with `workspace use PATH`. Commands requiring personal data fail instead of opening another database. If a CLI command (`cad workspace show`, `cad status`, `cad doctor`) hits a filesystem permission error (such as Windows `WinError 5`), it reports the folder ownership/ACL check and `cad workspace use PATH` remediation while MCP responses stay path-free. Personal folders must be real directories, separate from the application. Avoid symlinks and directory junctions.

Without a selection, an initialized sibling named `cad-workshop-personal` is discovered when there are no existing project folders, printer overrides or local ledger to hide. Otherwise the original ignored checkout-local paths remain active. Use `workspace show` before and after switching. Selecting a different folder never merges, moves or deletes your old files. Keep the workspace on storage you control. A folder name and Git ignore rules do not encrypt data.

## Move between installations

The first public release has an independent Git history. Use a fresh clone and an unused destination. Do not merge, force-push or push tags from a different repository into this one. A checkout that predates the public history cannot be updated across this boundary with `cad update`.

1. Make private copies of your original data first. For a project, `cad backup NAME --references` includes permitted reference files. Keep separate copies of any original scans, output revisions and native files outside the backup scope. Check [backup limits](fleet.md).
2. Use the [catalog backup procedure](catalog.md#transfer-or-recover-a-station) for inventory, quotes and personal catalog items. Preserve the digest separately.
3. From the new checkout run `cad workspace init` for a new folder or `cad workspace use PATH` to reuse one on the same machine. Restore project backups with `cad restore ARCHIVE` into unused names. Transfer local profiles only if they belong to the printer being used.
4. Run `cad build NAME`, `cad validate NAME`, `cad catalog check` and `cad fleet check`. Verify important measurements, physical clearances and prices before relying on the results. Keep the original backup.

For a separate private Git remote per design, see [project sync](fleet.md#private-project-sync). Neither a public checkout nor a Git clone backs up the personal workspace. Keep one authoritative inventory. Avoid concurrent use of a ledger over a shared network filesystem.

## Check and sync across computers

Run the workspace scanner before moving or after pulling a private `cad-workshop-personal` repository onto another computer:

```sh
./cad workspace check [PATH] [--project NAME ...] [--fix] [--rebuild] [--git-sync] [--json]
```

- **Read-only by default**. Checks workspace structure, Studio state, SQLite sidecars and ledger integrity, settings, printer profiles, arsenal files, Git readiness, project sources, links, locks and revision status. For built projects marked **Current** or **Review**, it also reopens the latest exports with the current validator. This can take longer than loading the project list. A saved drawing can match its original file hash and still fail today's validator.
- **`--fix`**: applies safe, non-destructive repairs — recreates missing required directories, creates missing `.cad/personal.json`, removes stale `.cad/server.json` and empty `out/.workshop-save` locks, and rebuilds missing arsenal search indexes. Never rewrites user design files or overwrites a custom `.gitignore`.
- **`--rebuild`** builds missing and stale generated revisions and retries failed export validation. Each candidate is built separately and validated before a new revision is appended. Existing revisions, design inputs and requirements stay in place. Check any dependent cut plans, templates and other jobs against the new revision. Assembly edits and repairs stay in Studio.
- **`--project NAME`** limits project checks and rebuilds. Repeat the flag to select multiple names. Workspace checks still run. Git preflight requires a complete scan, so the filter cannot be combined with `--git-sync`.
- **`--git-sync`**: verifies (or with `--fix`, writes) a private-repo `.gitignore`, `.gitattributes` (enforcing LF line endings for hashed text files and binary for `.sqlite3`), and `.gitkeep` files in empty required directories, and runs pre-upload safety checks for nested `.git/` repos, secrets/credential files, oversized files (warning at 25 MiB, blocking at 95 MiB), running Studio / uncheckpointed SQLite sidecars, OS junk files, and accidental pushes to the public `cad-workshop` remote.

### Repair selected exports

Run the first command to inspect, then add `--rebuild` to repair only the selected projects.

```sh
./cad workspace check --project bench --project table --json
./cad workspace check --project bench --project table --rebuild --json
```

A failed export check reports `validation_failed`, marks the project `Rebuild` and exits nonzero until resolved. Inspect missing profiles or other input errors before retrying. A failed candidate is never counted as repaired. `projects_validated` counts checked builds only. Unbuilt designs can load without having exports to validate.

Design advisories appear separately in `projects_for_review` and each project's `review_codes`. The standard concept notice is excluded. A valid **Review** project keeps its warnings and does not trigger another build. Changing joints, hardware, dimensions or recorded requirements is a separate design decision.

### One-time Home PC setup (private repo)

1. Close Studio so SQLite checkpoints cleanly (no `.cad/catalog.sqlite3-wal` sidecars).
2. Run `./cad workspace check --fix --git-sync` from the `cad-workshop` checkout.
3. Initialize and push `cad-workshop-personal` to a **private** Git repository (`git init`, review `git status`, commit, and push).

### One-time Work PC setup

1. Clone the public `cad-workshop` repo and run its setup script.
2. Clone your private `cad-workshop-personal` repo next to it (e.g. `../cad-workshop-personal`).
3. Run `./cad workspace check ../cad-workshop-personal --fix` to restore any empty required directories and verify every project.
4. Select it with `./cad workspace use ../cad-workshop-personal`, then run `./cad start`.

### Daily handoff

1. Close Studio before committing so SQLite closes cleanly, run `./cad workspace check --git-sync`, then commit and push `cad-workshop-personal`.
2. On the other computer, `git pull` in `cad-workshop-personal`.
3. Run `./cad workspace check` (add `--rebuild` if you want all projects prebuilt, or click **Build design** inside Studio). Keep both machines on compatible `cad-workshop` versions when syncing `.cad/catalog.sqlite3`.

> **Tip:** You can ask an agent to *"commit my workspace"* — it will run `cad stop` if Studio is active, run `cad workspace check --git-sync --json`, stop on any blocker, and commit/push only inside your private personal workspace repo when all checks pass.
