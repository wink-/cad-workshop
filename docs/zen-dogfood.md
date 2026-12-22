# Zen Studio hands-off dogfood playbook

Repeatable end-to-end QA checklist for **Zen Visual Designer** in an in-app browser, designed to run unattended without triggering browser download permission prompts.

## Screenshot-first strategy (no download prompts)

Studio keeps client-side `data:` and `blob:` downloads (`PNG 1080p`, `Export PNG`, `Export WebM`, `Assembly HTML`) intact for interactive use because they render locally, stay offline, and leave no stray files on disk.

In sandboxed agent browsers, however, clicking `<a download>` buttons for `data:` or `blob:` URLs triggers a one-time approval prompt even in permissive modes (and active markup such as `text/html` downloads may be blocked outright). To run hands-off:

1. **Interactive UI & layout:** Verify every stage visually with `1280×800` viewport screenshots instead of clicking file-download buttons.
2. **Real `1920×1080` PNG & `1280×720` WebM artifacts:** Verify them separately with Studio's deterministic headless capture script (outputs stay under ignored `out/`):

```sh
# macOS / Linux
.cad/venv/bin/python -Es -m workshop.app.studio_capture --out out/studio-eval
```

```powershell
# Windows PowerShell
.\.cad\venv\Scripts\python.exe -Es -m workshop.app.studio_capture --out out/studio-eval
```

3. **Optional in-page render check:** Inside the Motion dialog, call `await window.__cadStudioCapture.renderStill({ width: 1920, height: 1080, mime: "image/png" })` in JS to verify Studio PBR rendering and timings without invoking `<a download>`.

## Session setup & isolation

- **Browser selection (prefer in-app browser):** If the agent environment provides a built-in / in-app browser (or browser subagent), use it by default: start Studio with `--no-open` so it does not launch the user's external desktop browser, open the local `127.0.0.1` session link inside the in-app browser, and reuse that tab across phases. Fall back to headless `studio_capture.py` or an external browser only when no in-app browser is available, and never substitute `curl` or shell probes for visual UI inspection.
- **Default (offline, disposable):** Run `./cad start --demo --no-open` (or `.\cad.cmd start --demo --no-open` on Windows) so personal projects are never touched.
- **Personal mode (Photoreal & online Vision):** Run `./cad start --no-open` (never replace an already-running user Studio server without permission). Use **New concept** for Stage 1 trials, and promote only to a clearly named disposable project (for example, `dogfood-zen-totes-YYYYMMDD`). Do not modify existing personal projects.
- **Privacy:** Keep the printed `http://127.0.0.1:<PORT>/#...` session link, API keys, and personal workspace paths out of logs, reports, and Git.
- **Audit rules:** Record all console errors (especially CSP `style-src 'self'` violations), WebGL/Three.js warnings, failed HTTP requests (`4xx`/`5xx` or reset/aborted), and any external (non-`127.0.0.1`) network requests.
- **Teardown:** Stop the server cleanly with `./cad stop --json` (or `.\cad.cmd stop --json`) when finished.

## 6-phase browser checklist (`1280×800`)

### Phase 1 — Stage 1 Conversational Design (`Design`)
1. Confirm landing on **1. Design** with `0` console errors and `0` external requests.
2. Note the default `#zenEnginePill` engine, then switch to `Offline` (under **New concept**) for deterministic geometry checks.
3. Submit sequentially:
   - `"shelves for 27-gallon black totes with yellow lids"`
   - `"make it 4 wide and 2 tall"`
   - `"paint it blue"`
4. Check `#zenPillDims` displays clean inch dimensions (no `~` approximation), `#zenConceptStrip` reaches `3 saved`, and **Undo → Redo** reverts and restores the finish cleanly.
5. **Screenshot:** Stage 1 blue `4×2` tote shelves.

### Phase 2 — Three.js PBR Studio Render (no download click)
1. Confirm `#zenRenderTech` (**Technical**) is `aria-pressed="true"` by default and `Hero` + `PNG 1080p` are hidden.
2. Click `#zenRenderStudio` (**Studio**); verify WebGL 2 PBR renders grounded shadows/materials and reveals `Hero` + `PNG 1080p`.
3. Cycle `Hero → Iso → Front → Top → Reset` and toggle `Technical ↔ Studio` twice (confirm no blank canvas or WebGL errors).
4. **Screenshot:** Stage 1 **Studio** mode (`Hero` angle). Skip clicking `PNG 1080p` during hands-off runs; verify real PNG output via `studio_capture.py`.

### Phase 2b — Photoreal & `Build 3D from this` *(personal mode only)*
1. Confirm `#zenRenderRealisticBtn` is enabled (showing the configured image provider/model in `title`).
2. Click **Render realistic**, verify `.zenPhotorealImg` loads (`naturalWidth > 0`), and capture a **screenshot**.
3. Submit `"add warm garage workshop lighting and concrete floor"`, verify the updated render and new concept history card, and capture a **screenshot**.
4. Click **Build 3D from this** (`#zenBuild3dBtn`); verify `#zenConfirmDims` (`Confirm dimensions`) appears.
5. **Regression guard:** Click back to the 3rd concept card (`4×2` blue `3D Studio`) and confirm `#zenConfirmDims` and its review badge **disappear completely**.
6. **Screenshot:** Stage 1 with 3rd card active and no stale `Confirm dimensions` strip.

### Phase 3 — Universal Visual Intake
1. Switch to **New concept** on **1. Design** and attach a simple dimensioned front-elevation sketch PNG (for example, `36 in × 24 in`, `3` shelves).
2. Open **Calibrate scale**, pick two points spanning the outer width, enter `36` (`in`), and save calibration.
3. Click **Build**; verify grounded 3D geometry renders (`36 × 16 × 24 in`) and `Overall width` shows a green **Measured** badge.
4. Toggle **Show original reference**, edit `Overall depth` (`16 → 18 in`), click **Apply dims**, then **Undo** back to `16 in`.
5. **Screenshot:** Intake preview with **Measured** badge.

### Phase 4 — Promote → `Form · Fit · Function`
1. From the `4×2` blue `3D Studio` card (with **`in`** active), enter a disposable name in `Project name (optional)` and click **Form · Fit · Function →**.
2. Verify **Verified** badge and all three **Pass** cards (**Form**, **Fit**, **Function**).
3. Test **Props** toggle, two-part **Measure** (in Technical mode), **Cutaway** (`X`/`Y`/`Z`/`Off`), and **Explode** (`50%` → `0%`).
4. **Regression guards:**
   - Click `#zenFffRenderStudio` (**Studio**); verify PBR renders, `Hero` + `PNG 1080p` appear, and **Measure** disables cleanly. (Verify **Hardware** toggle appears when `baseMeshes` contains `role === "hardware"` solids.)
   - Click **Sage Green** finish swatch (`[data-finish-id="sage-green"]`); verify HTTP `200 OK` (zero `Failed to fetch` / connection resets), toast `"Finish updated to Sage Green."`, **Form** card updates to `sage-green`, and Studio 3D re-renders cleanly.
5. **Screenshot:** Stage 2 **Studio** mode in **Sage Green**.

### Phase 5 — `Instructions` → `Build` → Navigation Round-Trips
1. Open **3. Instructions**, wait `2 s`, and verify:
   - **Regression guard:** **0** CSP `style-src 'self'` console errors.
   - **What You Need**, **Orthographic Overview** SVG (crisp typography and inch dimensions), and numbered steps with **Verify check** callouts render cleanly.
2. **Screenshot:** **3. Instructions** scrolled to the orthographic SVG.
3. Open **4. Build** (Shop Packet); verify **Current** status (not falsely **Review**), `in`/`mm` toggle (zero `~`), and shop checklist toggles.
4. Verify round-trips:
   - Click **Edit dimensions** → stays in Zen (`stage=design`).
   - Return to **4. Build**, click **Cut plan & nesting** → opens **Advanced Studio** with unclipped **Back to Zen** button in the header.
   - Open **Advanced Studio → Design** and confirm the Parameters panel header reads **`Source values · in`** (not `mm`). Capture a **screenshot**.
   - Click **Back to Zen** → returns cleanly to Zen Designer.

### Phase 6 — Motion & Live Drafts (`Folding planer table`)
1. Open **Motion & live drafts** (`#zenMotion`) → **New draft**.
2. **Regression guard:** Leave `Draft name` blank and click **Create draft**; verify `#zmNotice` shows `"Enter a draft name."` with **0** network requests sent.
3. Create a disposable draft (for example, `dogfood-planer-YYYYMMDD`) from **Folding planer table** and click **Studio render** (`#zmStudio`).
4. **Regression guards (measure bounding rects at `1280×800`):**
   - `Hero`, `Iso`, `Side`, and `Top` share one horizontal row (identical `y`).
   - `#zmSpeed` stays compact (`< 100 px`), `#zmTime` has generous width (`> 200 px`), and `#zmTime` does not overlap the `Table` button.
5. **Screenshot:** Motion dialog in **Studio render** showing top camera row and bottom playback bar.
6. Scrub slider (`250 → 500`), verify **Play / Pause** at `1×` and `2×`, run **Study → Check travel** (`Travel clear`, `901` positions), run **Build → Prepare CAD** (`STEP · start/middle/end` pass), do **not** click save, and close the dialog cleanly. Skip clicking `Export PNG` / `Export WebM`; verify those artifacts via `studio_capture.py`.

## Extended checks

### Extended Check A — Multi-domain Stage 1 text chat & live AI cancellation
Run in personal mode (for live AI engines such as `Codex` or `Gemini`) plus an `Offline` spot-check, switching back to **New concept** before each prompt and keeping **0** download clicks:
1. **Live streaming & Stop cancellation:** Submit a long follow-up edit, click **Stop** (`#zenStopBtn`) while streaming, and confirm it cancels cleanly (`Stopped.`) without locking the composer.
2. **Mechanical Part (`part`):** `"Design an M6 steel mounting plate 100mm wide by 60mm tall and 6mm thick with 4 corner holes"` → verify **Mechanical Part** badge (no wood refusal, no wood finish chip), promote to a disposable name, confirm Stage 2 shows **0** wood swatches, Stage 3 has **0** CSP errors, and Stage 4 Shop Packet renders cleanly.
3. **Custom 3D (`custom`):** `"Custom 3D electronics enclosure box 120mm wide by 80mm deep by 45mm tall with 3mm walls"` → verify **Custom 3D** badge and hollow tray geometry, promote, and verify Stages 2–4 (**0** wood swatches, **0** CSP errors).
4. **Floor Plan (`plan`):** `"Draft a 14 ft by 12 ft workshop studio floor plan with one 36 inch entry door and two windows"` → verify **Floor Plan** badge and extruded 3D shell (walls, floor slab, open door leaf, translucent windows — not a birch plywood box) in Stage 1 **and** after promoting in Stage 2 (**Technical**, **Studio** `Hero`, and **Studio** `Top`, not an empty floor shadow), then verify Stage 3 architectural SVG (`D1`, `W1`, `W2`, **0** CSP errors) and Stage 4 Shop Packet.
5. **Offline spot-check:** Switch `#zenEnginePill` to **Offline** on **New concept** and re-submit the M6 plate prompt; verify HTTP `200 OK` (not a wood-bounds `400`).

### Extended Check B — Conflict-path Motion & Advanced Studio engineering loop
1. **Conflict-path Motion:** In a disposable **Folding planer table** draft, raise `Tool Height` from `16` to `22`, click **Update preview**, and run **Study → Check travel**. Confirm `1 conflict interval` (`deck3 / planer · interference`), click the interval to jump inside the overlap window, and verify red conflict highlighting renders in both **Technical** and **Studio render** modes. Close without saving.
2. **Advanced Studio loop (`--demo` `mounting-plate`):**
   - Record a requirement (`metric.width_mm = 88`), run **Find correction** → **Calculate preview** (`1 / 1 requirements met`), reset, edit `Width mm` (`80 → 88`), save revision, and spot-check **Studio render**.
   - Open **History**, compare Revision 2 vs 3, and click **Restore as new** on Revision 2 → verify the HTTP `400` requirement guard surfaces visibly in `#restoreError` (and toast) rather than failing silently.
   - Open **Drawings** (verify `Review.svg` zoom controls), **Engineering** (run structural screening + verify assumptions), and **Manufacturing** (prepare & verify an FDM package, then confirm **Recent manufacturing jobs** renders clickable `package.zip` buttons rather than escaped `<button>` HTML — do **not** click the download button during hands-off runs).

## Reporting rubric

Summarize the run with:
- **Pass / Fail matrix** covering Phases 1–6 and headless `studio_capture.py` outputs.
- **Triaged findings:** `P0` (crash/data loss), `P1` (broken workflow/network failure), `P2` (CSP/layout/unit/regression bug), and **Polish** (minor spacing/copy notes).
- **Console & network audit:** total console errors, CSP violations, HTTP `4xx`/`5xx`/aborted calls, and external request count (`0` expected for offline/local Studio assets).
- **Side effects:** list any disposable personal project created and confirm the server was stopped cleanly.
