# Contributing to CAD Workshop

Use a fresh clone of this repository. Do not push an older checkout, unrelated Git history, all local tags or a personal project. Check your public display name and choose a GitHub no-reply address under [email settings](https://github.com/settings/emails). Changing Git settings only affects future commits.

Set the name and email for this clone before making a commit. Substitute your chosen public name and the exact no-reply address GitHub displays. Review the hook scripts before enabling them. Setting a new hooks path replaces any existing local hooks path for this clone.

```sh
git config --local user.name "Your public alias"
git config --local user.email "YOUR_GITHUB_NOREPLY_ADDRESS"
git config --local user.useConfigOnly true
git config --local core.hooksPath .githooks
```

Use the [setup instructions](README.md#install-manually-on-a-new-computer) and a [personal workspace](docs/workspaces.md). Add synthetic fixtures for regression tests. Keep private names, installation paths, supplier quotes, exact site coordinates and account details out of file content, branch names, messages and tag annotations. Substitute invented examples for project data. Inspect sample metadata and licensing before contributing third-party data.

From the root run the checks below. On Windows use `.\.cad\venv\Scripts\python.exe` for the interpreter.

```sh
.cad/venv/bin/python -Es -m unittest discover -s tests -v
git diff --cached --check
.cad/venv/bin/python -I setup/privacy.py --staged
.cad/venv/bin/python -I setup/privacy.py
gitleaks git --redact=100 --log-opts="--all --full-history" .
```

The staged check examines files in the Git index and both Git identities. The history check requires a full clone, checks historical file versions, commit identities, annotated tags and ref names. Optional hooks run the staged check, check the proposed commit message and run the history check before push. Gitleaks is a separate tool. The public CI workflow downloads a pinned, checksum-verified build. Checks on GitHub run after data has been sent. Always review locally before sending anything.

Leave generated outputs, scans, archives and personal machine settings off Git. For extensions to the file policy, explain their purpose and add privacy tests. Keep optional desktop apps optional. Report operating system, relevant tests, design assumptions and outstanding physical verification in your pull request.

Contributions to this project are made under the [MIT License](LICENSE). Third-party applications, packages, referenced documentation, product names and trademarks remain subject to their own terms.
