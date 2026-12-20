# Studio agent implementation plan

**Completed · [Roadmap step 6](../roadmap.md#step-6--completed-flexible-ai-agents-in-studio)**

Let someone start with offline commands, use their ChatGPT or other subscription through OpenCode ACP, or choose native Codex without leaving Zen Visual Designer or Advanced Studio. Keep the model, account route, and tools visible before each request. CAD Workshop owns the design, checks, and save controls.

**Baseline** — Ask the offline assistant, a scripted engine adapter, OpenCode ACP, or Codex the same question about a synthetic mounting plate or Zen tote shelf. All answer against the same verified dimensions and strict JSON output gating. Switching engines sends no design data until the user initiates or approves a request.

## What the user sees

Keep the existing [Projects and Design assistant](app.md#assistant-and-privacy) and Zen Designer chat. Show only the choices that apply to the selected engine. An engine manages the conversation over stdio; Workshop supplies bounded read-only context and validates every reply before preview or build.

| Engine | Example selection | How access works |
| --- | --- | --- |
| Workshop · default | Offline commands (`offline`) | Deterministic local commands; no model, account, or network |
| Workshop · direct connections | Local Ollama or a supported cloud API key | Verified local weights or a key saved in Workshop |
| OpenCode · subscription | `opencode acp` over stdio | OpenCode manages its own subscription connections (e.g., ChatGPT Plus/Pro) |
| Codex · subscription | `codex app-server --listen stdio://` | Codex manages its own ChatGPT login and read-only session |

[OpenCode documents ChatGPT Plus and Pro sign-in](https://opencode.ai/docs/providers/#chatgpt). Eligible requests count against the user's plan. Show **Subscription**, **API key**, **Local**, or **Unknown** from passive local discovery (`discover_engines`, never probing or starting child processes until requested). Never infer free usage from a zero cost estimate. In `--demo` mode, subscription and cloud engines stay disabled while `offline`, `grounded3d`, and local Ollama remain available.

### Example interactions

1. **Advanced Studio (`op=agent`)**: Open a synthetic 80 × 50 × 5 mm mounting plate, choose **OpenCode (ACP)** or **Codex (App Server)**, review the destination, context summary, and read-only bounds, then start a non-blocking turn (`start` -> `events` + `interrupt` Stop control). All proposed changes pass through `agent.parse_reply` and local CAD preview before explicit save.
2. **Zen Visual Designer (`op=designer`)**: Open the engine selector pill in Stage 1 (`Design`), pick **OpenCode**, **Codex**, an API key provider, Ollama, or **Offline**, and send a prompt (e.g., *"Make a blue 4x2 shelf for 27-gal totes"*). Non-offline engines run via `start_prompt` -> `events`/`interrupt`, call `designer.interpret_with_engine(...)`, validate `spec_patch` strictly through `normalize_spec`, render 3D meshes via `preview_spec`, and promote to a 0-clash `wood` build.

For a reproducible fixture test, copy the [Studio sample setup](../workshop/app/__init__.py) into an isolated temporary home. Start with the [M4 plate](../workshop/parts/design.py) at 60 × 30 mm hole spacing, then save a second revision at 54 × 30 mm. A wider 88 mm preview keeps all four centers at X = ±27 mm and Y = ±15 mm; stale 60 mm pitch answers are caught immediately.

## Architecture

```text
Zen Visual Designer (op=designer) & Advanced Studio (op=agent)
         │  authenticated Studio HTTP API (POST /api)
Python session controller ── TurnManager (non-blocking events / interrupt outside session.lock)
         ├── Existing offline, Ollama, and direct BYO-key calls (agent.py)
         ├── OpenCode adapter ── workshop/intelligence/acp.py (opencode acp over stdio)
         └── Codex adapter ───── workshop/intelligence/codex_engine.py (codex app-server over stdio)

Strict JSON output gating (parse_reply / normalize_spec) → CAD validation → local preview → explicit save
```

We use **pure Python over stdio** (`opencode acp` and `codex app-server --listen stdio://`) with **zero JS SDK** and zero Node.js runtime dependency in Studio. Both adapters sit behind one unified engine interface in [engines.py](../workshop/intelligence/engines.py).

| Component | Implementation |
| --- | --- |
| [Engine core](../workshop/intelligence/engines.py) | Passive `discover_engines`, on-demand `probe_engine_models`, isolated `run_engine_turn`, bounded `TurnManager` (512 events, 256 KiB text, 180s TTL), and cross-platform `terminate_process_tree`. |
| [OpenCode ACP client](../workshop/intelligence/acp.py) | Spawns `opencode acp` in an empty `TemporaryDirectory` (`mcpServers=[]`), refuses all reverse permission/fs/terminal requests, caps text at 64 KiB, and cancels via `session/cancel` + tree cleanup. |
| [Codex app-server client](../workshop/intelligence/codex_engine.py) | Resolves Windows `.ps1`/`.cmd` wrappers safely without `shell=True`, spawns `codex app-server --listen stdio://` in an empty `TemporaryDirectory` with `approvalPolicy="never"` and `sandbox="read-only"`, declines reverse tool requests, and interrupts via `turn/interrupt` + tree cleanup. |
| [Agent logic](../workshop/intelligence/agent.py) | Adds `SUBSCRIPTION_PROVIDERS`, `options()["engines"]`, bounded 32 KiB `prepare(...)`, and `run_subscription(...)` feeding `parse_reply`. |
| [Zen Designer](../workshop/intelligence/designer.py) | Adds `interpret_with_engine(...)` building compact grounded prompts and defensively parsing/validating `spec_patch` through `normalize_spec`. |
| [Studio API](../workshop/app/__init__.py) | Wires `Session.turns`, `Server.server_close()` -> `turns.close_all()`, `op=agent` (`models`, `start`, `events`, `interrupt`), and `op=designer` (`status` engines, `prompt` engine support, `start_prompt`, `events`, `interrupt`), dispatching `events` and `interrupt` outside `session.lock`. |
| [Studio UI](../workshop/app/js/agent.js) & [Zen view](../workshop/app/js/views/zen.js) | Engine discovery/model probing in **Settings → Subscriptions**, default engine preference, live streaming progress + **Stop** button, and Zen Designer engine picker dialog. |

### Sandbox, output gating, and process-tree cleanup

- **Realistic sandbox boundary**: Child agent processes start inside an empty `TemporaryDirectory` (`cwd=scratch_dir`) with no workspace paths, no vault secrets, no MCP servers, and `sandbox="read-only"` / `approvalPolicy="never"` (Codex). Any reverse agent-to-client request (`session/request_permission`, `fs/*`, `terminal/*`, or approval prompts) is immediately refused/cancelled on the Python side with JSON-RPC error `-32000`.
- **Output gating**: Model output is treated as untrusted text. `agent.parse_reply` restricts edits to finite numeric values on known `project.parameters` keys and safe `create_project` templates; `designer.interpret_with_engine` restricts patches to `_DESIGNER_PATCH_KEYS` and validates every result through `normalize_spec` before `_preview_wood` or `wood.build` runs. Invalid patches fall back safely to `current_spec` with a warning.
- **Windows and POSIX tree cleanup**: Child processes launch in a new process group (`CREATE_NEW_PROCESS_GROUP` on Windows; `start_new_session=True` on POSIX). On cancellation, timeout, or `Server.server_close()`, `session/cancel` or `turn/interrupt` is sent with a 1.5s grace wait followed by `terminate_process_tree` (`taskkill /T /F /PID` + `proc.kill()` on Windows, `os.killpg(..., SIGKILL)` + `proc.kill()` on POSIX) so wrapper scripts and sub-processes never linger.

## Verification and rollback

- Covered by [engine unit tests](../tests/test_studio_engines.py), [subscription integration tests](../tests/test_subscription_integration.py), [agent tests](../tests/test_workshop_agent.py), [Studio integration tests](../tests/test_app_agent_integration.py), [Zen Designer tests](../tests/test_zen_designer.py), [concurrency tests](../tests/test_app_concurrency.py), [Studio JS integrity tests](../tests/test_studio_js_integrity.py), and [headless browser smoke tests](../tests/test_studio_browser_smoke.py).
- Note on model traffic: as observed in the [previous SDK experiment](opencode-planner.md), a local CLI engine still sends prompt text to the user's selected provider. Workshop bounds outbound prompts to compact read-only context and blocks subscription/cloud engines in `--demo` sessions.
- Use the [tool review process](tool-review.md) before adopting new external CLI versions. To roll back, select `Offline commands` in Studio or disable the subscription adapters while preserving projects, existing API keys, and revision history untouched.
