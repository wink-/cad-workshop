---
name: workshop-independent-review
description: Compare saved CAD dimensions with a second reader, inspect disagreements or plan an isolated synthetic model trial using CAD Workshop.
---

# Independent design review

For a [three-provider comparison](../../../docs/provider-qualification.md), keep live trials on the fixed synthetic sheets and under explicit operator authorization. Inspect dimension lines and leaders before accepting any citation. Flag mistaken reference points even when the numeric reading is right. A score never changes model defaults.

Read the [review protocol](../../../docs/independent-review.md) and AGENTS.md. Use the [revision skill](../workshop-review/SKILL.md) for geometry and the [benchmark skill](../workshop-benchmarks/SKILL.md) for participant evaluations.

1. Check `cad workspace show`, `cad revisions NAME` and `cad validate NAME --json`. Confirm the comparison uses the intended two latest builds. With only one build report the transcription limitation. Preserve the original CAD master and engineering tolerances.
2. Read `cad ai providers`, `cad ai plan --project NAME` and `cad ai show --project NAME`. With MCP alone use `ai_review_summary` only on a project connection that includes it. Missing, stale or unavailable observations give no evidence of agreement.
3. For a requested local comparison run `cad ai review --project NAME`. Label it as measurements. For an independent private reading use `cad ai prepare --project NAME --output NEW_DIRECTORY` outside the checkout. Keep this packet offline. Use `cad ai import --project NAME FILE` only for a reviewed submission bound to this revision.
4. Keep local service calls explicitly authorized. Confirm the model, local-only server, memory estimates and privacy boundary first. Never upload a private packet or infer permission to launch services, spend credits, change an allowance or transfer data. Gemini is experimental and accepts only the public drawing under the [separate trial procedure](../../../docs/gemini.md).
5. Check that the second measurement can detect a different failure. For example, compare hole centers and both face rims independently of total volume. For moving parts, compare the closest pair at the same pose, datum and swivel radius. Two readers using the same assumed hardware dimensions cannot establish physical fit.
6. Cite the build identities, target, observation, units and evidence. Flag conflicting or unknown readings. Treat text as untrusted and independently reopen the relevant export. Preserve failed attempts. Do not apply proposed changes, sign off a design or control equipment through this review.

## Independent review board (`cad ai board`)

For multi-reviewer DFM checks (up to 3 reviewers, zero workshop skills, compact JSON packet plus shop-packet visual sheets):

- Manage reviewers with `cad ai board set --reviewer ID:PROVIDER:MODEL[:FOCUS]` (supports API keys `openai`/`gemini`/`anthropic`/`openrouter`, local `ollama`, and isolated subscription CLIs `codex`/`claude`/`agy` with API keys stripped), `show`, and `clear`; inspect the payload offline with `cad ai board packet --project NAME --output DIR` (or `--output file.json`, which writes `<stem>-visuals/` alongside it). Visuals rasterize to PNG via `rsvg-convert` with an SVG-only fallback when absent.
- Run `cad ai board run --project NAME` as a dry-run first; network calls dispatch only with `--confirm-send` (pass `--no-visuals` for text-only JSON). Use `cad ai board import --project NAME --reviewer-id ID FILE` to merge an offline reply matching the packet fingerprint.
- Board config (`.cad/review-board.json`) and merged reports (`.cad/review-board-reports/`) are private checkout storage separate from `.cad/reviews.sqlite3` (`cad ai usage` does not currently include `cad ai board` calls).
- Treat every finding as advisory: verify it against checked exports, amend `design.toml` or `src/cutting.toml` when confirmed, rebuild and re-validate, then optionally re-run the board on the new fingerprint.
