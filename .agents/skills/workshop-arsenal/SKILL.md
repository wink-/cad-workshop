---
name: workshop-arsenal
description: Search the curated personal hardware arsenal and reusable build patterns, or ingest new hardware finds from YouTube/product links with standardized AI validation.
---

# Curated Hardware Arsenal

Read [AGENTS.md](../../../AGENTS.md) and [docs/arsenal.md](../../../docs/arsenal.md). Work from the checkout root using `./cad` or `.\cad.cmd`. Keep personal arsenal files (`arsenal/hardware.toml`, `arsenal/patterns.toml`) and `.cad/arsenal.sqlite3` inside the active personal workspace (`cad workspace show`).

## 1. Search before designing from scratch

- Query by problem, mechanism, or constraint using `cad arsenal search "<query>" --json` (or `search_arsenal` over MCP when `--allow-arsenal` is enabled).
- Respect each Decision Card's `verification` (`bookmark`, `datasheet`, `measured`), `requires`, `best_for`, `not_for`, and `missing_for_cad`:
  - `bookmark` items are great for ideation and layout concepts, **never** for cutting final CAD mounting holes without confirmation.
  - Even `datasheet` items require checking `missing_for_cad` (e.g., swivel radius, handle clearance, or clone hole spacing) and verifying against the physical part.
- Call `cad arsenal show <id> --json` (or `get_arsenal_item`) only on shortlisted candidates to inspect the full `mount` datum, `caveats`, `listings`, and `used_in_patterns`.

For rolling hardware, record wheel diameter, installed height, mount pattern, swivel-axis offset and maximum swept reach separately. Include the brake and fork in the reach. A video can establish a wheel size while leaving the other four unknown. Keep provisional values in the project assumptions and leave the catalog fields unverified.

## 2. Standardized 4-step AI ingestion

Whenever the user shares a YouTube video, product link, datasheet, or hardware idea to add:

1. **Inspect rubrics & existing catalog**: Run `cad arsenal rubrics <category> --json` (or `get_arsenal_rubric`) and search existing items first so you use canonical keys and catch duplicates/pack variants.
2. **Extract & normalize with evidence**:
   - **Web-spec cross-check**: distinguish manufacturer-published specs from third-party/AI summaries, run a physical sanity check on conflicting web values (e.g., reject/flag overall shipping or blade-guard height masquerading as base-to-tabletop height), and place unpublished mating dimensions in `missing_for_cad` at `verification = "bookmark"`.
   - **Overall keep-out envelope**: for tools and machines, capture both the working surface (`table_length_mm`, `table_width_mm`) and the overall physical footprint/keep-out envelope (`overall_length_mm`, `overall_width_mm`, roll cage, fence rails, handles, dust ports).
   - Strip tracking/playlist URL clutter.
   - Convert dimensions to `mm` (`25.4 mm/in`) and normalize ratings to **1 unit** (`load_rating_per_unit_kg`), never pack totals.
   - Populate `solves`, `tags`, `requires`, `best_for`, `not_for`, `mount` (`kind` + `datum`), and `caveats` so future searches filter accurately.
   - **Never guess missing dimensions**—list unknown clearances/hole centers in `missing_for_cad` and keep `verification = "bookmark"` if required rubric dimensions aren't verified.
   - When a YouTube video demonstrates a clever build technique, also draft a `[[patterns]]` entry linking `uses = [...]` and the timestamped inspiration URL.
3. **Run the deterministic intake gate**: Write a temporary draft TOML/JSON and run `cad arsenal ingest <draft> --dry-run --json` to surface validation errors, missing-key warnings, and duplicate/pack-variant alerts.
4. **Confirm with the user before committing**: Present the Review Card summary (verification tier, extracted specs, duplicates, and `missing_for_cad`) and commit with `cad arsenal ingest <draft> --json` (or `cad arsenal link` for a new pack/retailer listing) only after confirmation.

## 3. Close the measurement loop (`cad arsenal measure`)

- Generate a worksheet pre-filled with `missing_for_cad` keys using `cad arsenal measure <id> --template` (or `--write file.toml`).
- Record physical tape/caliper readings via `--set KEY=VALUE` (accepts fractional inches like `13-1/4"`, `3/4 in`, or metric `336.5mm`, under `_in` or `_mm` keys) or `--from`, verify the diff with `--dry-run`, and pass `--promote --evidence "..."` to clear resolved keys and upgrade `verification = "measured"`.
- **Do not promote on guesses**: never run `cad arsenal measure ... --promote` using web specs, retailer listings, or inferred dimensions—only promote using confirmed physical measurements supplied by the user.
