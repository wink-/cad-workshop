# Security and privacy

Use trusted installations, projects and update sources. CAD files, scripts, macros and generated exports can contain executable code or private project information. Keep real projects, backups, native models and price data out of public issues and workflow logs. Use the [personal workspace guide](docs/workspaces.md) and [pre-publication checks](CONTRIBUTING.md).

If you find a vulnerability, use the repository's private vulnerability reporting option when available. Otherwise request a private reporting channel from the maintainer without posting sensitive details. Share the affected version, impact and a minimal synthetic reproduction through a private channel.

If a credential is exposed, revoke or rotate it immediately. Removing a file in a later commit does not remove it from history or from copies others may have. Treat public branches, pull requests, tags and GitHub Actions logs as public records.

## Local app and enclosure edits

Keep the app's private session link on the local computer. Anyone with the link and access to the running service can modify projects or initiate provider requests. Never forward the port. Stop the server when finished.

Use [offline commands](docs/enclosure-editing.md#try-one-local-change) for designs that must stay on the computer. When you choose an AI provider, review the destination, typed text and numeric controls before authorizing a request. Dimensions alone can identify a design. A provider can retain data or charge for a request even if you later reject the proposed change. [Testing a saved key](docs/app.md#manage-api-keys) contacts the provider separately.

Review the original master and the private edit profile before enabling compilation. Keep the [isolated compiler](docs/scad-runtime.md) and its limits intact. Preserve the full project directory, including saved versions, in private backups.
