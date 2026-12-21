---
trigger: model_decision
globs: ".gitignore,.githooks/**,setup/privacy.py,projects/**,profiles/**,docs/**"
description: Enforce workspace separation, Git publication privacy, credential handling, and generated-output boundaries in CAD Workshop.
---

# Privacy & Git Boundary Rules

- Keep private projects (`projects/`), local printer profiles (`profiles/local/`), personal ledgers (`.cad/catalog.sqlite3`), backups, and scans inside the active personal workspace (`./cad workspace show`).
- Never commit or echo personal email addresses, credentials, API keys, symlinks, binary nulls, or local machine paths in tracked files, tests, logs, or commit metadata.
- Use GitHub no-reply commit identities and verify staged and tracked files (plus optional local `.cad/blocked-terms.txt`) with `.cad/venv/bin/python -I setup/privacy.py --staged` and `.cad/venv/bin/python -I setup/privacy.py`.
- Never ask for secrets in chat or write API keys into project files; direct operators to Web Studio **System → API keys** or `cad ai keys set PROVIDER`.
- Never patch files inside `out/` directly; edit `design.toml` or `src/*.toml` and rebuild cleanly, and never upload designs or dispatch machine jobs without explicit user authorization.
