# Hardware Arsenal & Standardized AI Ingestion

Run `cad workspace show` to inspect your active [personal workspace](workspaces.md). Your personal arsenal lives under `arsenal/hardware.toml` and `arsenal/patterns.toml` inside that private workspace (never in the public repository), indexed into `.cad/arsenal.sqlite3` with offline SQLite FTS5.

## Two record types

- **Hardware (`[[items]]`)**: Canonical physical component (caster, hinge, latch, clamp, slide, actuator, bracket, fastener, etc.) with standardized mounting interface (`[items.mount]`), `_mm` dimensions, per-unit properties, `solves`, `requires`/`best_for`/`not_for`, explicit `missing_for_cad`, and `links` / `listings`.
- **Pattern (`[[patterns]]`)**: Reusable build technique or mechanism spotted in a video or shop project (e.g., joining modular workbench wings edge-to-edge with draw latches), linking `uses = [...]` to hardware IDs.

## Verification tiers

1. **`bookmark`** — Quick capture from a video or product page: has function (`solves`), tags, constraints, and canonical links, with missing dimensions flagged in `missing_for_cad`. Usable for brainstorming; not yet CAD-ready.
2. **`datasheet`** — Required envelope/interface dimensions and source evidence confirmed from a manufacturer drawing or spec sheet.
3. **`measured`** — Dimensions verified physically with calipers on the part in hand.

## Standardized intake rules

1. **Canonicalize URLs**: Strip tracking parameters (`srsltid`, `adp`, `utm_*`, Amazon referral tags) and normalize YouTube playlist URLs to `https://youtu.be/<id>` (preserving `?t=...`) and Amazon links to `/dp/<ASIN>`.
2. **Deduplicate first**: Check built-in catalog items and existing personal items before adding a new ID. Pack-size variants (e.g., 250-pack vs. 100-pack screws) attach via `cad arsenal link` or `relates_to` instead of duplicating the physical part.
3. **Normalize units & per-unit ratings**: Convert all dimensions to millimeters (`25.4 mm/in`). Store `load_rating_per_unit_kg` for 1 unit—never a 4-pack headline total.
4. **Never fabricate dimensions**: Leave unverified measurements out of `dimensions`/`mount` and list them explicitly in `missing_for_cad`.
5. **Cross-check web specs & capture overall keep-outs**: Separate manufacturer-published specs from third-party estimates, sanity-check conflicting dimensions (like blade-guard or carton height vs. base-to-tabletop height), and record full physical footprints alongside working surfaces.

## Close the measurement loop (`cad arsenal measure`)

Once you have a physical tool or hardware item in hand, record tape or caliper readings for `missing_for_cad` fields and promote the record from `bookmark` or `datasheet` to `measured`:

- **Generate a worksheet**: `cad arsenal measure <id> --template` (add `--write file.toml` to save) prints a pre-filled TOML worksheet listing every `missing_for_cad` key in both `_mm` and `_in` syntax alongside current dimensions and a copy-ready command.
- **Record fractional inch or metric readings**: pass repeatable `--set KEY=VALUE` flags (accepting `13-1/4"`, `13 1/4 in`, `3/4`, `336.5mm`) or `--from readings.toml`, preview cleanly with `--dry-run`, and add `--promote` with `--evidence "..."` to clear resolved keys from `missing_for_cad`, upgrade `verification = "measured"`, and refresh the FTS5 index.

## CLI quick reference

```sh
./cad arsenal rubrics --json
./cad arsenal ingest draft.toml --dry-run --json
./cad arsenal ingest draft.toml --json
./cad arsenal search "retractable workbench wheel" --where "load_kg>=100"
./cad arsenal search "modular bench wings" --kind pattern
./cad arsenal show vevor-gd-60fd-leveling-caster --json
./cad arsenal measure <id> --template
./cad arsenal measure <id> --set base_to_table_height_in=13-1/4 --dry-run
./cad arsenal measure <id> --set base_to_table_height_in=13-1/4 --evidence "Tape check" --promote --json
./cad arsenal promote yuepin-4001-toggle-latch-ss --verification datasheet --from measured.json
./cad arsenal link kreg-sml-c125-100 --retailer Amazon --url "https://www.amazon.com/dp/B01E1E8AJ8" --sku SML-C125-250 --pack 250
./cad arsenal check --json
```

## Opt-in MCP access

External MCP clients can enable read-only ranked search over your personal arsenal alongside the built-in catalog by passing `--allow-arsenal`:

```sh
./cad mcp --studio --allow-arsenal --config
```

This adds `search_arsenal`, `get_arsenal_item`, and `get_arsenal_rubric` (off by default). All local filesystem paths are scrubbed before leaving the MCP boundary.
