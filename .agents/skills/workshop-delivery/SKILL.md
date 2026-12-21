---
name: workshop-delivery
description: Compare parametric options, generate a private offline project index or verify and package a single checked CAD Workshop design.
---

# Compare and deliver

Read AGENTS.md and docs/studio.md. Work from the repository root using `./cad` or Windows `.\cad.cmd`. Confirm which projects and dimensions are in scope. Keep data local.

1. Run `cad revisions NAME` and `cad review NAME --json` to identify the current revision, assumptions and constraints. Rebuild a changed source only when it is in scope.
2. For options run `cad variants NAME KEY VALUE VALUE --json`. Identify rejected values, stock warnings and unchanged interfaces. Compare the drawings and quantitative tradeoffs. Keep the master unchanged unless an edit was requested. Recheck source identity before applying an edit.
3. For browsing use `cad dashboard NAME` or `cad view NAME`. For a portable local copy select explicit names and use `cad dashboard NAME --portable`, or run `cad view NAME --write` to generate a self-contained offline HTML shop packet (`index.html` plus unified `shop-packet.html`, omitting live rebuild tokens/endpoints). Open the written packet offline and match its build ID and linked schedules to the validation record. Refresh stale secondary outputs. For shop/catalog stills or motion handoffs, use Web Studio's offline Three.js **Studio render** (`1920×1080` PNG, folding-table WebM, or reproducible headless `.cad/venv/bin/python -Es -m workshop.app.studio_capture --out out/studio-eval`) rather than requiring Blender. For a moving assembly, replay the saved pose and a full swing in the interactive viewer. Include the assumed hardware envelope beside the packet.
4. For a design package run `cad validate NAME --json`, inspect the latest files and use `cad release NAME --json`. Verify with `cad verify-release PATH --sha256 DIGEST`. Report the revision, scope, file path, digest, findings and limitations. Verify an existing package instead of overwriting it.
5. Before backup or Git transfer, inspect selected source paths for symlinks, junctions and hard links. If a file is refused, verify its origin and scope before making an independent regular copy. Preserve the original and exclude unapproved files.
6. Keep archives, reports and screenshots private. A local release has no publishing, purchasing or machine-control permissions.
