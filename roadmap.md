# CAD Workshop Roadmap

## Architecture Principle

CAD Workshop is **local-first, deterministic, and zero-Node for end users**:
- One Python runtime (`.cad/venv`) builds every project from a single editable `design.toml` (or native CAD master) into hash-checked exports (`STEP`, `3MF`, `STL`, `GLB`, `DXF`, `IFC4`, scaled `PDF`).
- The browser UI runs on native Web Standards (ES Modules, WebGL, HTML `<dialog>`, CSS Container Queries) served directly by Python—no Node.js, npm, or frontend build step required to run `./cad start` (`.\cad.cmd start` on Windows).
- The exact same stack is designed to run on a personal desktop (`127.0.0.1`), a dedicated home server (such as a Mac mini over Tailscale/LAN), or a self-hosted VPS.

---

## Step 1 · Completed: Unified WebGL 3D Viewer, Modular UI & Integrated Shop Packet

- **Shared WebGL 3D Viewport**: Replace the CPU pixel-loop rasterizer in `workshop/app/viewer.js` with a zero-dependency WebGL 1.0 renderer (with automatic 2D CPU fallback), supporting GPU color-buffer part picking, cutaway section planes, explode spread, keep-out & hardware toggles, and 3D click-to-measure gap/center-to-center rulers—shared cleanly across Web Studio and MCP Apps (`workshop/review/mcp_ui.py`).
- **Modular Zero-Node Studio UI**: Split `workshop/app/app.js` into native ES modules under `workshop/app/js/` with `AbortController` request cancellation, revision-keyed caching, sortable/filterable tables, and responsive container/tablet layouts (`modern-web-guidance`).
- **Integrated Shop Packet**: Surface `cad view` (`workshop/packet.py`) directly inside Web Studio as a **Shop Packet** view (`review.svg`, cut list, panel schedules, hardware callouts, Imperial `1/16"` / Metric toggle, and persistent checklists) while preserving standalone `cad view` and `--write` exports.

---

## Step 2 · Completed: Safe Self-Host Mode (Mac mini / VPS Ready)

Loopback `127.0.0.1` remains the zero-config default for `./cad start`, alongside explicit opt-in `--serve` mode (`./cad start --serve --bind 0.0.0.0 --port 8765 --public-origin https://cad.example.com`):

1. **Single-Owner Authentication & Sessions (`workshop/app/auth.py`)**:
   - Persistent salted scrypt passphrase login (`./cad auth set-passphrase | status | clear`) issuing `HttpOnly; SameSite=Lax` (plus `Secure` on HTTPS) session cookies and `/login`, `/auth/status`, `/auth/login`, and `/auth/logout` endpoints.
   - Optional trusted reverse-proxy / Tailscale identity header authentication (`--trusted-proxy` IP/CIDR allowlist + `--auth-header`, defaulting to `Tailscale-User-Login`).
2. **Reverse-Proxy-Aware Security Boundaries (`workshop/app/__init__.py`)**:
   - Explicit `--public-origin` and `--trusted-proxy` allowlists for `Host`, `Origin`, and `X-Forwarded-Host` / `X-Forwarded-Proto` validation while keeping strict `Content-Security-Policy` headers intact.
3. **Multi-Device Coordination & Write Safety**:
   - Per-project write locks (`auth.ProjectLocks`) and authenticated SSE `GET /events` (`auth.EventHub`) so edits on one device update connected read-only views live without conflicting writes.
4. **Headless Credential Storage (`workshop/intelligence/vault.py`)**:
   - Desktop OS keychain stays fail-closed by default, with strictly opt-in headless fallback via `CAD_VAULT_PASSPHRASE` (encrypted `.cad/vault.enc.json` at mode `0600`) and `CAD_ALLOW_ENV_KEYS=1`.

---

## Step 3 · Completed: One-Command Deployment (Docker & Native Station Services)

1. **Containerized Deployment (VPS / Home Server)**:
   - Added [`Dockerfile`](Dockerfile), [`docker-compose.yml`](docker-compose.yml), [`deploy/Caddyfile.example`](deploy/Caddyfile.example), and [`deploy/README.md`](deploy/README.md) mounting persistent workspace storage (`CAD_WORKSPACE=/data`, mode `8765`), automatic HTTPS Caddy / Tailscale Serve configuration, and volume backups.
2. **Native Station Service (`workshop/service.py`)**:
   - Added `./cad service install | status | uninstall` generating user-level macOS `launchd` LaunchAgent (`com.cadworkshop.server.plist`) and Linux `systemd --user` (`cad-workshop.service`) definitions with `--bind`, `--port`, `--public-origin`, `--trusted-proxy`, `--auth-header`, and `--dry-run`.

---

## Step 4 · Completed: Fast Interactive Previews (4A) & Opt-In Cloud Backup / Sync (4B)

1. **Step 4A · Completed — Fast Interactive Preview Path (`workshop/app/cache.py`, `workshop/app/preview.py`)**:
   - Separated live parameter previews (geometry-only builds across `part`, `cabinet`, `wood`, `custom`, `building`, and `plan`, skipping PDF/DXF/STEP exports and reusing a thread-safe content-addressed sub-part/revision cache in `.cad/cache/` + pure-Python analytical box meshes) from full deterministic builds (`STEP`, `DXF`, `PDF`, `IFC4`, cut plans) and hash verification on **Save revision** / `cad build`.
2. **Step 4B · Completed — Opt-In Cloud Sync & Backup (`workshop/cloud_sync.py`, `deploy/supabase-schema.sql`)**:
   - Added `./cad cloud-sync status | init | push | pull | logout` with zero external dependencies and zero network calls unless initialized.
   - [`deploy/supabase-schema.sql`](deploy/supabase-schema.sql) defines Supabase Postgres tables (`cad_projects`, `cad_catalog_events`, `cad_arsenal_items`, `cad_packets`) with strict `auth.uid() = user_id` RLS and a private `cad-packets` Storage bucket.
   - Restricts sync strictly to portable workspace data (`design.toml` / `src/*.toml`, catalog events, arsenal items, and SHA-256 deduplicated `.glb` + `review.svg` packets), uses 3-way conflict detection (`--resolve local|remote`), handles free-tier auto-pause (`540`/`503`) cleanly, and keeps machine databases, passphrases, and AI keys strictly local.

---

## Step 5 · Completed: Zen Visual Designer & 4-Stage Workflow

1. **Wood `[appearance]` & 3D Tote Props (`workshop/wood/appearance.py`, `workshop/wood/hardware_meshes.py`, `workshop/app/viewer.js`)**:
   - Added `[appearance]` paint/finish presets and solid-shaded black/yellow 3D tote prop silhouettes (`27-gal`, `17-gal`, `12-gal`) inside `[[keepouts]]` bounds, propagated identically through `_preview_wood()`, `projects.mesh()`, and `viewer_meshes()`, plus Zen studio shading and `snapshot()` support in `viewer.js`.
2. **Designer Backend & Guide API (`workshop/intelligence/designer.py`, `workshop/app/__init__.py`)**:
   - Added `POST /api` `op = "designer"` (`status`, `prompt`, `promote`, `fff`, `instructions`) translating natural-language storage/finish prompts into clash-free `design.toml` builds, optional personal-session photoreal renders/edits (`gemini-nano-banana-3`, `gpt-image-2.6-flare`), 3-pillar Form/Fit/Function checks, and concise Build Guides.
3. **Zen 4-Stage UI & Studio Polish (`workshop/app/js/views/zen.js`, `workshop/app/app.js`, `workshop/app/js/views/packet.js`, `workshop/app/style.css`)**:
   - Built the minimalist `1. Design → 2. Form · Fit · Function → 3. Instructions → 4. Build` workflow with an **Advanced Studio** toggle, CSP-clean `review.svg` `<img>` rendering, and optical alignment fixes across `#bar`.

---

## Step 6 · Completed: Flexible AI agents in Studio

1. **Pure-Python Subscription Engines (`workshop/intelligence/acp.py`, `workshop/intelligence/codex_engine.py`, `workshop/intelligence/engines.py`)**:
   - Added zero-Node stdio adapters for **OpenCode ACP** (`opencode acp`) and native **Codex** (`codex app-server --listen stdio://`), passive CLI discovery (`discover_engines`), on-demand model probing (`probe_engine_models`), bounded `TurnManager` streaming/cancellation, empty-temp-dir sandboxing with strict refusal of reverse tool/permission requests, and Windows/POSIX process-tree cleanup (`terminate_process_tree`).
2. **Zen Designer & Advanced Studio Backend Wiring (`workshop/intelligence/agent.py`, `workshop/intelligence/designer.py`, `workshop/app/__init__.py`)**:
   - Wired subscription engines into both **Advanced Studio** (`op = "agent"` `options`, `models`, `prepare`, `start`, `events`, `interrupt` + `run_subscription`) and **Zen Visual Designer** (`op = "designer"` `status`, `prompt`, `start_prompt`, `events`, `interrupt` + `interpret_with_engine`) with non-blocking turn control outside `session.lock`, strict JSON output gating (`parse_reply` / `normalize_spec`), and `--demo` session isolation.
3. **Unified Studio Engine Controls (`workshop/app/js/views/engineering.js`, `workshop/app/js/agent.js`, `workshop/app/js/views/zen.js`, `workshop/app/js/ui.js`)**:
   - Surfaced **Subscription AI Engines** in **Settings → Subscriptions** with model probing and saved defaults, engine selection + live streaming + **Stop** controls in both Advanced Studio and Zen Designer, and full verification in `tests/test_studio_engines.py` and `tests/test_subscription_integration.py`.
4. **Model Roles, Server Lifecycle & Zen QA Polish (`workshop/app/lifecycle.py`, `workshop/wood/`, `workshop/app/js/`)**:
   - Added per-role model routing in **Settings → Model roles** (`design_chat`, `studio_cad`, `design_image`, `design_vision`), workspace-scoped `./cad stop` / `./cad restart` / `./cad start --restart -d` server lifecycle commands, updated photoreal models (`gemini-nano-banana-3`, `gpt-image-2.6-flare`), oversized back-panel splitting (`cases.py`) & two-tone wood `review.svg` finishes (`frame.py`, `appearance.py`, `sheet.py`), and project-scoped Zen drafts with Photoreal Undo/Redo.

See the [Studio agent implementation plan](docs/studio-agent-plan.md) for architecture, sandbox boundaries, output gating, and rollback details.

---

## Step 7 · Completed: Universal Visual Intake (Drop Anything → Build)

1. **Multimodal Intake Engine & Multi-Domain Promotion (`workshop/intelligence/intake.py`, `workshop/intelligence/designer.py`, `workshop/app/__init__.py`)**:
   - Added `POST /api/intake` (supporting 18 MB JSON / 12 MiB raw `PNG`, `JPG`, `WebP`, `SVG`, and `PDF` uploads under the same loopback `Bearer` and `--serve` CSRF/session boundaries) with `op = "designer"` actions `intake`, `build_from_photoreal`, and `apply_dimensions`.
   - Extracts PDF pages/text (`pypdf` / `pypdfium2`) and `capture.dimensions.labels()` callouts, computes `mm_per_px` from 2-point scale calibration, routes through `design_vision` (`Offline capture`, `Codex`, `OpenCode`, `Google Gemini`, `OpenAI`, `Anthropic`, or local `Ollama` with `--demo` remote blocking), separates `measured` vs. `estimated` provenance, and supports preview/promote/FFF/instructions across `wood`, `part`, `custom`, `profile`, and `plan`.
2. **Zen Visual Intake UI & Model Role Polish (`workshop/app/js/views/zen.js`, `workshop/app/js/views/engineering.js`, `workshop/app/style.css`, `docs/app.md`, `README.md`)**:
   - Added drag-and-drop, paperclip **Attach**, and `Ctrl+V` clipboard paste staging (`#zenIntakeBar`) with **Standard 3D CAD** vs. **Photoreal First** start modes, **Domain** selector, 2-point `<dialog>` scale calibration, toggleable **Show original reference** card, inline **Confirm dimensions** (`Measured` / `Estimated` provenance + live **Apply dims**), **Build 3D from this** from Photoreal mode, live `designer.default_start_mode` SSE updates, and clean multi-domain Stage 2/3 flows.

---

## Step 8 · Completed: Codebase Streamlining, Module Decomposition & End-to-End Verification

1. **Shared Infrastructure & Fast Startup (`workshop/_stateio.py`, `workshop/__main__.py`, `setup/privacy.py`, `workshop/intelligence/engines.py`)**:
   - Consolidated atomic state I/O in `workshop/_stateio.py`, switched `workshop/__main__.py` to lazy subcommand dispatch so `cad --help` starts immediately, batched `setup/privacy.py` full-history scans via `git cat-file --batch` and `git log --raw`, and fixed the `TurnManager.close_all()` shutdown race.
2. **Modular Decomposition Behind Compatibility Facades**:
   - Split Studio HTTP handlers into `workshop/app/routes/` and decomposed Zen Designer into focused ES modules (`workshop/app/js/views/zen-{state,design,intake,fff,instructions,motion,settings}.js` plus `workshop/app/zen.css`).
   - Extracted shared provider helpers (`workshop/intelligence/_providers.py`) and split backend monoliths behind compatibility facades: `workshop/vet.py` + `workshop/_vet_plugin.py`, `workshop/cloud_gpu.py` + `workshop/_cloud_gpu_{templates,studio,sim}.py`, and `workshop/cloud_sync.py` + `workshop/_cloud_sync_{keychain,client,local}.py`.
3. **Automated Verification & Parallelized Test Runner (`tests/test_studio_js_integrity.py`, `tests/test_studio_browser_smoke.py`, `setup/test.py`)**:
   - Added `tests/test_studio_js_integrity.py` to enforce `STATIC`/`FIXED` allowlist parity, relative ES imports/exports, shared helper references, and `node --check` syntax checks when Node is available.
   - Added the zero-dependency headless Chrome/Edge CDP smoke test (`tests/test_studio_browser_smoke.py`) covering Home, Design, Zen stages 1–4, Settings, Engineering, Fleet, Benchmarks, and Shop Packet with zero console, HTTP, or toast errors.
   - Parallelized slow suites in `tests/test_project_transfer.py` and `tests/test_fleet.py` to keep full-suite runs fast.

---

## Step 9 · Completed: Agent-Guided New-Computer Setup (`cad setup`)

1. **Hardware- & Goal-Aware Onboarding Planner (`workshop/onboarding.py`, `workshop/__main__.py`)**:
   - Added lazy `./cad setup` (`--json`, `--goal`, `--profile`, `--apply`, `--countdown`, `--yes`, `--skip-apps`, `--skip-workspace`, `--units`) checking `setup/uv.csv` platform support, OS package managers (`winget`, `brew`, `apt-get` + `sudo`), Linux headless mode, RAM, free disk, GPU/VRAM / Apple Silicon headroom, installed tools, and detected agent CLIs (`agy`, `claude`, `codex`).
   - Excludes `workstation` from default auto-recommendations so Codex CLI is not forced onto users of other agents (explicit `--profile workstation` still works), recommends user-local `bim` (FreeCAD 26.3), and promotes `print`, `draft`, and `electronics` via `--goal`. (`render` / Blender was later excluded from default auto-recommendations and demoted to opt-in in Step 10.)
2. **Non-Interactive Native Installs & 30-Second Cancel Countdown (`workshop/apps.py`, `workshop/onboarding.py`)**:
   - Added `--accept-source-agreements --accept-package-agreements` to Windows `winget install` and `-y` to Linux `sudo apt-get install`.
   - `./cad setup --apply` initializes a personal workspace when in `local` mode, previews optional desktop installs, gives the user a 30-second interruptible auto-continue countdown (`n`/`Ctrl+C` to cancel, `Enter` to continue now), and redirects preview text to `stderr` when `--json` is set.
3. **Canonical `main`-Branch Onboarding Docs & Tests (`README.md`, `AGENTS.md`, `.agents/skills/workshop-start/SKILL.md`, `docs/deployment.md`, `docs/plugins.md`, `tests/test_onboarding.py`)**:
   - Aligned fresh-install guidance on `main` across the README, agent rules, start skill, deployment guide, and plugin guide, with full unit coverage in `tests/test_onboarding.py`.

---

## Step 10 · Completed: Offline Three.js Studio Render & Blender Demotion

1. **Vendored Offline Three.js `0.174.0` Renderer (`workshop/app/vendor/`, `workshop/app/js/studio-materials.js`, `workshop/app/js/studio-render.js`)**:
   - Added a pinned, MIT-licensed ES-module subset of Three.js `0.174.0` (`three.core.min.js`, `three.module.min.js`, `OrbitControls.js`, `RoomEnvironment.js`, `VENDOR.md` with SHA-256 checksums) served locally under `script-src 'self'` with zero CDN, zero Node.js build step, and zero runtime network access.
   - Integrated a **Technical / Studio render** toggle alongside the WebGL 1.0 technical viewport in `design.js`, `zen-design.js`, and `motion.js` without removing or degrading picking, cutaway, explode, or click-to-measure.
2. **Woodworking & CAD Presentation Quality**:
   - Maps design finishes and geometry roles to procedural grain-aligned wood textures, matte/satin/gloss paint, metallic hardware, rubber wheels, and translucent keep-outs/glazing over procedural `RoomEnvironment` IBL lighting, soft shadows, a grounded shadow catcher, `AgXToneMapping`, **Hero** camera preset, and deterministic `1920×1080` PNG export.
3. **Folding-Table Motion & Deterministic Capture (`workshop/app/js/views/motion.js`, `workshop/app/studio_capture.py`, `tests/test_studio_render.py`)**:
   - Added `0.5×`/`1×`/`2×` fixed-step (`1/60 s`) playback with authoritative clash highlighting, local browser WebM export (`MediaRecorder`), and a loopback-only headless Chrome/Edge CDP capture helper (`.cad/venv/bin/python -Es -m workshop.app.studio_capture --out out/studio-eval`).
4. **Blender Demoted to Optional Plugin (`workshop/onboarding.py`, `workshop/capabilities/adapt.py`, `workshop/app/js/shared.js`, `workshop/review/server.py`, `tests/test_onboarding.py`, `tests/test_capabilities_adapt.py`)**:
   - Removed `render` (Blender) from default `cad setup` recommendations and marked the `rendering` workflow `ready` via built-in Three.js Studio render on every station.
   - Kept explicit `./cad setup --profile render`, `./cad apps render --install`, `cad lab studio`, and GPU/hardware probes intact for opt-in path-traced Cycles hero renders.
