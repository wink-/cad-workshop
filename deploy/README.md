# Self-Hosting & Deployment Guide

CAD Workshop runs in local loopback mode by default (`./cad start`). When you want access from another device on your tailnet or LAN, opt in explicitly with `--serve`, configure authentication first, and terminate TLS in front of the server.

## 1. Authentication Setup (Required for `--serve`)

Before starting `--serve`, configure either a passphrase or a trusted reverse-proxy identity header:

```sh
./cad auth set-passphrase
./cad auth status
```

- Passphrases are stored as salted `scrypt` hashes in `$CAD_WORKSPACE/.cad/auth/passphrase.json` (`0600`).
- `--serve` refuses to start unless a passphrase is set or `--trusted-proxy` is configured.
- To clear a passphrase later, run `./cad auth clear`.

## 2. Headless API Key Vault

Desktop stations store AI provider keys in the OS credential manager. On headless Linux servers or inside containers, set `CAD_VAULT_PASSPHRASE` to unlock an encrypted file vault at `$CAD_WORKSPACE/.cad/vault.enc.json` (`0600`):

```sh
export CAD_VAULT_PASSPHRASE="replace-with-strong-passphrase"
./cad ai keys set gemini
./cad ai keys list
```

If you prefer environment variables (`GEMINI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`) on a dedicated headless host, opt in explicitly with `CAD_ALLOW_ENV_KEYS=1`.

## 3. Docker & Docker Compose

The included `Dockerfile` uses `python:3.12-slim` with the locked dependencies from `uv.lock`, runs as non-root user `cad`, stores workspace data in `/data` (`CAD_WORKSPACE=/data`), and exposes port `8765`.

1. Prepare the persistent data directory and initialize a workspace + passphrase:

   ```sh
   mkdir -p ./data
   docker compose run --rm cad-workshop cad workspace init /data
   docker compose run --rm -it cad-workshop cad auth set-passphrase
   ```

2. Start the server (bound to `127.0.0.1:8765` by default in `docker-compose.yml`):

   ```sh
   docker compose up -d --build
   docker compose ps
   ```

3. Check container health and logs:

   ```sh
   curl -fsS http://127.0.0.1:8765/auth/status
   docker compose logs -f cad-workshop
   ```

> **Note for Apple Silicon / ARM64 hosts:** Upstream `cadquery-ocp==7.8.1.1.post1` publishes prebuilt Linux wheels for `x86_64` (`linux/amd64`). On ARM64 Docker hosts, pass `--platform linux/amd64` when building or running until upstream `aarch64` wheels are published.

## 4. Reverse Proxy Setup

### Option A: Caddy (Automatic HTTPS)

1. Copy [Caddyfile.example](Caddyfile.example) and replace `cad.example.com` with your hostname.
2. Notice `/events` uses `flush_interval -1` so Server-Sent Events (SSE) reach browsers immediately without buffering, and `X-Forwarded-Proto` / `X-Forwarded-Host` are forwarded.
3. Start CAD Workshop trusting only the proxy peer and matching `--public-origin`:

   ```sh
   ./cad start --serve --bind 127.0.0.1 --port 8765 --no-open \
     --public-origin https://cad.example.com \
     --trusted-proxy 127.0.0.1
   ```

   Inside Docker Compose, use `--trusted-proxy 172.16.0.0/12` (or your Compose bridge subnet) and proxy to `cad-workshop:8765`.

### Option B: Tailscale Serve

Tailscale Serve terminates HTTPS on your tailnet and injects `Tailscale-User-Login` over loopback:

```sh
tailscale serve --bg 8765
./cad start --serve --bind 127.0.0.1 --port 8765 --no-open \
  --public-origin https://cad.example.com \
  --trusted-proxy 127.0.0.1 \
  --auth-header Tailscale-User-Login
```

Replace `https://cad.example.com` with your MagicDNS `https://<node>.<tailnet>.ts.net` URL. Keep `--bind 127.0.0.1` so only Tailscale Serve can reach the local port.

## 5. Background User Service (`cad service`)

Install CAD Workshop as a user-level background service on macOS (`launchd`) or Linux (`systemd --user`):

```sh
# Preview the generated unit or plist without writing files
./cad service install --dry-run --public-origin https://cad.example.com --trusted-proxy 127.0.0.1

# Install and start the user service
./cad service install --bind 127.0.0.1 --port 8765 --public-origin https://cad.example.com --trusted-proxy 127.0.0.1

# Inspect status or remove the service
./cad service status --json
./cad service uninstall
```

- **macOS (`launchd`):** writes `~/Library/LaunchAgents/com.cadworkshop.server.plist` and logs under `~/Library/Logs/cad-workshop/`.
- **Linux (`systemd --user`):** writes `~/.config/systemd/user/cad-workshop.service` and runs `systemctl --user enable --now`.

## 6. Volume Backups & Recovery

1. **Per-project portable archive:**

   ```sh
   ./cad backup my-project --references
   ./cad restore path/to/snapshot.zip
   ```

2. **Full `/data` volume backup (Docker):** stop the container briefly so SQLite (`catalog.sqlite3`) and project revisions are quiescent, then archive `./data`:

   ```sh
   docker compose stop cad-workshop
   tar -czf cad-data-backup.tar.gz -C ./data .
   docker compose start cad-workshop
   ```

3. Keep backups on encrypted private storage outside Git repositories.
