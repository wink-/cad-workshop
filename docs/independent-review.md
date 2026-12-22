# Independent design review

Use a checked build to ask a second reader about dimensions. The review is advisory. CAD Workshop keeps the editable source, [design requirements](intent.md), engineering tolerances, job controls and release decisions separate from model observations.

## First local comparison

Use `./cad` on Linux and macOS or `.\cad.cmd` on Windows. Substitute a built project in the active workspace for `plate`.

```powershell
.\cad.cmd workspace show
.\cad.cmd ai providers
.\cad.cmd ai plan --project plate
.\cad.cmd ai review --project plate
.\cad.cmd ai show --project plate
```

The default review reruns the existing CAD validator and records a measurement comparison. This uses no model. Open **Engineering → Independent design review → Inspect review** for the current project. A single build can only check transcription. With two or more builds, the immediately preceding checked record supplies the comparison targets. The latest revision supplies the readings. An intentional edit can produce a conflict. Use `cad compare` with explicit revisions for a different baseline.

The reader checks both export manifests and the current master. It compares up to 16 named measurements from `checks.json`, including available overall sizes, wall dimensions, clear width, ridge height and up to eight nominal bore diameters. Suffixes on lists are zero-based indices. A bore at the same index may be a different feature after reordering. Added features and measurements outside the target set need separate inspection. Use [revision review](review.md) and `cad validate NAME --json` to inspect the original evidence.

## Ask another reader offline

```powershell
.\cad.cmd ai prepare --project plate --output "..\private plate review"
```

This writes a private measurement brief and a blank submission in a new directory outside the checkout. Keep it local. The fingerprint binds the active workspace, project, baseline, current source and record hashes, saved intent and exact request. A hash cannot authenticate an author.

1. Give a trusted offline reviewer the packet alone. Keep prior answers separate. The brief contains fixed measurement names and values. It omits project names, paths, free-form project text and geometry.
2. In a working copy of `submission.json`, supply a distinct model or reviewer ID and one observation per target. Preserve the fingerprint. Cite evidence in one printable line per field, up to 300 characters. Use millimeters, or `null` with `unknown` for unavailable information.
3. Import the completed submission and compare the results.

```powershell
.\cad.cmd ai import --project plate "..\private plate review\submission.json"
.\cad.cmd ai show --project plate
```

The importer rejects unknown fields, duplicates, inconsistent classifications and old fingerprints. A **match** is within 0.01 mm inclusive. A **conflict** falls outside that interval. This is a transcription threshold only. The CAD and manufacturing workflows retain their own tolerances. **Disagreements** include different classifications, abstentions alongside known readings and readings more than 0.01 mm apart even if both say conflict.

A report includes the measurement comparison alongside the latest response per provider and model for up to 16 reviewers. Manual identities are self-reported. Resolve disagreements by reopening the relevant exports and checking the brief. A fresh build or changed intent invalidates earlier results. A stale, unreadable or missing record supplies no current observations. A successful command means the workflow completed. Read the actual findings before relying on the review.

## Routing and permissions

| Route | Input | Conditions |
| --- | --- | --- |
| Measurements | Checked revision | Local default for `ai review`. No account required |
| Manual exchange | Private numeric packet or separate synthetic challenge | No client launch. Codex detection is informational |
| Ollama | Numeric packet or synthetic PNG | Explicit local model and memory estimate, current machine store, confirmed local-only service |
| Gemini API CLI | Built-in public PNG only | Pinned executable, allowance, explicit case digest and restricted key. Experimental |

`ai providers` inspects local tools without running them. `ai plan --project NAME` or `ai plan --drawing` consults the [machine planner](capabilities.md) and the private ledger. With a supplied model and estimates it prefers eligible local inference. Otherwise it recommends measurements for revisions, or a budgeted synthetic Gemini trial when available and manual exchange when unavailable. Specify `--provider` to check a particular route. Provider discovery and planning skip credentials. Use [API keys](app.md#manage-api-keys) for a separate, explicit access check. A plan, an MCP connection or a failed job cannot dispatch a request. There is no automatic retry or provider substitution.

### Local inference

Use a separately trusted, already running Ollama server on `127.0.0.1:11434`. Configure [local-only mode](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features) on the server and verify it before confirming. The CLI cannot establish the server's network isolation. For confidential work block outbound access or use the offline packet without a service.

```text
cad machine refresh
cad machine inventory --models
cad ai plan --project NAME --provider ollama --model NAME:TAG --ram-mib PEAK
cad ai review --project NAME --provider ollama --model NAME:TAG --ram-mib PEAK --confirm-local
```

Use a local library model with an explicit tag. Give the peak host memory estimate in MiB, including model, context and overhead. Add `--vram-mib PEAK` when applicable. The planner waits under pressure and checks supplied estimates. A machine inference status of `check` calls for operator confirmation. The separate review plan lists route blockers. No service or model is installed or started.

Before sending measurements the adapter compares the local manifest hash to the server's model digest and checks capabilities and remote indicators. A drawing requires vision support. The request has no tool access, conversation history or project files. A response from a different model or an incomplete generation fails. To score a public drawing with a local model, use `cad ai trial --provider ollama --model NAME:TAG --ram-mib PEAK --confirm-local --output NEW_DIRECTORY`.

### Synthetic evaluations

The [live qualification protocol](provider-qualification.md) compares Codex, Gemini and a local model on three matched drawings. Use separate sessions, record the actual client and keep any citation disputes with the measured scores.

Start with the [drawing protocol](drawing-benchmark.md) for individual and paired readings. Use the [six engineering challenges](benchmarks.md) for independent evaluation of CAD submissions. The [Gemini guide](gemini.md) covers the optional pinned client, offline preview and spending controls. Both connected adapters run single drawing attempts. Paired trials use separate file submissions to keep the original answer and correction visible. No personal designs can be supplied to the Gemini adapter.

## Local history

`cad ai usage` gives per-provider counts, available token totals, aggregate estimates and reservations in micro USD. A million micro USD is one US dollar. Only the Gemini route can authorize a paid API call. Its initial ceiling is zero. A reservation counts against the cumulative ceiling even after a failure or process interruption. Token-based estimates are separate from reservations and verified billing. Missing costs remain unknown.

The ignored `.cad/reviews.sqlite3` is private to this checkout. It retains workspace and request digests, local model IDs, measurements, evidence text and attempts. Keep it with any SQLite sidecars on private storage. Do not copy it into a new workstation or share it with reviewers. The app reads on demand. The optional [MCP review summary](review.md#optional-independent-review-summary) exposes only state and counts. Neither interface can submit work. Treat all model output as untrusted data.

## Independent review board (JSON packet, up to 3 reviewers)

For full design/DFM reviews (geometry, joinery, wood movement, cut-plan slack, hardware counts, and missing shop details) without sending PDFs or workshop skills, configure up to three independent reviewers using `cad ai board`:

```text
cad ai board set \
  --reviewer "joinery:codex:gpt-6.3-astra:joinery and wood movement" \
  --reviewer "stock:claude:sonnet:cut plan and hardware counts" \
  --reviewer "safety:agy:gemini-4-neon-medium:shop safety and missing details"
cad ai board show
cad ai board packet --project NAME --output packet-bundle/
cad ai board run --project NAME                  # dry-run (default, no network calls)
cad ai board run --project NAME --confirm-send   # dispatch JSON + visual PNG sheets
cad ai board run --project NAME --no-visuals --confirm-send  # text-only JSON
cad ai board import --project NAME --reviewer-id external reply.json
cad ai board import --project NAME --reviewer-id external --no-visuals reply.json
cad ai board clear
```

- **Zero workshop skills, shop-packet visuals included**: reviewers receive a compact structured JSON packet (`cad-workshop-review-packet/v1`) built from `design.toml`, `brief.md` (up to `6,000` characters, truncated cleanly on a word boundary), `cut-list.csv`, `panels.csv`, `hardware.csv`, `operations.csv`, the latest `cutting-*/` plan, and automated check summaries, **plus** extracted shop-packet visual sheets (`review-ortho`, `cut-plan` with per-blank slot/part-ID/length legends, and `assembly-plates-*` with numbered parts legends). SVGs rasterize to PNG via `rsvg-convert` (quantized to 64-color palette PNGs at `<= 1280 px` when Pillow is installed, with a graceful SVG-only fallback when absent). Passing `--output DIR` writes `packet.json`, `visuals/`, and an offline `index.html` preview; passing `--output file.json` writes that JSON with `<stem>-visuals/` alongside it (no `index.html`). No PDF, no filesystem paths, no credentials, and no workshop skill instructions are included.
- **API keys, local models, or existing subscriptions**: mix and match API providers (`openai`, `gemini`, `anthropic`, `openrouter`), local `ollama`, and isolated subscription CLIs (`codex`, `claude`, `agy`). Subscription CLIs strip API keys from their subprocess environment, run inside a fresh temp directory with skills/hooks/MCP/sessions disabled (`codex exec --ephemeral`, `claude --print --safe-mode --tools ""`, `agy --print=... --no-server --disable-slash-commands --sandbox`), and attach visual PNG sheets (`codex` via `--image`, `claude` via multimodal `stream-json`, `agy` via temp `visuals/`). The separate pinned `codex_trial.py` baseline remains untouched for formal qualification trials.
- **No silent spend or fallback**: `cad ai board run` defaults to a dry-run showing packet fingerprint, byte size, visual sheet counts, PNG sizes, transport (`api_key`, `subscription_cli`, or `local`), and reviewer routes. Requests run only with `--confirm-send` (multi-reviewer boards dispatch in parallel), with no retries and no provider substitution. Pass `--no-visuals` for text-only models.
- **Strict JSON validation & consensus**: every reply (live or imported) is treated as untrusted data and validated against `{verdict, confidence, summary, findings[], physical_checks[]}`. Reviewer config (`.cad/review-board.json`) and merged reports (`.cad/review-board-reports/`) are private checkout storage separate from `.cad/reviews.sqlite3` (`cad ai usage` does not currently include `cad ai board` calls). Reports record verdict tallies, consensus findings (2+ distinct reviewers matched via stem/keyword clustering across subject, category, and issue text), unique findings, and deduplicated physical checks.
- **Agent feedback loop**: treat board findings as advisory. Verify each cited issue against the checked CAD exports and `design.toml` / `src/cutting.toml`, apply confirmed amendments to the single editable master, rebuild (`cad build` / `cad cut`), run `cad validate` and `cad review`, and optionally re-run the board on the new revision fingerprint.
