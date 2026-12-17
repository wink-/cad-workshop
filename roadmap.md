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

## Step 2 · Planned: Safe Self-Host Mode (Mac mini / VPS Ready)

Keep `127.0.0.1` loopback as the zero-config default for `./cad start`, and add an explicit opt-in `--serve` mode (`cad start --serve --bind 0.0.0.0 --port 8080 --public-origin https://cad.example.com`) for LAN, Tailscale, or reverse-proxy hosting:

1. **Single-Owner Authentication & Sessions**:
   - Persistent salted passphrase login (`cad auth set-passphrase`) issuing `HttpOnly; SameSite=Lax; Secure` session cookies instead of ephemeral URL-fragment secrets.
   - Optional trusted reverse-proxy / Tailscale identity header mode when bound behind Caddy, Nginx, Cloudflare Tunnel, or `tailscale serve`.
2. **Reverse-Proxy-Aware Security Boundaries**:
   - Explicit `--public-origin` / `--trusted-proxy` allowlist for `Host` and `Origin` validation while keeping strict `Content-Security-Policy` headers intact.
3. **Multi-Device Coordination & Write Safety**:
   - Per-project write locks and server-sent events (SSE) so editing on a desktop updates a read-only shop tablet view in real time without conflicting writes.
4. **Headless Credential Storage**:
   - Encrypted local key vault / environment-variable fallback for BYO AI API keys on headless Linux VPS or Docker hosts where OS Keychain / Credential Manager is unavailable.

---

## Step 3 · Planned: One-Command Deployment (Docker & Native Station Services)

Package self-hosting so a user can deploy on either a VPS or an always-on Mac mini in one command:

1. **Containerized Deployment (VPS / Home Server)**:
   - Multi-arch `Dockerfile` (`linux/amd64` and `linux/arm64`) plus `docker-compose.yml` mounting a single persistent `/workspace` volume (`projects/`, `.cad/catalog.sqlite3`, `.cad/arsenal.sqlite3`, `.cad/auth/`).
   - Ready-to-use reverse-proxy examples for Caddy (automatic HTTPS) and Tailscale Serve (zero public ports).
2. **Native Station Service (`cad service install`)**:
   - Generate and register a macOS `launchd` plist (ideal for an Apple Silicon Mac mini) or Linux `systemd --user` unit so Studio runs natively on boot with direct access to local FreeCAD, Blender GPU rendering, PrusaSlicer, KiCad, and Local Ollama.

---

## Step 4 · Fast Interactive Previews (4A Completed) & Optional Cloud Backup / Sync (4B Planned)

1. **Step 4A · Completed — Fast Interactive Preview Path (`workshop/app/cache.py`, `workshop/app/preview.py`)**:
   - Separated live parameter previews (geometry-only builds across `part`, `cabinet`, `wood`, `custom`, `building`, and `plan`, skipping PDF/DXF/STEP exports and reusing a thread-safe content-addressed sub-part/revision cache in `.cad/cache/` + pure-Python analytical box meshes) from full deterministic builds (`STEP`, `DXF`, `PDF`, `IFC4`, cut plans) and hash verification on **Save revision** / `cad build`.
2. **Step 4B · Planned — Opt-In Cloud Sync & Backup (`cad sync`)**:
   - Keep local SQLite (`catalog.sqlite3`, `arsenal.sqlite3`) and `design.toml` files authoritative on disk so the app always works 100% offline.
   - Add an optional HTTPS sync/backup adapter (for example, a free-tier Supabase Postgres + RLS + Storage project) limited to portable workspace data:
     - `projects` & `design.toml` / `intent.json` revisions,
     - `catalog` inventory, lots, and quotes,
     - `arsenal` verified hardware/tool measurements,
     - selected published `.glb` + `review.svg` shop packets (staying well within free-tier storage caps, with graceful handling of inactivity pauses).
   - Keep station-specific databases (`capabilities.sqlite3`, `jobs.sqlite3`, `cloud_jobs.sqlite3`, `reviews.sqlite3`) strictly local per machine.
