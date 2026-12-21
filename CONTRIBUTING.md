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

From the root run the checks below. Use `.cad/venv/bin/python -Es setup/test.py` (Windows: `.\.cad\venv\Scripts\python.exe -Es setup\test.py`) for the fast parallel test suite, or run `unittest discover` directly.

```sh
.cad/venv/bin/python -Es setup/test.py -v --timings
.cad/venv/bin/python -Es -m unittest discover -s tests -v
git diff --cached --check
.cad/venv/bin/python -I setup/privacy.py --staged
.cad/venv/bin/python -I setup/privacy.py
gitleaks git --redact=100 --log-opts="--all --full-history" .
```

The staged check inspects files in the Git index, the default check inspects currently tracked files (`HEAD`), and `--message` inspects a commit message file. They reject blocked private or generated paths (such as `projects/*` except `projects/README.md`, `.cad/`, `profiles/local/`, `out/`, and `.env*`), machine home paths, personal email addresses (relay/bot addresses like `users.noreply.github.com` are allowed), credential patterns, and optional local terms listed one per line in `.cad/blocked-terms.txt` (ignored by Git; lines starting with `#` are comments). GitHub's email-privacy settings protect commit author emails, and Gitleaks scans full Git history for secrets. Optional hooks run the staged check, commit-message check, and tracked-file check before push. The public CI workflow downloads a pinned, checksum-verified Gitleaks build. Checks on GitHub run after data has been sent. Always review locally before sending anything.

The application serves reviewed native ES browser modules and stylesheets from fixed paths (`workshop/app/app.js`, `workshop/app/viewer.js`, `workshop/app/zen.css`, and `workshop/app/js/**`). Every browser asset path is explicitly listed in `STATIC` (`workshop/app/__init__.py`) and verified by `tests/test_app.py` and `tests/test_studio_js_integrity.py` (`STATIC` coverage, relative ES imports/exports, shared helper references, and `node --check` when Node is available). Keep JavaScript source in the fleet fingerprint (`workshop/fleet.py` hashes `.js` recursively), keep the runtime zero-Node, avoid third-party bundles, external asset requests and generated files, and exercise UI changes with `cad app --demo` using only the temporary examples.

The [SolidCraft swing example](examples/assembly/swing.json) contains synthetic commands for a lever and stop. The [assembly check](docs/review.md#native-solidcraft-assemblies) uses this input to verify both clear travel and a deliberate collision. Keep generated inspection reports and native models out of Git (`out/` and CAD binary formats are blocked by `.gitignore` and `setup/privacy.py`).

Leave generated outputs, scans, archives and personal machine settings off Git. For extensions to the file policy, explain their purpose and add privacy tests. Keep optional desktop apps optional. Report operating system, relevant tests, design assumptions and outstanding physical verification in your pull request.

Contributions to this project are made under the [MIT License](LICENSE). Third-party applications, packages, referenced documentation, product names and trademarks remain subject to their own terms.

The built-in zero-dependency headless browser smoke test (`tests/test_studio_browser_smoke.py`) drives Chrome or Edge over the loopback Chrome DevTools Protocol (pure Python stdlib WebSocket client, no Playwright or Node required). It launches a loopback `--demo` Studio server, walks Home, Design, Zen stages 1–4, Settings, Engineering, Fleet, Benchmarks, and Shop Packet, and asserts zero uncaught JS exceptions, zero `console.error` logs, zero HTTP 4xx/5xx responses, zero error toasts, and valid canvas/panel bounds. `setup/test.py` runs it automatically when Chrome or Edge is installed and skips it otherwise.

For an optional Playwright headless browser check, install Playwright and its Chromium browser in a separate development environment. After normal CAD setup run `python integrations/app_check.py` with that development interpreter. Pass `--chromium PATH` for an existing compatible executable. The test starts a loopback server with temporary projects and synthetic stock, exercises saved revisions, jobs and reports, then stops the server.
